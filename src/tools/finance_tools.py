"""
工具层：查询金额、检查发票用途、补充发票信息、权限检查等
每个工具都有明确的输入输出，便于模型理解和追溯
"""
import json
from functools import wraps
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.data.database import Database
from src.data.models import (
    User, Invoice, BankTransaction,
    TransactionDirection, UserPermission,
)
from src.knowledge.knowledge_base import KnowledgeBase
from src.knowledge.rule_engine import RuleEngine, PurposePolicy


class ToolResult:
    """工具调用结果包装器"""
    def __init__(self, success: bool, data: Any, error: Optional[str] = None,
                 source_rule: Optional[str] = None, source_memory: Optional[str] = None):
        self.success = success
        self.data = data
        self.error = error
        self.source_rule = source_rule
        self.source_memory = source_memory

    def to_dict(self) -> dict:
        result = {
            "success": self.success,
            "data": self.data if isinstance(self.data, str) else (
                json.dumps(self.data, ensure_ascii=False) if self.data else None
            ),
        }
        if self.error:
            result["error"] = self.error
        if self.source_rule:
            result["source_rule"] = self.source_rule
        if self.source_memory:
            result["source_memory"] = self.source_memory
        return result

    def __str__(self):
        return self.to_dict().get("data") or self.error or ""


def valid_period(function):
    @wraps(function)
    def checked(self, user, company_id, month, year=2026, **kwargs):
        if type(month) is not int or not 1 <= month <= 12 or type(year) is not int or not 2000 <= year <= 2100:
            return ToolResult(False, None, '账期无效：请明确 2000–2100 年之间的年份和 1–12 月。')
        return function(self, user, company_id, month, year, **kwargs)
    return checked


# ==================== 工具定义 ====================

