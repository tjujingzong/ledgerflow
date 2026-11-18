"""Durable business tasks: scoped planning, evidence, preview, atomic commit and replay.

The operation ledger and invoice update share a SQLite transaction. A retry with
the same key returns the original result; a changed payload with that key fails.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import uuid

from src.knowledge.knowledge_base import KnowledgeBase
from src.tools.finance_tools import FinanceTools
from src.core.errors import TaskError


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


class TaskService:
    READ_KINDS = {"amounts", "compliance", "review"}
    WRITE_KINDS = {"purpose", "remark"}
    READ_TOOLS = {'query_invoice_amounts', 'query_bank_stats', 'query_all_amounts',
                  'check_purpose_compliance', 'analyze_finance', 'check_user_permission',
                  'search_documents', 'inspect_document_schema', 'validate_document_rows', 'read_document', 'analyze_document', 'compare_documents', 'search_knowledge', 'read_conversation'}

    def __init__(self, db):
        self.db = db
        self.kb = KnowledgeBase(db)
        self.tools = FinanceTools(db, self.kb)
        db.conn.execute("""CREATE TABLE IF NOT EXISTS business_tasks (
            task_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, company_id TEXT NOT NULL,
            kind TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
            document TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(user_id, request_key))""")
        db.conn.commit()
        if not db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_one_pending_change'").fetchone():
            # Preserve the most recent pending preview when upgrading older workspaces.
            seen = set()
            for row in db.conn.execute('SELECT document FROM business_tasks ORDER BY updated_at DESC').fetchall():
                task = json.loads(row[0])
                if task['status'] != 'waiting_confirmation':
                    continue
                scope = (task['userId'], task['companyId'])
                if scope in seen:
                    task['status'] = 'superseded'
                    self.event(task, 'plan', '已由同一企业的新预览替代；未保存。', 'superseded')
                    self.store(task)
                seen.add(scope)
            db.conn.execute("""CREATE UNIQUE INDEX idx_one_pending_change ON business_tasks(user_id,company_id)
                WHERE json_extract(document,'$.status')='waiting_confirmation'""")
            db.conn.commit()

    @contextmanager
    def transaction(self):
        self.db.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.conn.commit()
        except Exception:
            self.db.conn.rollback()
            raise

    def authorize(self, user_id, company_id, write=False):
        user = self.db.get_user(user_id)
        if not user:
            raise TaskError("操作者不存在，请重新选择。", 401)
        if not self.db.get_company(company_id):
            raise TaskError("企业不存在。", 404)
        if not user.can_read(company_id) or (write and not user.can_write(company_id)):
            raise TaskError("当前操作者没有该企业的修改权限。" if write else "当前操作者没有该企业的查看权限。", 403)
        return user

    def rules(self, company_id, month, year):
        return [{"id": r.rule_id, "name": r.rule_name, "version": r.version,
                 "effectiveDate": r.effective_date.isoformat(), "contentHash": digest(r.content)}
                for r in self.kb.query_rules_for_context(company_id, month, year)]

    def event(self, task, stage, message, status="completed"):
        task["events"].append({"stage": stage, "status": status, "message": message, "at": now()})

    def store(self, task):
        task["updatedAt"] = now()
        self.db.conn.execute("""INSERT INTO business_tasks VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(task_id) DO UPDATE SET document=excluded.document, updated_at=excluded.updated_at""",
            (task["id"], task["userId"], task["companyId"], task["kind"], task["requestKey"],
             task["fingerprint"], canonical(task), task["createdAt"], task["updatedAt"]))

    def get(self, task_id, user_id):
        row = self.db.conn.execute("SELECT document FROM business_tasks WHERE task_id=? AND user_id=?",
                                   (task_id, user_id)).fetchone()
        if not row:
            raise TaskError("任务不存在或不属于当前操作者。", 404)
        task = json.loads(row[0])
        self.authorize(user_id, task["companyId"])
        return task

    def list(self, user_id, company_id, limit=30):
        self.authorize(user_id, company_id)
        rows = self.db.conn.execute("""SELECT document FROM business_tasks
            WHERE user_id=? AND company_id=? ORDER BY updated_at DESC LIMIT ?""",
            (user_id, company_id, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def create(self, user_id, company_id, kind, params, request_key):
        if kind not in self.READ_KINDS | self.WRITE_KINDS:
            raise TaskError("不支持的任务类型。")
        user = self.authorize(user_id, company_id, write=kind in self.WRITE_KINDS)
        if not isinstance(request_key, str) or not 8 <= len(request_key) <= 160:
            raise TaskError("请提供 8–160 字符的操作编号，用于保护重复请求。")
        if not isinstance(params, dict):
            raise TaskError("任务参数必须是对象。")
        month, year = params.get("month"), params.get("year")
        if type(month) is not int or not 1 <= month <= 12 or type(year) is not int or not 2000 <= year <= 2100:
            raise TaskError("请明确选择有效账期（2000–2100 年，1–12 月）。")
        fingerprint = digest({"company": company_id, "kind": kind, "params": params})
        with self.transaction():
            previous = self.db.conn.execute("SELECT document,fingerprint FROM business_tasks WHERE user_id=? AND request_key=?",
                                            (user_id, request_key)).fetchone()
            if previous:
                if previous[1] != fingerprint:
                    raise TaskError("相同操作编号对应了不同内容，请刷新预览。", 409)
                return json.loads(previous[0])
            task = {"id": "task_" + uuid.uuid4().hex, "userId": user_id, "companyId": company_id,
                    "kind": kind, "params": params, "requestKey": request_key, "fingerprint": fingerprint,
                    "status": "running", "events": [], "createdAt": now(), "rules": self.rules(company_id, month, year)}
            self.event(task, "plan", "已锁定企业、账期与操作范围，校验操作者权限。")
            if kind in self.WRITE_KINDS:
                invoice_id, value = params.get("invoice_id"), params.get("value")
                if not isinstance(invoice_id, str) or not isinstance(value, str) or not value.strip() or len(value) > 500:
                    raise TaskError("请选择发票，并填写 1–500 字符的内容。")
                invoice = self.db.get_invoice(company_id, invoice_id)
                if not invoice or invoice.invoice_date.year != year or invoice.invoice_date.month != month:
                    raise TaskError("发票不在当前企业和账期内。", 404)
                task["before"] = invoice.to_dict()
                task["beforeHash"] = digest(task["before"])
                task["change"] = {"invoiceId": invoice_id, "field": kind, "before": getattr(invoice, kind) or "",
                                  "after": value.strip()}
                task["status"] = "waiting_confirmation"
                self.event(task, "preview", "已生成变更预览，尚未保存。", "waiting_confirmation")
                for row in self.db.conn.execute("SELECT document FROM business_tasks WHERE user_id=? AND company_id=? AND json_extract(document,'$.status')='waiting_confirmation'", (user_id,company_id)).fetchall():
                    previous_task = json.loads(row[0])
                    previous_task['status'] = 'superseded'
                    self.event(previous_task, 'plan', '用户修订了操作，旧预览已替代；未保存。', 'superseded')
                    self.store(previous_task)
            else:
                result = {}
                if kind in {"amounts", "review"}:
                    result["amounts"] = self.tools.query_all_amounts(user, company_id, month, year).data
                if kind in {"compliance", "review"}:
                    result["compliance"] = self.tools.check_purpose_compliance(user, company_id, month, year).data
                self.event(task, "execute", "已读取当前业务数据并应用对应账期的有效规则。")
                task["result"] = result
                task["evidenceHash"] = digest({"result": result, "rules": task["rules"]})
                task["status"] = "completed"
                self.event(task, "verify", "查询完成；结果快照与规则指纹已归档。")
            self.store(task)
        return task

    def execute_read(self, user_id, company_id, name, arguments, request_key):
        """All model reads use the same durable plan/execute/verify ledger as writes."""
        if name not in self.READ_TOOLS or not isinstance(arguments, dict):
            raise TaskError('不支持的查询工具或参数。')
        user = self.authorize(user_id, company_id)
        fingerprint = digest({'company': company_id, 'tool': name, 'arguments': arguments})
        with self.transaction():
            # Read retries deliberately query again: task evidence describes current data.
            task = {'id': 'task_' + uuid.uuid4().hex, 'userId': user_id, 'companyId': company_id,
                    'kind': 'query', 'params': {'tool': name, **arguments}, 'requestKey': request_key,
                    'fingerprint': fingerprint, 'status': 'running', 'events': [], 'createdAt': now(), 'rules': []}
            month, year = arguments.get('month'), arguments.get('year')
            if type(month) is int and 1 <= month <= 12 and type(year) is int and 2000 <= year <= 2100:
                task['rules'] = self.rules(company_id, month, year)
            self.event(task, 'plan', '已锁定企业、操作者和查询参数。')
            try:
                result = getattr(self.tools, name)(user, company_id, **arguments)
            except (TaskError, ValueError, TypeError) as exc:
                from src.tools.finance_tools import ToolResult
                result = ToolResult(False, None, str(exc))
            task['result'] = {'success': result.success, 'data': result.data, 'error': result.error,
                              'sourceRule': result.source_rule}
            task['status'] = 'completed' if result.success else 'failed'
            self.event(task, 'execute', '已读取当前数据库。' if result.success else result.error,
                       'completed' if result.success else 'failed')
            task['evidenceHash'] = digest({'result': task['result'], 'rules': task['rules']})
            self.event(task, 'verify', '结果、查询口径及规则指纹已归档。' if result.success else '查询未完成，不能解释为零。', task['status'])
            self.store(task)
        return task, result

    def confirm(self, task_id, user_id):
        problem = None
        with self.transaction():
            task = self.get(task_id, user_id)
            self.authorize(user_id, task["companyId"], write=True)
            if task["status"] == "completed":
                return task
            if task["status"] != "waiting_confirmation":
                raise TaskError("任务当前不能保存，请重新生成预览。", 409)
            authority=task['params'].get('authority')
            if authority:
                from src.platform.registry import Registry
                policy=Registry(self.db).resolve(user_id,task['companyId'],authority.get('agentId'))
                if 'invoice_change' not in policy['tools'] or policy['fingerprint']!=authority.get('fingerprint'):
                    raise TaskError('预览对应的Agent或能力版本已变化，请重新预览再确认。',409)
            invoice = self.db.get_invoice(task["companyId"], task["change"]["invoiceId"])
            current_rules = self.rules(task["companyId"], task["params"]["month"], task["params"]["year"])
            if not invoice or digest(invoice.to_dict()) != task["beforeHash"] or current_rules != task["rules"]:
                task["status"] = "stale"
                problem = "发票或规则已变更，本次预览已失效。请重新核对后保存。"
                self.event(task, "verify", problem, "stale")
            else:
                field = task["kind"]  # Fixed allowlist; never accept a SQL column from user input.
                if field not in self.WRITE_KINDS:
                    raise TaskError("该任务不是写入任务。", 409)
                self.db.conn.execute(f"UPDATE invoices SET {field}=?, updated_at=CURRENT_TIMESTAMP WHERE company_id=? AND invoice_id=?",
                                     (task["change"]["after"], task["companyId"], invoice.invoice_id))
                self.event(task, "execute", "已保存用户确认的变更。")
                updated = self.db.get_invoice(task["companyId"], invoice.invoice_id)
                if not updated or getattr(updated, field) != task["change"]["after"]:
                    raise TaskError("保存后的数据核对未通过，操作已回滚。", 500)
                task["result"] = {"verified": True, "invoice": updated.to_dict()}
                task["evidenceHash"] = digest({"result": task["result"], "rules": task["rules"]})
                task["status"] = "completed"
                self.event(task, "verify", "重新读取的值与确认内容一致，保存和执行凭据已在同一事务提交。")
            self.store(task)
        if problem:
            raise TaskError(problem, 409)
        return task

    def cancel(self, task_id, user_id):
        with self.transaction():
            task = self.get(task_id, user_id)
            if task["status"] != "waiting_confirmation":
                raise TaskError("仅待确认任务可取消。", 409)
            task["status"] = "cancelled"
            self.event(task, "preview", "用户已取消，未修改业务数据。", "cancelled")
            self.store(task)
        return task
