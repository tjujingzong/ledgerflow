"""账脉 LedgerFlow: local demo API with request-scoped SQLite connections."""
import asyncio
import json
import os
import queue
import re
import sqlite3
import threading
import uuid
from datetime import date
from decimal import Decimal
import httpx

from flask import Flask, Response, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from src.config.settings import get_config, mask_secret, validate_model_settings, write_dotenv
from src.core.agent_loop import CoreAgent
from src.core.llm_client import LLMClient
from src.data.database import Database
from src.data.importer import DataImporter
from src.data.models import KnowledgeRule, RuleStatus, RunRecord, ToolCall, ConversationRole
from src.orchestration.conversation import ConversationWorkflow
from src.knowledge.knowledge_base import KnowledgeBase
from src.memory.memory_manager import MemoryManager
from src.orchestration.task_service import TaskError, TaskService
from src.tools.finance_tools import FinanceTools


def create_app(config=None):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 128 * 1024
    cfg = config or get_config()
    if cfg.database.path == ':memory:':
        cfg.database.path = str(cfg.runtime_db_path('app.db'))
    cfg.ensure_directories()
    initial = Database(cfg)
    # Seed only an empty installation. Reopening a workspace must preserve edits
    # and changes to policy status as well as operation history.
    if not initial.conn.execute('SELECT 1 FROM companies LIMIT 1').fetchone():
        DataImporter(initial).import_from_excel(cfg.assets_dir / '02_示例数据.xlsx')
    if not initial.conn.execute('SELECT 1 FROM knowledge_rules LIMIT 1').fetchone():
        KnowledgeBase(initial).bootstrap()
    TaskService(initial)
    initial.close()
    session_locks = {}
    lock_guard = threading.Lock()

    def acquire_scope(user, company):
        with lock_guard:
            mutex = session_locks.setdefault((user, company), threading.Lock())
        if not mutex.acquire(blocking=False):
            raise TaskError('当前企业的任务正在处理，请稍候再操作。', 409)
        return mutex

    @app.before_request
    def open_database():
        if not request.path.startswith('/api/'):
            return
        if request.method in {'POST', 'PATCH', 'PUT'}:
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise TaskError('请求内容必须是 JSON 对象。')
        g.db = Database(cfg)
        g.tasks = TaskService(g.db)

    @app.teardown_request
    def close_database(error):
        database = g.pop('db', None)
        if database:
            database.close()

    @app.errorhandler(TaskError)
    def task_error(error):
        return jsonify(success=False, error=str(error)), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(success=False, error=error.description), error.code

    @app.errorhandler(sqlite3.Error)
    def database_error(error):
        app.logger.error('Database operation failed: %s', type(error).__name__)
        return jsonify(success=False, error='数据操作未完成，请刷新后重试。'), 503

    def identity():
        body = request.get_json(silent=True) or {}
        # Explicit demo identity switch; production must bind this to real auth.
        uid = request.headers.get('X-Demo-User') or body.get('user_id') or request.args.get('user_id', 'U001')
        if not isinstance(uid, str) or not g.db.get_user(uid):
            raise TaskError('操作者不存在。', 401)
        return uid

    def context(write=False):
        uid = identity()
        body = request.get_json(silent=True) or {}
        cid = body.get('company_id') or request.args.get('company_id', 'C001')
        if not isinstance(cid, str):
            raise TaskError('企业编号格式不正确。')
        user = g.tasks.authorize(uid, cid, write=write)
        try:
            month = int(body.get('month', request.args.get('month', 9)))
            year = int(body.get('year', request.args.get('year', 2026)))
            if not 1 <= month <= 12 or not 2000 <= year <= 2100:
                raise ValueError
        except (ValueError, TypeError):
            raise TaskError('请选择 2000–2100 年之间的有效账期。')
        return uid, cid, month, year, user

    @app.get('/')
    def index():
        return render_template('index.html')

    @app.get('/api/init')
    def init():
        uid = identity()
        user = g.db.get_user(uid)
        companies = [dict(r) for r in g.db.conn.execute('SELECT company_id AS id,short_name AS name FROM companies')]
        for company in companies:
            company.update(canRead=user.can_read(company['id']), canWrite=user.can_write(company['id']))
        periods = [r[0] for r in g.db.conn.execute("SELECT DISTINCT strftime('%Y-%m',invoice_date) FROM invoices ORDER BY 1 DESC")]
        return jsonify(status='ready', name='账脉 LedgerFlow', version='3.0', identityMode='local-demo',
                       modelConfigured=bool(cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY')),
                       companies=companies, periods=periods,
                       users=[dict(r) for r in g.db.conn.execute('SELECT user_id AS id,name FROM users')])

    @app.get('/api/settings')
    def settings_get():
        identity()
        key = cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY', '')
        return jsonify(configured=bool(key), apiKeyMasked=mask_secret(key),
                       apiBase=cfg.model.api_base, model=cfg.model.model_name,
                       source='.env / process environment', persisted=(cfg.project_root / '.env').exists())

    @app.post('/api/settings')
    def settings_update():
        identity()
        body = request.get_json()
        try:
            api_base, model_name = validate_model_settings(body.get('api_base', cfg.model.api_base),
                                                           body.get('model', cfg.model.model_name))
        except ValueError as exc:
            raise TaskError(str(exc))
        supplied_key = body.get('api_key')
        if supplied_key is not None and not isinstance(supplied_key, str):
            raise TaskError('API Key 格式不正确。')
        # An empty field means “keep the current key”, so a masked field can be
        # submitted safely from the browser without destroying the secret.
        api_key = supplied_key.strip() if isinstance(supplied_key, str) and supplied_key.strip() else (cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY', ''))
        if api_key and len(api_key) > 500:
            raise TaskError('API Key 长度不能超过 500 个字符。')
        cfg.model.api_key, cfg.model.api_base, cfg.model.model_name = api_key, api_base, model_name
        if body.get('persist', False):
            write_dotenv(cfg.project_root / '.env', {
                'DEEPSEEK_API_KEY': api_key,
                'DEEPSEEK_API_BASE': api_base,
                'DEEPSEEK_MODEL': model_name,
            })
        return jsonify(success=True, configured=bool(api_key), apiKeyMasked=mask_secret(api_key),
                       apiBase=api_base, model=model_name, persisted=bool(body.get('persist', False)))

    @app.post('/api/settings/test')
    def settings_test():
        identity()
        body = request.get_json()
        try:
            api_base, model_name = validate_model_settings(body.get('api_base', cfg.model.api_base),
                                                           body.get('model', cfg.model.model_name))
        except ValueError as exc:
            raise TaskError(str(exc))
        supplied_key = (body.get('api_key') or '').strip() or cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY', '')
        if not supplied_key:
            raise TaskError('请先填写 API Key，或在 .env 中配置 DEEPSEEK_API_KEY。')
        async def ping():
            async with httpx.AsyncClient(base_url=api_base, timeout=20) as client:
                return await client.post('/chat/completions',
                    headers={'Authorization': f'Bearer {supplied_key}'},
                    json={'model': model_name, 'messages': [{'role': 'user', 'content': '只回复 OK'}],
                          'temperature': 0, 'max_tokens': 4})
        try:
            response = asyncio.run(ping())
            response.raise_for_status()
            payload = response.json()
            if not payload.get('choices'):
                raise ValueError('接口没有返回 choices。')
        except (httpx.HTTPError, ValueError) as exc:
            raise TaskError(f'连接失败：{type(exc).__name__}。请检查地址、模型和 Key。', 502)
        return jsonify(success=True, message='连接成功，模型接口可用。')

    def invoice_item(inv):
        return dict(id=inv.invoice_id, date=inv.invoice_date.isoformat(), seller=inv.seller_name,
                    project=inv.project_name, amount=float(inv.amount), purpose=inv.purpose or '',
                    remark=inv.remark or '', hasPurpose=not inv.is_purpose_empty())

    @app.get('/api/invoices')
    def invoices():
        _, cid, month, year, _ = context()
        rows = g.db.get_invoices(cid, month, year)
        return jsonify(items=[invoice_item(i) for i in rows], count=len(rows),
                       total=float(sum((i.amount for i in rows), Decimal('0'))),
                       missingPurpose=sum(i.is_purpose_empty() for i in rows))

    @app.get('/api/bank')
    def bank():
        _, cid, month, year, _ = context()
        rows = g.db.get_bank_transactions(cid, month, year)
        income = sum((t.amount for t in rows if t.direction.value == '收入'), Decimal('0'))
        expense = sum((t.amount for t in rows if t.direction.value == '支出'), Decimal('0'))
        return jsonify(items=[dict(id=t.transaction_id, date=t.transaction_date.isoformat(),
            direction='income' if t.direction.value == '收入' else 'expense', counterparty=t.counterparty,
            amount=float(t.amount), remark=t.remark or '') for t in rows], totalIncome=float(income),
            totalExpense=float(expense), netAmount=float(income-expense), count=len(rows))

    @app.get('/api/summary')
    def summary():
        _, cid, month, year, user = context()
        tools = FinanceTools(g.db, KnowledgeBase(g.db))
        result = tools.query_all_amounts(user, cid, month, year)
        if not result.success:
            raise TaskError(result.error)
        inv, bank = result.data['发票'], result.data['银行流水']
        return jsonify(company=g.db.get_company(cid).short_name, period=f'{year}-{month:02d}',
                       invoiceCount=inv.get('发票张数', 0), invoiceTotal=inv.get('价税合计总额', 0),
                       bankCount=bank.get('流水条数', bank.get('count', 0)), bankIncome=bank.get('银行收入总额', 0),
                       bankExpense=bank.get('银行支出总额', 0), sourceRule=result.source_rule)

    @app.get('/api/compliance')
    def compliance():
        _, cid, month, year, user = context()
        result = FinanceTools(g.db, KnowledgeBase(g.db)).check_purpose_compliance(user, cid, month, year)
        if not result.success:
            raise TaskError(result.error)
        data = result.data
        return jsonify(ruleName=data.get('适用规则', ''), totalCount=data.get('总发票数', data.get('total', 0)),
                       filledCount=data.get('已填写用途', 0), missingCount=data.get('未填写用途', 0),
                       violationCount=data.get('不合规发票数', 0), violations=data.get('不合规明细', []),
                       explanation=data.get('策略解释', ''), sourceRule=result.source_rule,
                       warning=data.get('warning'), message=data.get('message'))

    @app.post('/api/invoice/purpose')
    @app.post('/api/invoice/remark')
    def legacy_write():
        context(write=True)
        raise TaskError('请先通过任务接口生成变更预览，再确认保存。', 409)

    def rule_payload(rule):
        return dict(id=rule.rule_id, name=rule.rule_name, version=rule.version,
                    companies=rule.applicable_companies,
                    effectiveDate=rule.effective_date.isoformat(),
                    status=rule.status.value,
                    enabled=rule.status == RuleStatus.ACTIVE,
                    content=rule.content)

    def _validate_rule_payload(body, current_company, existing=None):
        """Validate and normalize a rule edit before it reaches SQLite."""
        body = body or {}
        rule_id = str(body.get('id', body.get('rule_id', existing.rule_id if existing else ''))).strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', rule_id):
            raise TaskError('规则编号只能包含字母、数字、下划线或短横线，长度为 1–32。')
        name = str(body.get('name', body.get('rule_name', existing.rule_name if existing else ''))).strip()
        version = str(body.get('version', existing.version if existing else '')).strip()
        content = str(body.get('content', existing.content if existing else '')).strip()
        if not 1 <= len(name) <= 120:
            raise TaskError('规则名称长度应为 1–120 个字符。')
        if not re.fullmatch(r'\d+(?:\.\d+){0,3}', version) or len(version) > 24:
            raise TaskError('规则版本应使用类似 1.0 或 2.1.0 的格式。')
        if not 1 <= len(content) <= 12000:
            raise TaskError('规则正文长度应为 1–12000 个字符。')

        companies = body.get('companies', existing.applicable_companies if existing else [current_company])
        if isinstance(companies, str):
            companies = [item.strip() for item in companies.split(',') if item.strip()]
        if not isinstance(companies, list) or not companies or any(not isinstance(item, str) for item in companies):
            raise TaskError('请至少选择一个适用企业。')
        companies = list(dict.fromkeys(item.strip() for item in companies if item.strip()))
        known_companies = {row[0] for row in g.db.conn.execute('SELECT company_id FROM companies')}
        if not set(companies).issubset(known_companies):
            raise TaskError('适用企业中包含不存在的企业编号。')
        if current_company not in companies:
            raise TaskError('当前企业必须保留在规则适用范围内。')

        effective = body.get('effectiveDate', body.get('effective_date',
                           existing.effective_date.isoformat() if existing else date.today().isoformat()))
        try:
            effective_date = date.fromisoformat(str(effective))
        except (TypeError, ValueError):
            raise TaskError('生效日期必须是 YYYY-MM-DD。')

        status = body.get('status', existing.status.value if existing else RuleStatus.ACTIVE.value)
        if isinstance(status, bool):
            status = RuleStatus.ACTIVE.value if status else RuleStatus.INACTIVE.value
        if status not in {RuleStatus.ACTIVE.value, RuleStatus.INACTIVE.value}:
            raise TaskError('规则状态只能是启用或已停用。')
        return KnowledgeRule(rule_id=rule_id, rule_name=name, version=version,
                             applicable_companies=companies, effective_date=effective_date,
                             status=RuleStatus(status), content=content)

    @app.get('/api/rules')
    def rules():
        _, cid, _, _, _ = context()
        return jsonify([rule_payload(r) for r in g.db.get_all_rules() if cid in r.applicable_companies])

    @app.post('/api/rules')
    def create_rule():
        uid, cid, _, _, _ = context(write=True)
        rule = _validate_rule_payload(request.get_json(), cid)
        for company in rule.applicable_companies:
            g.tasks.authorize(uid,company,write=True)
        g.db.add_rule(rule)
        return jsonify(success=True, rule=rule_payload(rule)), 201

    @app.put('/api/rules/<rule_id>/<version>')
    def update_rule(rule_id, version):
        uid, cid, _, _, _ = context(write=True)
        existing = next((item for item in g.db.get_all_rules()
                         if item.rule_id == rule_id and item.version == version
                         and cid in item.applicable_companies), None)
        if not existing:
            raise TaskError('规则版本不存在或不属于当前企业。', 404)
        body = request.get_json() or {}
        body.setdefault('id', rule_id)
        rule = _validate_rule_payload(body, cid, existing=existing)
        for company in set(existing.applicable_companies+rule.applicable_companies):
            g.tasks.authorize(uid,company,write=True)
        g.db.add_rule(rule)
        return jsonify(success=True, rule=rule_payload(rule))

    @app.patch('/api/rules/<rule_id>/<version>/status')
    def update_rule_status(rule_id, version):
        uid, cid, _, _, _ = context(write=True)
        rule = next((item for item in g.db.get_all_rules()
                     if item.rule_id == rule_id and item.version == version
                     and cid in item.applicable_companies), None)
        if not rule:
            raise TaskError('规则版本不存在或不属于当前企业。', 404)
        for company in rule.applicable_companies:
            g.tasks.authorize(uid,company,write=True)
        body = request.get_json() or {}
        enabled = body.get('enabled')
        if not isinstance(enabled, bool):
            raise TaskError('enabled 必须是布尔值。')
        changed = g.db.activate_rule(rule_id, version) if enabled else g.db.deactivate_rule(rule_id, version)
        if not changed:
            raise TaskError('规则状态没有发生变化。', 409)
        rule.status = RuleStatus.ACTIVE if enabled else RuleStatus.INACTIVE
        return jsonify(success=True, rule=rule_payload(rule))

    @app.route('/api/memories', methods=['GET', 'POST'])
    def memories():
        uid, cid, _, _, _ = context()
        memory = MemoryManager(g.db, cfg)
        if request.method == 'POST':
            body = request.get_json()
            content = body.get('content')
            kind = body.get('type', 'context')
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 2000:
                raise TaskError('请填写 1–2000 字符的记忆内容。')
            if kind not in {'context', 'preference'}:
                raise TaskError('请选择企业上下文或长期偏好。')
            tags = body.get('tags', [])
            if not isinstance(tags, list) or len(tags) > 10 or any(not isinstance(t, str) or len(t)>40 for t in tags):
                raise TaskError('标签格式不正确。')
            try:
                importance, days = float(body.get('importance', .5)), int(body.get('expireDays', 30))
                if not 0 <= importance <= 1 or not 1 <= days <= 365:
                    raise ValueError
            except (ValueError, TypeError):
                raise TaskError('重要性应为 0–1，有效期应为 1–365 天。')
            mid = memory.save_long_term_memory(uid, content.strip(), memory_type=kind, company_id=cid,
                                               tags=tags, importance=importance, ttl_days=days)
            return jsonify(success=True, id=mid)
        return jsonify([dict(id=m.memory_id, type=m.memory_type, content=m.content, importance=m.importance,
                             tags=m.tags, companyId=m.company_id, createdAt=m.created_at.isoformat(),
                             expiresAt=m.expires_at.isoformat() if m.expires_at else None)
                        for m in memory.retrieve_memories(uid, cid)])

    @app.delete('/api/memories/<mid>')
    def delete_memory(mid):
        uid = identity()
        row = g.db.conn.execute('SELECT company_id FROM memories WHERE memory_id=? AND user_id=? AND is_deleted=0', (mid, uid)).fetchone()
        if not row:
            raise TaskError('记忆不存在或不属于当前操作者。', 404)
        if row[0]:
            g.tasks.authorize(uid, row[0])
        return jsonify(success=MemoryManager(g.db, cfg).delete_memory(mid, uid))

    @app.put('/api/memories/<mid>')
    def correct_memory(mid):
        uid, cid, _, _, _ = context()
        body = request.get_json()
        importance = body.get('importance')
        tags = body.get('tags')
        if importance is not None and (type(importance) not in {float, int} or not 0 <= importance <= 1):
            raise TaskError('重要性应为 0–1。')
        if tags is not None and (not isinstance(tags, list) or len(tags)>10 or any(not isinstance(t,str) or len(t)>40 for t in tags)):
            raise TaskError('标签格式不正确。')
        try:
            MemoryManager(g.db,cfg).update_memory(mid,uid,cid,body.get('content'),importance=importance,tags=tags)
        except ValueError as exc:
            raise TaskError(str(exc))
        return jsonify(success=True,id=mid)

    @app.route('/api/tasks', methods=['GET', 'POST'])
    def tasks():
        uid, cid, _, _, _ = context()
        if request.method == 'GET':
            return jsonify(items=g.tasks.list(uid, cid))
        body = request.get_json()
        mutex = acquire_scope(uid,cid)
        try:
            task = g.tasks.create(uid, cid, body.get('kind', 'review'), body.get('params', {}), body.get('request_key', ''))
            if task['kind'] in TaskService.WRITE_KINDS and task['status']=='waiting_confirmation':
                memory=MemoryManager(g.db,cfg)
                progress=memory.task(uid,cid) or {}
                progress.update(goal='修改发票'+('用途' if task['kind']=='purpose' else '备注'),companyId=cid,
                    month=task['params']['month'],year=task['params']['year'],invoiceId=task['change']['invoiceId'],
                    field=task['kind'],value=task['change']['after'],taskId=task['id'],status=task['status'],presentedSession=None)
                memory.update_task_state(uid,cid,json.dumps(progress,ensure_ascii=False))
            return jsonify(success=True, task=task)
        finally:
            mutex.release()

    @app.get('/api/tasks/<task_id>')
    def task_detail(task_id):
        return jsonify(success=True, task=g.tasks.get(task_id, identity()))

    @app.post('/api/tasks/<task_id>/<action>')
    def task_action(task_id, action):
        if action not in {'confirm', 'cancel'}:
            raise TaskError('不支持的任务动作。', 404)
        uid=identity()
        original=g.tasks.get(task_id,uid)
        cid=original['companyId']
        mutex=acquire_scope(uid,cid)
        try:
            task=getattr(g.tasks,action)(task_id,uid)
            memory=MemoryManager(g.db,cfg)
            progress=memory.task(uid,cid) or {}
            if progress.get('taskId')==task_id:
                for key in ['taskId','value','invoiceId','presentedSession','previewRun']:
                    progress.pop(key,None)
                progress['status']='waiting_input' if progress.get('pendingInvoices') else task['status']
                if action=='confirm':
                    progress['lastCompletedTaskId']=task_id
                    if task['kind']=='purpose':
                        result=g.tasks.tools.check_purpose_compliance(g.db.get_user(uid),cid,
                            task['params']['month'],task['params']['year'])
                        if result.success:
                            progress['pendingInvoices']=result.data.get('不合规发票编号',[])
                memory.update_task_state(uid,cid,json.dumps(progress,ensure_ascii=False) if progress.get('pendingInvoices') else '')
            rid='rec_'+uuid.uuid4().hex[:12]
            g.db.save_run_record(RunRecord(rid,'workspace',uid,cid,tool_calls=[ToolCall('ui_'+rid,
                action+'_invoice_change',{'taskId':task_id,'source':'user_button'},task)]))
            return jsonify(success=True,task=task,recordId=rid)
        finally:
            mutex.release()

    def _record_events(messages, tools, rules, memories):
        """Turn persisted model/tool data into a readable execution timeline."""
        normalized_tools = {}
        for raw in tools or []:
            call_id = raw.get('调用ID', raw.get('call_id', ''))
            normalized_tools[call_id] = {
                'callId': call_id,
                'name': raw.get('工具', raw.get('tool_name', '未知工具')),
                'parameters': raw.get('参数', raw.get('parameters', {})),
                'result': raw.get('结果', raw.get('result')),
                'error': raw.get('错误', raw.get('error')),
                'timestamp': raw.get('时间', raw.get('timestamp')),
            }
        events = []
        for index, message in enumerate(messages or []):
            role = message.get('role', 'unknown')
            content = message.get('content') or ''
            tool_calls = message.get('tool_calls') or []
            if content and role != 'tool':
                stage = 'plan' if role == 'user' else ('verify' if role == 'assistant' and not tool_calls else 'execute')
                events.append(dict(id=f'message-{index}', kind='message', stage=stage,
                                   role=role, content=content))
            for call in tool_calls:
                function = call.get('function') or {}
                try:
                    parameters = json.loads(function.get('arguments') or '{}')
                except (TypeError, json.JSONDecodeError):
                    parameters = function.get('arguments') or {}
                call_id = call.get('id', '')
                tool = normalized_tools.get(call_id, {})
                events.append(dict(id=f'tool-request-{call_id or index}', kind='tool', stage='execute',
                                   role='tool', callId=call_id,
                                   name=function.get('name', tool.get('name', '未知工具')),
                                   parameters=parameters, result=tool.get('result'),
                                   error=tool.get('error'), timestamp=tool.get('timestamp')))
        included={e.get('callId') for e in events if e.get('callId')}
        for call_id,tool in normalized_tools.items():
            if call_id not in included:
                events.append(dict(id='tool-'+call_id,kind='tool',stage='execute',role='tool',**tool))
        for rule in rules or []:
            events.insert(0, dict(id=f'rule-{len(events)}', kind='context', stage='plan',
                                  role='rule', title='采用规则', content=rule))
        if memories:
            events.insert(0, dict(id=f'memory-{len(events)}', kind='context', stage='plan',
                                  role='memory', title='读取记忆', content='、'.join(memories)))
        return events

    def _record_payload(row):
        messages = json.loads(row['messages'] or '[]')
        tools = json.loads(row['tool_calls'] or '[]')
        rules = json.loads(row['rules_applied'] or '[]')
        memories = json.loads(row['memories_used'] or '[]')
        return dict(id=row['record_id'], sessionId=row['session_id'], userId=row['user_id'],
                    companyId=row['company_id'], createdAt=row['created_at'],
                    messageCount=len(messages), toolCount=len(tools),
                    messages=messages, tools=tools, rules=rules, memories=memories,
                    stages=json.loads(row['events'] or '[]'),
                    modelInputs=json.loads(row['model_inputs'] or '[]'),
                    events=_record_events(messages, tools, rules, memories))

    @app.get('/api/records')
    def records():
        uid, cid, _, _, _ = context()
        rows = g.db.conn.execute('SELECT * FROM run_records WHERE user_id=? AND company_id=? ORDER BY created_at DESC LIMIT 30', (uid, cid)).fetchall()
        return jsonify([_record_payload(row) for row in rows])

    @app.get('/api/records/<record_id>')
    def record_detail(record_id):
        uid, cid, _, _, _ = context()
        row = g.db.conn.execute('SELECT * FROM run_records WHERE record_id=? AND user_id=? AND company_id=?',
                                (record_id, uid, cid)).fetchone()
        if not row:
            raise TaskError('执行记录不存在或不属于当前操作者。', 404)
        return jsonify(_record_payload(row))

    @app.post('/api/chat/start')
    def chat_start():
        uid, cid, month, year, _ = context()
        sid = uuid.uuid4().hex
        g.db.save_session(sid, uid, cid)
        with g.db._transaction() as conn:
            body = request.get_json()
            selected = f'{year}-{month:02d}' if 'month' in body and 'year' in body else None
            conn.execute('UPDATE sessions SET current_month=? WHERE session_id=?', (selected, sid))
        return jsonify(success=True, sessionId=sid,progress=MemoryManager(g.db,cfg).task(uid,cid))

    def chat_session(sid):
        data = g.db.get_session(sid)
        if not data or data['user_id'] != identity():
            raise TaskError('任务会话不存在或不属于当前操作者。', 404)
        g.tasks.authorize(data['user_id'], data['current_company'])
        return data

    @app.get('/api/chat/<sid>')
    def chat_history(sid):
        session = chat_session(sid)
        messages = MemoryManager(g.db, cfg).get_recent_messages(sid, 100)
        return jsonify(sessionId=sid, companyId=session['current_company'], period=session['current_month'], messages=messages,
                       progress=MemoryManager(g.db,cfg).task(session['user_id'],session['current_company']))

    @app.post('/api/chat/<sid>/approval')
    def approve_chat_change(sid):
        session=chat_session(sid)
        uid,cid=session['user_id'],session['current_company']
        body=request.get_json()
        action=body.get('action','confirm')
        if action not in {'confirm','cancel'}:
            raise TaskError('不支持的确认动作。')
        mutex=acquire_scope(uid,cid)
        try:
            memory=MemoryManager(g.db,cfg)
            progress=memory.task(uid,cid) or {}
            target=g.tasks.get(body.get('task_id'),uid)
            if target['companyId']!=cid:
                raise TaskError('变更不属于当前企业。',403)
            # Exact retries replay the verified task without another mutation.
            if action=='confirm' and target['status']=='completed' and (
                    target['params'].get('source_session')==sid or progress.get('lastCompletedTaskId')==target['id']):
                invoice=target['result']['invoice']
                field='用途' if target['kind']=='purpose' else '备注'
                return jsonify(success=True,reply=f"{invoice['发票编号']} 的{field}此前已保存并核对：{invoice[field]}。",
                    outcome={'status':'completed','alreadyCompleted':True,'verifiedWrites':[target['id']]},progress=progress)
            if progress.get('taskId')!=target['id'] or progress.get('presentedSession')!=sid:
                raise TaskError('预览已更新或尚未在当前对话展示，请先恢复任务。',409)
            rid='rec_'+uuid.uuid4().hex[:12]
            workflow=ConversationWorkflow(g.db,memory,uid,cid,sid,rid,progress.get('month'),progress.get('year'))
            message='确认保存本次预览' if action=='confirm' else '取消本次预览'
            outcome=workflow.apply({'intent':action,'goal':progress.get('goal','处理发票变更'),
                'authorization_quote':message,'queries':[]},message)
            reply='已取消，未修改发票。'
            if outcome['status']=='failed':
                reply='未完成：'+'；'.join(outcome['errors'])
            elif outcome.get('verifiedWrites'):
                invoice=outcome['saved']['invoice']
                field='用途' if progress.get('field')=='purpose' else '备注'
                reply=f"{invoice['发票编号']} 的{field}已保存并回读核对：{invoice[field]}。"
            memory.add_short_term_message(sid,ConversationRole.USER,message)
            memory.add_short_term_message(sid,ConversationRole.ASSISTANT,reply)
            record=RunRecord(rid,sid,uid,cid,messages=[{'role':'user','content':message},{'role':'assistant','content':reply}],
                tool_calls=[ToolCall('approval_'+rid,'confirm_invoice_change' if action=='confirm' else 'cancel_invoice_change',
                    {'taskId':target['id'],'source':'user_button'},outcome,
                    '；'.join(outcome['errors']) if outcome['status']=='failed' else None)])
            g.db.save_run_record(record)
            return jsonify(success=outcome['status']!='failed',reply=reply,outcome=outcome,recordId=rid,
                           progress=memory.task(uid,cid))
        finally:
            mutex.release()

    @app.post('/api/chat/message')
    def chat_message():
        body = request.get_json()
        sid, message = body.get('session_id'), body.get('message')
        if not isinstance(sid, str) or not isinstance(message, str) or not 1 <= len(message.strip()) <= 8000:
            raise TaskError('请选择任务会话，并填写 1–8000 字符的消息。')
        session = chat_session(sid)
        if not (cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY')):
            raise TaskError('尚未配置语言模型。你可以在总览执行账期核验，或在台账中补录用途。', 503)
        mutex = acquire_scope(session['user_id'],session['current_company'])
        try:
            year, month = map(int, session['current_month'].split('-')) if session['current_month'] else (None,None)
            memory = MemoryManager(g.db, cfg)
            kb = KnowledgeBase(g.db)
            agent = CoreAgent(g.db, kb, memory, FinanceTools(g.db, kb), LLMClient(cfg), cfg)
            reply = asyncio.run(agent.process(sid, session['user_id'], session['current_company'], message.strip(), month=month, year=year))
            return jsonify(success=agent.last_success, reply=reply, tasks=agent.last_tasks, recordId=agent.record_id,
                           outcome=agent.last_outcome,progress=memory.task(session['user_id'],session['current_company']))
        finally:
            mutex.release()

    @app.post('/api/chat/stream')
    def chat_stream():
        body = request.get_json()
        sid, message = body.get('session_id'), body.get('message')
        if not isinstance(sid, str) or not isinstance(message, str) or not 1 <= len(message.strip()) <= 8000:
            raise TaskError('请选择任务会话，并填写 1–8000 字符的消息。')
        session = chat_session(sid)
        if not (cfg.model.api_key or os.getenv('DEEPSEEK_API_KEY')):
            raise TaskError('请在右上角模型设置中填写 API Key 并测试连接。', 503)
        mutex = acquire_scope(session['user_id'],session['current_company'])

        events = queue.Queue(maxsize=128)
        disconnected = threading.Event()
        worker_state = {}

        def publish(event):
            while not disconnected.is_set():
                try:
                    events.put(event, timeout=.2)
                    return
                except queue.Full:
                    continue

        def worker():
            database = None
            loop = asyncio.new_event_loop()
            try:
                # Each streaming run owns its connection; request teardown can
                # close g.db as soon as the SSE response headers are sent.
                database = Database(cfg)
                memory = MemoryManager(database, cfg)
                kb = KnowledgeBase(database)
                agent = CoreAgent(database, kb, memory, FinanceTools(database, kb), LLMClient(cfg), cfg)
                year, month = map(int, session['current_month'].split('-')) if session['current_month'] else (None,None)

                async def run():
                    async for event in agent.process_stream(sid, session['user_id'],
                            session['current_company'], message.strip(), month, year):
                        if disconnected.is_set():
                            raise asyncio.CancelledError()
                        publish(event)

                task = loop.create_task(run())
                worker_state.update(loop=loop, task=task)
                if disconnected.is_set():
                    task.cancel()
                loop.run_until_complete(task)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                app.logger.error('Streaming request failed: %s', type(exc).__name__)
                publish({'type': 'error', 'message': '本次请求未完成，请重试；已执行的工具记录会保留。'})
            finally:
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.close()
                if database:
                    database.close()
                mutex.release()
                publish(None)

        thread = threading.Thread(target=worker, daemon=True, name=f'chat-{sid[:8]}')
        try:
            thread.start()
        except Exception:
            mutex.release()
            raise

        def generate():
            finished = False
            try:
                yield ': connected\n\n'
                while True:
                    try:
                        event = events.get(timeout=10)
                    except queue.Empty:
                        yield ': keep-alive\n\n'
                        continue
                    if event is None:
                        finished = True
                        break
                    yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                    if event['type'] == 'done':
                        finished = True
                        break
            finally:
                if not finished:
                    disconnected.set()
                    loop, task = worker_state.get('loop'), worker_state.get('task')
                    if loop and task and not loop.is_closed():
                        try:
                            loop.call_soon_threadsafe(task.cancel)
                        except RuntimeError:
                            pass

        return Response(generate(), mimetype='text/event-stream', headers={
            'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no',
        })

    return app


app = create_app()
if __name__ == '__main__':
    print('LedgerFlow | http://127.0.0.1:5002')
    app.run(host='127.0.0.1', port=5002, debug=False, use_reloader=False)

