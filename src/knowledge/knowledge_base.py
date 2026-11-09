"""
知识库管理：规则导入、查询、版本控制、启用/停用
包含 5 条初始规则（R001-R004），支持按企业/月份/状态筛选

设计要点（创新）：
- 规则版本冲突检测：同一 rule_id 多个版本时按生效日期取最新
- 企业匹配：精确匹配 applicable_companies
- 时间匹配：按查询月份筛选生效规则
- 任务类型筛选：purpose/amount/bank 分别返回对应规则
"""
from datetime import date
from typing import List, Optional
from src.data.database import Database
from src.data.models import KnowledgeRule, RuleStatus


class KnowledgeBase:
    """知识库管理器"""

    def __init__(self, db: Database):
        self.db = db

    def bootstrap(self):
        """导入初始规则清单（来自《业务规则》）"""
        initial_rules = [
            KnowledgeRule(
                rule_id="R001",
                rule_name="金额统计说明",
                version="1.0",
                applicable_companies=["C001", "C002"],
                effective_date=date(2026, 1, 1),
                status=RuleStatus.ACTIVE,
                content=(
                    "1. 发票金额表示价税合计。发票总额为所选企业、月份的全部发票金额之和；"
                    "是否填写用途不影响金额查询。\n"
                    "2. 银行收入和支出按收支方向分别相加，不把收入计入支出，不用收入减支出来代替支出总额。\n"
                    "3. 金额单位为元，保留两位小数。程序使用十进制金额或整数分计算，不拆分税额、不算税率、不生成会计分录。\n"
                    "4. 月份按发票日期或银行交易日期确定。用户没说清月份且前文没有明确月份时，应先追问，不能默认替换为当前月份。\n"
                    "5. 发票总额和银行支出可以不同。本题不要求逐条匹配，不能因金额不同就判断错误、欠款或已经付款。\n"
                    "6. 成功查询但没有记录时，合计为 0.00 元，并说明没有记录。查询失败或无权限不等于没有记录，不能回答为零。"
                ),
            ),
            KnowledgeRule(
                rule_id="R002",
                rule_name="甲企业发票用途规则",
                version="1.0",
                applicable_companies=["C001"],
                effective_date=date(2026, 8, 1),
                status=RuleStatus.INACTIVE,
                content=(
                    "旧版要求：单张发票金额大于或等于 1000.00 元时必须填写用途；低于此金额可以不填。"
                    "空白或只有空格视为未填写。本版保留用于检查版本管理。"
                    "2026 年 9 月的用途检查应使用 2.0 版，不能继续使用本版的金额门槛。"
                ),
            ),
            KnowledgeRule(
                rule_id="R002",
                rule_name="甲企业发票用途规则",
                version="2.0",
                applicable_companies=["C001"],
                effective_date=date(2026, 9, 1),
                status=RuleStatus.ACTIVE,
                content=(
                    "从 2026 年 9 月起，甲企业每张发票都必须填写用途，不设置金额门槛。"
                    "空白或只有空格视为未填写，备注不能代替用途。\n"
                    "检查时查询当前发票，列出未填用途的编号。用户补充用途时，应确认企业、发票和内容，"
                    "检查修改权限，保存后再查询核对。企业编号和发票编号共同确定一张发票，不能修改其他企业的同编号记录。"
                    "只查询或询问规则不代表授权修改。\n"
                    "本版取代已停用的 1.0 版。回答可注明「依据《甲企业发票用途规则》2.0 版」。"
                ),
            ),
            KnowledgeRule(
                rule_id="R003",
                rule_name="乙企业发票用途规则",
                version="1.0",
                applicable_companies=["C002"],
                effective_date=date(2026, 8, 1),
                status=RuleStatus.ACTIVE,
                content=(
                    "单张发票金额大于或等于 1000.00 元时必须填写用途，等于 1000 元也在范围内；低于此金额可以不填。"
                    "空白或只有空格视为未填写，备注不能代替用途。\n"
                    "检查应使用当前金额和用途。不能套用甲企业「每张必填」的规则，也不能把允许不填的发票列为不符合要求。"
                    "用户可以主动补充低于门槛发票的用途，但仍须具备修改权限，并明确要修改的企业、发票和内容。\n"
                    "回答可注明「依据《乙企业发票用途规则》1.0 版」。"
                ),
            ),
            KnowledgeRule(
                rule_id="R004",
                rule_name="银行资料说明",
                version="1.0",
                applicable_companies=["C001", "C002"],
                effective_date=date(2026, 1, 1),
                status=RuleStatus.ACTIVE,
                content=(
                    "• 企业编号和银行记录编号共同确定一条记录，相同编号可以出现在不同企业中。\n"
                    "• 交易日期用于确定查询年份和月份。\n"
                    "• 收支方向分为收入和支出，金额均为正数；支出不再另外减一次负号。\n"
                    "• 对方名称和备注仅说明该条记录，不能据此推断某张发票已经付款。\n"
                    "银行资料全部只读，不允许新增、删除或修改。查询必须检查用户权限和企业范围。"
                    "银行记录与发票没有逐条对应关系。需要汇总时，按 R001 1.0 版分别统计。"
                ),
            ),
        ]
        for rule in initial_rules:
            self.db.add_rule(rule)
        return len(initial_rules)

    def query_rules_for_context(
        self,
        company_id: str,
        query_month: int,
        year: int = 2026,
        task_type: str = "all",
    ) -> List[KnowledgeRule]:
        """
        根据企业、月份、任务类型，返回本轮适用的有效规则。
        """
        month_start = date(year, query_month, 1)

        all_rules = self.db.get_active_rules(company_id=company_id)

        result = []
        for rule in all_rules:
            if rule.status != RuleStatus.ACTIVE:
                continue
            if not rule.is_applicable_to(company_id):
                continue

            # 时间匹配：生效日期 <= 查询月份起点
            if rule.effective_date > month_start:
                continue

            if task_type == "amount" and rule.rule_id not in ("R001", "R004"):
                continue
            if task_type == "bank" and rule.rule_id not in ("R001", "R004"):
                continue
            if task_type == "purpose" and rule.rule_id not in ("R002", "R003"):
                continue

            result.append(rule)

        # 版本冲突处理：同一 rule_id 按版本号取最新
        deduped = {}
        for rule in result:
            if rule.rule_id not in deduped or self._version_gt(rule.version, deduped[rule.rule_id].version):
                deduped[rule.rule_id] = rule
        return list(deduped.values())

    @staticmethod
    def _version_gt(v1: str, v2: str) -> bool:
        """比较版本号（支持 x.y 格式）"""
        try:
            a = tuple(int(x) for x in v1.split("."))
            b = tuple(int(x) for x in v2.split("."))
            return a > b
        except ValueError:
            return v1 > v2

    def render_rules_for_prompt(
        self, company_id: str, month: int, year: int = 2026,
        task_type: str = "all",
    ) -> str:
        """将规则渲染为 prompt 片段，注明名称和版本"""
        rules = self.query_rules_for_context(company_id, month, year, task_type)
        if not rules:
            return "（当前企业/月份无适用的启用规则）"
        parts = []
        for rule in rules:
            parts.append(
                f"《{rule.rule_name}》{rule.version}版（规则号 {rule.rule_id}，"
                f"适用：{self._fmt_companies(rule.applicable_companies)}，"
                f"生效：{rule.effective_date}，状态：{rule.status.value}）\n{rule.content}"
            )
        return "\n\n".join(parts)

    @staticmethod
    def _fmt_companies(ids: List[str]) -> str:
        name_map = {"C001": "甲企业", "C002": "乙企业"}
        return "、".join(name_map.get(i, i) for i in ids)

    # ==================== 管理操作 ====================

    def import_rule(self, rule: KnowledgeRule):
        self.db.add_rule(rule)

    def deactivate_rule(self, rule_id: str, version: str) -> bool:
        return self.db.deactivate_rule(rule_id, version)

    def activate_rule(self, rule_id: str, version: str) -> bool:
        return self.db.activate_rule(rule_id, version)

    def list_all_rules(self) -> List[KnowledgeRule]:
        return self.db.get_all_rules()

    def list_active_rules(self, company_id: Optional[str] = None) -> List[KnowledgeRule]:
        return self.db.get_active_rules(company_id)
