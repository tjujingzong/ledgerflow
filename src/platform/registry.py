"""Versioned agent/capability catalog with runtime revocation and scoped grants.

Configuration selects trusted implementations. A prompt or uploaded skill cannot
register Python, SQL, endpoints or credentials, nor enlarge the caller's grants.
"""
from datetime import datetime, timezone
import copy
import hashlib
import json
import re
from src.core.errors import TaskError


def stamp():
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)


READ_TOOLS = {
    'query_invoice_amounts': '发票金额', 'query_bank_stats': '银行收支',
    'query_all_amounts': '财务概览', 'check_purpose_compliance': '用途核验',
    'analyze_finance': '财务语义分析', 'check_user_permission': '权限查询',
    'search_documents': '检索文件原文', 'inspect_document_schema': '资料字段契约', 'analyze_document': '文件表格计算',
    'validate_document_rows': '逐行勾稽核验',
    'compare_documents': '跨文件核对', 'read_document': '原文回溯',
    'search_knowledge': '知识检索',
    'read_conversation': '对话原文回溯',
}
WRITE_TOOLS = {'invoice_change': '发票用途与备注变更', 'memory_write': '长期记忆维护'}
BUILTINS = {**READ_TOOLS, **WRITE_TOOLS}


class Registry:
    def __init__(self, db):
        self.db = db

    def authorize(self, user, company, write=False):
        principal = self.db.get_user(user)
        if not principal or not principal.can_read(company) or write and not principal.can_write(company):
            raise TaskError('没有当前企业的配置权限。' if write else '没有当前企业的访问权限。', 403)
        return principal

    def bootstrap(self):
        """Only fill missing catalog objects; never overwrite administrator edits."""
        for company in self.db.get_all_companies():
            cid = company.company_id
            for key, label in BUILTINS.items():
                self._seed(cid, 'capability', key, {'id': key, 'name': label, 'type': 'tool',
                    'description': label, 'tools': [key], 'instructions': '', 'tags': []})
            skills = [
                ('finance_review', '账期复核', ['query_all_amounts', 'analyze_finance', 'check_purpose_compliance'],
                 '金额分别统计，核验缺口时保留完整待办，不推断发票与流水付款关系。'),
                ('document_review', '资料审阅与核算', ['search_documents', 'inspect_document_schema', 'read_document', 'analyze_document', 'compare_documents', 'validate_document_rows'],
                 '先读取字段契约和候选类型，再用原文列名计算；金额由工具计算，引用文件版本和页码、段落或行号。遇到多个字段候选先消歧。'),
                ('purpose_completion', '用途补录', ['check_purpose_compliance', 'invoice_change'],
                 '仅使用用户明确提供的用途，先预览，局部更正保留其他项目，确认后回读。'),
            ]
            for key, label, tools, instructions in skills:
                self._seed(cid, 'capability', key, {'id': key, 'name': label, 'type': 'skill',
                    'description': label, 'tools': tools, 'instructions': instructions, 'tags': []})
            defaults = [
                ('ledger', '账脉主理', list(BUILTINS) + [s[0] for s in skills], ['analyst', 'reviewer'],
                 '协助办理财税任务。复杂问题可委派只读分析，最终修改仍由当前用户确认。'),
                ('analyst', '资料分析员', ['finance_review', 'document_review', 'search_knowledge'], [],
                 '负责资料查找、表格计算和跨表核对，不提出写库或记忆修改操作。'),
                ('reviewer', '用途复核员', ['finance_review', 'search_knowledge'], [],
                 '负责财务查询与用途规则复核，只读。明确指出缺少资料与规则适用边界。'),
            ]
            for key, label, capabilities, delegates, prompt in defaults:
                self._seed(cid, 'agent', key, {'id': key, 'name': label, 'prompt': prompt,
                    'model': '', 'capabilities': capabilities, 'delegates': delegates,
                    'max_steps': 12, 'context_chars': 40000})
        self.db.conn.commit()
        self._upgrade_system_defaults()

    def _upgrade_system_defaults(self):
        """Version only untouched system defaults; keep all user edits/revocations."""
        for company in self.db.get_all_companies():
            cid = company.company_id
            for kind, key, field in [('capability', 'document_review', 'tools'),
                                     ('agent', 'ledger', 'capabilities')]:
                row = self.db.conn.execute('''SELECT v.document,v.created_by,h.revision FROM platform_heads h
                    JOIN platform_versions v USING(company_id,kind,object_id,revision)
                    WHERE h.company_id=? AND h.kind=? AND h.object_id=?''', (cid, kind, key)).fetchone()
                if not row or row['created_by'] != 'system':
                    continue
                document = json.loads(row['document'])
                additions = [tool for tool in ['inspect_document_schema', 'validate_document_rows']
                             if tool not in document.get(field, [])]
                if not additions:
                    continue
                revision = row['revision'] + 1
                document[field] = [*document[field], *additions]
                self.db.conn.execute('INSERT INTO platform_versions VALUES (?,?,?,?,?,?,?)',
                    (cid, kind, key, revision, dumps(document), 'system', stamp()))
                self.db.conn.execute('UPDATE platform_heads SET revision=? WHERE company_id=? AND kind=? AND object_id=?',
                    (revision, cid, kind, key))
                self.audit('system', cid, 'upgrade_default', f'{kind}:{key}',
                           {'revision': revision, 'addedReadTools': additions})
        self.db.conn.commit()

    def _seed(self, company, kind, key, document):
        if self.db.conn.execute('SELECT 1 FROM platform_heads WHERE company_id=? AND kind=? AND object_id=?',
                                (company, kind, key)).fetchone():
            return
        self.db.conn.execute('INSERT OR IGNORE INTO platform_versions VALUES (?,?,?,?,?,?,?)',
                             (company, kind, key, 1, dumps(document), 'system', stamp()))
        self.db.conn.execute('INSERT OR IGNORE INTO platform_heads VALUES (?,?,?,?,1)', (company, kind, key, 1))

    def get(self, company, kind, key, revision=None):
        head = self.db.conn.execute('SELECT revision,enabled FROM platform_heads WHERE company_id=? AND kind=? AND object_id=?',
                                    (company, kind, key)).fetchone()
        if not head:
            raise TaskError('配置不存在。', 404)
        row = self.db.conn.execute('SELECT * FROM platform_versions WHERE company_id=? AND kind=? AND object_id=? AND revision=?',
                                   (company, kind, key, revision or head['revision'])).fetchone()
        if not row:
            raise TaskError('配置版本不存在。', 404)
        return {**json.loads(row['document']), 'revision': row['revision'], 'enabled': bool(head['enabled']),
                'currentRevision': head['revision'], 'createdAt': row['created_at']}

    def list(self, company, kind):
        return [self.get(company, kind, row[0]) for row in self.db.conn.execute(
            'SELECT object_id FROM platform_heads WHERE company_id=? AND kind=? ORDER BY object_id', (company, kind))]

    def audit(self, user, company, action, target, details):
        self.db.conn.execute('INSERT INTO platform_audit(company_id,user_id,action,target,details,created_at) VALUES (?,?,?,?,?,?)',
                             (company, user, action, target, dumps(details), stamp()))

    def save(self, user, company, kind, document, expected=None):
        self.authorize(user, company, True)
        if kind not in {'agent', 'capability'} or not isinstance(document, dict):
            raise TaskError('配置类型无效。')
        key = document.get('id', '')
        if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_]{1,63}', key):
            raise TaskError('编号须为2–64位小写字母、数字或下划线，以字母开头。')
        name = document.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise TaskError('名称应为1–80字符。')
        if kind == 'agent':
            allowed = {'id', 'name', 'prompt', 'model', 'capabilities', 'delegates', 'max_steps', 'context_chars'}
            if not isinstance(document.get('prompt', ''), str) or len(document.get('prompt', '')) > 6000:
                raise TaskError('Agent提示词最长6000字符。')
            for field in ['capabilities', 'delegates']:
                values = document.get(field, [])
                if not isinstance(values, list) or len(values) > 40 or any(not isinstance(v, str) for v in values):
                    raise TaskError(f'{field}须为至多40项的编号列表。')
            for cap in document.get('capabilities', []):
                self.get(company, 'capability', cap)
            for agent in document.get('delegates', []):
                if agent == key:
                    raise TaskError('不能委派给自身。')
                self.get(company, 'agent', agent)
            if not isinstance(document.get('model', ''), str) or len(document.get('model', '')) > 120:
                raise TaskError('模型名称无效。')
            for field, low, high, default in [('max_steps', 1, 12, 12), ('context_chars', 12000, 60000, 40000)]:
                if type(document.get(field, default)) is not int or not low <= document.get(field, default) <= high:
                    raise TaskError(f'{field}须在{low}至{high}之间。')
        else:
            allowed = {'id', 'name', 'type', 'description', 'tools', 'instructions', 'tags'}
            if document.get('type') not in {'tool', 'skill', 'knowledge'}:
                raise TaskError('能力类型须为tool、skill或knowledge。')
            tools = document.get('tools', [])
            if not isinstance(tools, list) or len(tools) > 20 or any(v not in BUILTINS for v in tools):
                raise TaskError('能力只能引用注册过的可信工具。')
            if document['type'] == 'tool' and (key not in BUILTINS or tools != [key]):
                raise TaskError('工具实现不可由配置替换；请新建Skill组合已有工具。')
            if document['type'] == 'knowledge' and tools:
                raise TaskError('知识能力不能授予工具权限。')
            if any(not isinstance(document.get(f, ''), str) or len(document.get(f, '')) > 6000
                   for f in ['instructions', 'description']):
                raise TaskError('能力描述或指引最长6000字符。')
            if not isinstance(document.get('tags', []), list) or len(dumps(document.get('tags', []))) > 500:
                raise TaskError('知识标签格式无效。')
        if set(document) - allowed:
            raise TaskError('配置包含不支持的字段：' + ','.join(sorted(set(document) - allowed)))
        self.db.conn.execute('BEGIN IMMEDIATE')
        try:
            head = self.db.conn.execute('SELECT * FROM platform_heads WHERE company_id=? AND kind=? AND object_id=?',
                                        (company, kind, key)).fetchone()
            if head and expected != head['revision']:
                raise TaskError('配置已被更新，请读取最新版本再保存。', 409)
            if not head and expected not in (None, 0):
                raise TaskError('配置不存在，不能更新指定版本。', 409)
            revision = head['revision'] + 1 if head else 1
            self.db.conn.execute('INSERT INTO platform_versions VALUES (?,?,?,?,?,?,?)',
                                 (company, kind, key, revision, dumps(document), user, stamp()))
            self.db.conn.execute('INSERT INTO platform_heads VALUES (?,?,?,?,1) ON CONFLICT(company_id,kind,object_id) DO UPDATE SET revision=excluded.revision',
                                 (company, kind, key, revision))
            self.audit(user, company, 'publish_' + kind, key, {'revision': revision, 'previous': expected})
            self.db.conn.commit()
        except Exception:
            self.db.conn.rollback()
            raise
        return self.get(company, kind, key)

    def toggle(self, user, company, kind, key, enabled, expected):
        self.authorize(user, company, True)
        if type(enabled) is not bool:
            raise TaskError('enabled须为布尔值。')
        with self.db._transaction() as conn:
            cursor = conn.execute('UPDATE platform_heads SET enabled=? WHERE company_id=? AND kind=? AND object_id=? AND revision=?',
                                  (int(enabled), company, kind, key, expected))
            if cursor.rowcount != 1:
                raise TaskError('配置已变化，请刷新。', 409)
            self.audit(user, company, 'enable' if enabled else 'disable', f'{kind}:{key}', {'revision': expected})
        return self.get(company, kind, key)

    def resolve(self, user, company, agent_id='ledger', ceiling=None):
        self.authorize(user, company)
        agent = self.get(company, 'agent', agent_id)
        if not agent['enabled']:
            raise TaskError('该Agent已停用，请选择其他Agent。', 409)
        tools, skills, knowledge, versions, unavailable = set(), [], [], {}, []
        for key in agent.get('capabilities', []):
            cap = self.get(company, 'capability', key)
            versions[key] = {'revision': cap['revision'], 'enabled': cap['enabled']}
            if not cap['enabled']:
                unavailable.append(key)
                continue
            permitted = []
            for tool in cap.get('tools', []):
                dependency = self.get(company, 'capability', tool)
                versions[tool] = {'revision': dependency['revision'], 'enabled': dependency['enabled']}
                if dependency['enabled']:
                    permitted.append(tool)
                else:
                    unavailable.append(tool)
            tools.update(permitted)
            if cap['type'] == 'skill':
                skills.append({'id': key, 'revision': cap['revision'], 'instructions': cap.get('instructions', ''),
                               'tools': permitted})
            elif cap['type'] == 'knowledge':
                knowledge.append({'id': key, 'revision': cap['revision'], 'text': cap.get('instructions', ''),
                                  'tags': cap.get('tags', [])})
        if ceiling is not None:
            tools &= set(ceiling)
        value = {'agent': agent, 'tools': sorted(tools), 'skills': skills, 'knowledge': knowledge,
                 'versions': versions, 'unavailable': sorted(set(unavailable))}
        value['fingerprint'] = hashlib.sha256(dumps(value).encode()).hexdigest()
        return value

    def assert_tool(self, user, company, snapshot, tool):
        # Both the turn's captured grants and current kill switches must allow it.
        live = self.resolve(user, company, snapshot['agent']['id'])
        if tool not in snapshot['tools'] or tool not in live['tools']:
            raise TaskError(f'当前Agent未获授权或能力已停用：{tool}。本次未执行。', 403)
        for key, version in snapshot['versions'].items():
            current = live['versions'].get(key)
            if current is None or current != version:
                raise TaskError('能力配置在本轮期间已变化，请重新发起任务。', 409)
        return live

    def delegate(self, user, company, snapshot, target):
        if target not in snapshot['agent'].get('delegates', []):
            raise TaskError('当前Agent未获授权委派给该Agent。', 403)
        live = self.resolve(user, company, snapshot['agent']['id'])
        if target not in live['agent'].get('delegates', []):
            raise TaskError('委派权限已撤回。', 403)
        return self.resolve(user, company, target, ceiling=set(snapshot['tools']) & set(live['tools']) & set(READ_TOOLS))

    def history(self, company, kind, key):
        return [self.get(company, kind, key, row[0]) for row in self.db.conn.execute(
            'SELECT revision FROM platform_versions WHERE company_id=? AND kind=? AND object_id=? ORDER BY revision DESC',
            (company, kind, key))]