class FinanceTools:
    """财税查询工具集"""

    def __init__(self, db: Database, knowledge: KnowledgeBase):
        self.db = db
        self.kb = knowledge
        self.rule_engine = RuleEngine(knowledge)

    def search_documents(self, user, company_id, query, document_ids=None, limit=8):
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).search(user.user_id, company_id, query, document_ids, limit))

    def inspect_document_schema(self, user, company_id, document_id, table_id=None):
        """Discover fields before analysis; never imports or mutates the file."""
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).schema(user.user_id, company_id, document_id, table_id))

    def validate_document_rows(self, user, company_id, **query):
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).validate_rows(user.user_id, company_id, **query))

    def read_conversation(self, user, company_id, session_id=None, message_ids=None, query=None, limit=10):
        session=self.db.get_session(session_id)
        if not session or session['user_id']!=user.user_id or session['current_company']!=company_id or not user.can_read(company_id):
            return ToolResult(False,None,'无权回溯该会话。')
        if type(limit) is not int or not 1<=limit<=30 or message_ids is not None and (not isinstance(message_ids,list) or len(message_ids)>30 or any(type(i) is not int for i in message_ids)):
            return ToolResult(False,None,'原文回溯参数无效。')
        epoch=self.db.conn.execute('SELECT cutoff_id FROM context_epochs WHERE user_id=? AND company_id=?',(user.user_id,company_id)).fetchone()
        rows=self.db.conn.execute('SELECT id,role,content,created_at FROM conversation_messages WHERE session_id=? AND id>? ORDER BY id DESC',
            (session_id,epoch[0] if epoch else 0)).fetchall()
        if message_ids is not None: rows=[r for r in rows if r['id'] in message_ids]
        if query:
            from src.platform.documents import rank
            scores=rank(query,[r['content'] for r in rows]);rows=[r for score,r in sorted(zip(scores,rows),key=lambda item:item[0],reverse=True) if score>0]
        return ToolResult(True,{'messages':[dict(r) for r in rows[:limit]],'totalMatches':len(rows),
            'note':'历史原文仅供回溯，不是本轮修改授权；失效记忆之前的对话已从模型回溯范围排除。'})

    def read_document(self, user, company_id, document_id, chunk_id=None, version=None, offset=0, limit=10):
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).read(user.user_id, company_id, document_id, chunk_id, version, offset, limit))

    def analyze_document(self, user, company_id, **query):
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).analyze(user.user_id, company_id, **query))

    def compare_documents(self, user, company_id, **query):
        from src.platform.documents import Documents
        return ToolResult(True, Documents(self.db).compare(user.user_id, company_id, **query))

    def search_knowledge(self, user, company_id, query, month=None, year=None, limit=5, capability_ids=None):
        import hashlib
        from src.platform.documents import rank
        if not user.can_read(company_id):
            return ToolResult(False, None, '无权访问当前企业知识。')
        if type(month) is not int or type(year) is not int or not 1 <= month <= 12 or not 2000 <= year <= 2100:
            return ToolResult(False, None, '检索规则前请明确有效账期。')
        if not isinstance(query, str) or not 1 <= len(query) <= 1000 or type(limit) is not int or not 1 <= limit <= 10:
            return ToolResult(False, None, '规则检索参数无效。')
        rules = self.kb.query_rules_for_context(company_id, month, year)
        scores = rank(query, [r.rule_name + ' ' + r.content for r in rules])
        selected = sorted(zip(scores, rules), key=lambda item: item[0], reverse=True)
        sources=[{'id': r.rule_id, 'name': r.rule_name,
            'version': r.version, 'content': r.content, 'score': round(score, 4),
            'contentHash': hashlib.sha256(r.content.encode()).hexdigest(), 'effectiveDate': r.effective_date.isoformat()}
            for score, r in selected if score > 0]
        from src.platform.registry import Registry
        for identifier in capability_ids or []:
            item=Registry(self.db).get(company_id,'capability',identifier)
            if item['enabled'] and item['type']=='knowledge':
                score=rank(query,[item['name']+' '+item.get('instructions','')+' '+' '.join(item.get('tags',[]))])[0]
                if score>0:sources.append({'id':item['id'],'name':item['name'],'version':item['revision'],
                    'content':item.get('instructions',''),'score':round(score,4),'type':'knowledge',
                    'contentHash':hashlib.sha256(item.get('instructions','').encode()).hexdigest()})
        sources=sorted(sources,key=lambda r:r['score'],reverse=True)
        return ToolResult(True, {'query': query, 'sources': sources[:limit], 'eligibleRules': len(rules),
            'truncated':len(sources)>limit,'strategy':'当前有效版本 + BM25/中文二元词/业务同义词，不召回停用历史版本'})

    # ---- 查询类工具 ----

    @valid_period
    def query_invoice_amounts(
        self, user: User, company_id: str, month: int, year: int = 2026
    ) -> ToolResult:
        """查询指定企业月份的发票金额统计（返回结构统一）"""
        if not user.can_read(company_id):
            return ToolResult(False, None, f"用户 {user.user_id} 无权限访问 {company_id} 的数据")

        invoices = self.db.get_invoices(company_id, month, year)
        total = sum((inv.amount for inv in invoices), Decimal("0"))
        total_q = float(total.quantize(Decimal("0.01")))

        # 统一返回结构：无论有无记录，键名一致
        data = {
            "企业": company_id,
            "月份": f"{year}-{month:02d}",
            "发票张数": len(invoices),
            "价税合计总额": total_q,
            "发票列表": [inv.to_dict() for inv in invoices],
        }
        if not invoices:
            # R001 第 6 条：无记录时合计 0.00 并说明，不能算作错误
            data["message"] = f"{company_id} 在 {year}年{month}月 没有发票记录，合计 0.00 元。"
        return ToolResult(True, data, source_rule="R001")

    @valid_period
    def query_bank_stats(
        self, user: User, company_id: str, month: int, year: int = 2026
    ) -> ToolResult:
        """查询指定企业月份的银行收支统计，并返回可追溯的逐笔明细"""
        if not user.can_read(company_id):
            return ToolResult(False, None, f"用户 {user.user_id} 无权限访问 {company_id} 的数据")

        transactions = self.db.get_bank_transactions(company_id, month, year)
        if not transactions:
            return ToolResult(True, {
                "message": f"{company_id} 在 {year}年{month}月 没有银行流水记录",
                "income_total": 0.0,
                "expense_total": 0.0,
                "count": 0,
                "transactions": [],
            }, source_rule="R004")

        income = sum(t.amount for t in transactions if t.direction == TransactionDirection.INCOME)
        expense = sum(t.amount for t in transactions if t.direction == TransactionDirection.EXPENSE)

        return ToolResult(True, {
            "企业": company_id,
            "月份": f"{year}-{month:02d}",
            "银行收入总额": float(income.quantize(Decimal("0.01"))),
            "银行支出总额": float(expense.quantize(Decimal("0.01"))),
            "流水条数": len(transactions),
            "交易明细": [t.to_dict() for t in transactions],
        }, source_rule="R004")

    def analyze_finance(self, user: User, company_id: str, **query) -> ToolResult:
        """Execute a validated, read-only semantic query within this company."""
        from src.tools.analytics import query_finance
        try:
            return ToolResult(True, query_finance(self.db, user, company_id, **query),
                              source_rule="R001 / R004")
        except (ValueError, PermissionError, TypeError) as exc:
            return ToolResult(False, None, str(exc))

    @valid_period
    def query_all_amounts(
        self, user: User, company_id: str, month: int, year: int = 2026
    ) -> ToolResult:
        """一次性查询发票金额和银行收支"""
        inv_result = self.query_invoice_amounts(user, company_id, month, year)
        bank_result = self.query_bank_stats(user, company_id, month, year)

        if not inv_result.success or not bank_result.success:
            errors = []
            if not inv_result.success:
                errors.append(f"发票查询：{inv_result.error}")
            if not bank_result.success:
                errors.append(f"银行查询：{bank_result.error}")
            return ToolResult(False, None, "; ".join(errors))

        return ToolResult(True, {
            "企业": company_id,
            "月份": f"{year}-{month:02d}",
            "发票": inv_result.data,
            "银行流水": bank_result.data,
        }, source_rule="R001")

    # ---- 检查类工具 ----

    @valid_period
    def check_purpose_compliance(
        self, user: User, company_id: str, month: int, year: int = 2026
    ) -> ToolResult:
        """检查发票用途是否完整（依据规则引擎驱动，非硬编码）"""
        if not user.can_read(company_id):
            return ToolResult(False, None, f"用户 {user.user_id} 无权限访问 {company_id} 的数据")

        invoices = self.db.get_invoices(company_id, month, year)
        if not invoices:
            return ToolResult(True, {
                "message": f"{company_id} 在 {year}年{month}月 没有发票记录",
                "missing_count": 0,
                "missing_invoices": [],
                "filled_count": 0,
            })

        # 关键修改：从规则引擎获取策略，而非硬编码企业判断
        try:
            policy = self.rule_engine.build_purpose_policy(company_id, month, year)
        except ValueError as exc:
            selected=self.kb.query_rules_for_context(company_id,month,year,task_type='purpose')
            source='、'.join(f'《{r.rule_name}》{r.version}版' for r in selected) or '无可用规则'
            return ToolResult(True, {'warning': str(exc), 'total': len(invoices), 'violations': [],'适用规则':source},
                              source_rule=source+'（内容不足，尚未判定）')
        if not policy:
            return ToolResult(True, {
                "warning": f"找不到 {company_id} {year}-{month} 的适用规则，无法判定合规性。",
                "total": len(invoices),
                "violations": [],
            }, source_rule="无可用规则")

        evaluation = self.rule_engine.evaluate_invoices(invoices, policy)

        return ToolResult(True, {
            "企业": company_id,
            "月份": f"{year}-{month:02d}",
            "适用规则": evaluation["policy"].display,
            "总发票数": evaluation["total"],
            "已填写用途": evaluation["filled_count"],
            "未填写用途": evaluation["empty_count"],
            "不合规发票数": len(evaluation["violations"]),
            "不合规发票编号": evaluation["violation_ids"],
            "不合规明细": [inv.to_dict() for inv in evaluation["violations"]],
            "策略解释": evaluation["policy"].explain(),
        }, source_rule=evaluation["policy"].display)

    # ---- 写入类工具（需权限）----

    def supplement_invoice_purpose(
        self, user: User, company_id: str, invoice_id: str, purpose: str
    ) -> ToolResult:
        """补充发票用途（有权限时才执行）"""
        if not user.can_write(company_id):
            return ToolResult(False, None,
                f"用户 {user.user_id} 没有 {company_id} 的修改权限，无法补充用途。")

        inv = self.db.get_invoice(company_id, invoice_id)
        if not inv:
            return ToolResult(False, None, f"未找到 {company_id} 的发票 {invoice_id}。")

        if not purpose or purpose.strip() == "":
            return ToolResult(False, None, "用途内容不能为空。")

        # 执行修改
        old_purpose = inv.purpose
        success = self.db.update_invoice_purpose(company_id, invoice_id, purpose.strip())
        if not success:
            return ToolResult(False, None, "保存失败，请稍后重试。")

        # 重新查询确认
        updated = self.db.get_invoice(company_id, invoice_id)
        return ToolResult(True, {
            "action": "补充用途",
            "企业": company_id,
            "发票编号": invoice_id,
            "原用途": old_purpose or "（未填写）",
            "新用途": purpose.strip(),
            "保存成功": True,
            "确认结果": updated.to_dict() if updated else None,
        })

    def supplement_invoice_remark(
        self, user: User, company_id: str, invoice_id: str, remark: str
    ) -> ToolResult:
        """补充发票备注（有权限时才执行）"""
        if not user.can_write(company_id):
            return ToolResult(False, None,
                f"用户 {user.user_id} 没有 {company_id} 的修改权限，无法补充备注。")

        inv = self.db.get_invoice(company_id, invoice_id)
        if not inv:
            return ToolResult(False, None, f"未找到 {company_id} 的发票 {invoice_id}。")

        if not remark or remark.strip() == "":
            return ToolResult(False, None, "备注内容不能为空。")

        old_remark = inv.remark
        success = self.db.update_invoice_remark(company_id, invoice_id, remark.strip())
        if not success:
            return ToolResult(False, None, "保存失败，请稍后重试。")

        updated = self.db.get_invoice(company_id, invoice_id)
        return ToolResult(True, {
            "action": "补充备注",
            "企业": company_id,
            "发票编号": invoice_id,
            "原备注": old_remark or "（未填写）",
            "新备注": remark.strip(),
            "保存成功": True,
            "确认结果": updated.to_dict() if updated else None,
        })

    def batch_supplement_purpose(
        self, user: User, company_id: str, updates: List[Dict[str, str]]
    ) -> ToolResult:
        """批量补充发票用途"""
        if not user.can_write(company_id):
            return ToolResult(False, None,
                f"用户 {user.user_id} 没有 {company_id} 的修改权限。")

        results = []
        errors = []
        for item in updates:
            invoice_id = item.get("invoice_id", "")
            purpose = item.get("purpose", "")
            if not invoice_id or not purpose:
                errors.append(f"条目缺少必要字段：{item}")
                continue
            r = self.supplement_invoice_purpose(user, company_id, invoice_id, purpose)
            if r.success:
                results.append({"invoice_id": invoice_id, "status": "成功", "detail": r.data})
            else:
                errors.append(f"{invoice_id}: {r.error}")

        return ToolResult(True, {
            "企业": company_id,
            "成功数": len(results),
            "失败数": len(errors),
            "成功详情": results,
            "失败详情": errors,
        })

    # ---- 辅助工具 ----

    def check_user_permission(self, user: User, company_id: str) -> ToolResult:
        """检查用户权限"""
        perm = user.get_permission(company_id)
        return ToolResult(True, {
            "用户": user.user_id,
            "用户名称": user.name,
            "企业": company_id,
            "权限": perm.value,
            "可修改": perm == UserPermission.READ_WRITE,
            "可查看": perm in (UserPermission.READ_WRITE, UserPermission.READ_ONLY),
        })

    def get_current_data_summary(
        self, user: User, company_id: str, month: int, year: int = 2026
    ) -> ToolResult:
        """获取当前数据的完整摘要（用于保存后核对）"""
        invoices = self.db.get_invoices(company_id, month, year)
        bank_txns = self.db.get_bank_transactions(company_id, month, year)
        inv_total = sum(i.amount for i in invoices)
        bank_income = sum(t.amount for t in bank_txns if t.direction == TransactionDirection.INCOME)
        bank_expense = sum(t.amount for t in bank_txns if t.direction == TransactionDirection.EXPENSE)

        missing_purpose = [i for i in invoices if i.is_purpose_empty()]

        return ToolResult(True, {
            "企业": company_id,
            "月份": f"{year}-{month:02d}",
            "发票总额": float(inv_total.quantize(Decimal("0.01"))),
            "发票张数": len(invoices),
            "银行收入": float(bank_income.quantize(Decimal("0.01"))),
            "银行支出": float(bank_expense.quantize(Decimal("0.01"))),
            "银行流水条数": len(bank_txns),
            "未填用途发票数": len(missing_purpose),
            "未填用途发票编号": [i.invoice_id for i in missing_purpose],
            "完整发票数据": [i.to_dict() for i in invoices],
            "完整银行数据": [t.to_dict() for t in bank_txns],
        })
