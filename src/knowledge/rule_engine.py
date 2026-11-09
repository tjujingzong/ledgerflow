# -*- coding: utf-8 -*-
"""
规则引擎：把「规则正文」解析为「可执行判定策略」

设计动机（这是本作品的核心创新点）：
赛题明确禁止「固定场景分支」。如果合规判定写成
    if company_id == "C001": 每张必填
    elif company_id == "C002": 金额>=1000 必填
那么复赛一旦更换企业编号、调整门槛或新增版本，代码即失效。

本引擎的做法：
1. 从知识库取回当前生效的规则对象（已按企业/时间/状态筛选）
2. 解析规则正文中的「判定要素」：是否设置金额门槛、门槛值、比较符
3. 产出 Policy 对象，供工具层执行
4. 企业编号只用于匹配规则适用范围，不参与任何业务判断

这样换规则只需改知识库，代码零改动 —— 正是 Harness 应有的样子。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import List, Optional

from src.data.models import Invoice, KnowledgeRule


@dataclass
class PurposePolicy:
    """发票用途合规判定策略（由规则解析而来）"""
    rule_id: str
    rule_name: str
    version: str
    require_all: bool                  # True=每张必填；False=仅超门槛必填
    threshold: Optional[Decimal]       # 金额门槛（None 表示无门槛）
    inclusive: bool = True             # 门槛是否含等号（>= 还是 >）
    remark_can_substitute: bool = False  # 备注能否代替用途
    raw_rule: Optional[KnowledgeRule] = None

    @property
    def display(self) -> str:
        return f"《{self.rule_name}》{self.version}版"

    def is_violation(self, inv: Invoice) -> bool:
        """判断单张发票是否违反本策略"""
        if not inv.is_purpose_empty():
            return False  # 已填用途，必然合规
        if self.require_all:
            return True
        if self.threshold is None:
            return True
        if self.inclusive:
            return inv.amount >= self.threshold
        return inv.amount > self.threshold

    def explain(self) -> str:
        """人类可读的策略说明（用于回答中注明依据）"""
        if self.require_all:
            return f"{self.display}：每张发票都必须填写用途，不设金额门槛。"
        op = "大于或等于" if self.inclusive else "大于"
        return (f"{self.display}：单张发票金额{op} {self.threshold} 元时必须填写用途，"
                f"低于此金额可以不填。")


class RuleEngine:
    """规则解析引擎：规则正文 -> 可执行策略"""

    # 金额门槛模式：匹配「大于或等于 1000.00 元」「不低于 1000 元」「超过 500 元」等
    THRESHOLD_PATTERNS = [
        (re.compile(r"(?:大于或等于|不低于|不少于|至少)\s*([\d,]+(?:\.\d+)?)\s*元"), True),
        (re.compile(r"(?:大于|超过|高于|多于)\s*([\d,]+(?:\.\d+)?)\s*元"), False),
    ]
    # 「每张必填」正向表述（注意：必须排除否定语境，如「不能套用…每张必填」）
    REQUIRE_ALL_PATTERNS = [
        re.compile(r"每张发票都必须填写用途"),
        re.compile(r"不设置金额门槛"),
    ]
    # 否定前缀：出现在「每张必填」之前若干字内，则视为否定语境
    NEGATION_CUES = ("不能", "不得", "禁止", "不应", "不要", "而非", "并非", "不是")

    def __init__(self, knowledge_base):
        self.kb = knowledge_base

    # ---------- 对外主入口 ----------

    def build_purpose_policy(
        self, company_id: str, month: int, year: int = 2026
    ) -> Optional[PurposePolicy]:
        """
        为指定企业/月份构建用途合规策略。
        取不到适用规则时返回 None（上层应回答「资料不足」而非猜测）。
        """
        rules = self.kb.query_rules_for_context(
            company_id, month, year, task_type="purpose"
        )
        if not rules:
            return None
        # 取版本最高的一条（知识库已按版本去重，这里再保序取首个）
        rule = rules[0]
        return self.parse_rule(rule)

    def parse_rule(self, rule: KnowledgeRule) -> PurposePolicy:
        """把一条规则正文解析成策略对象"""
        text = rule.content.replace("\n", "")

        # 1. 判断是否「每张必填」（需排除否定语境）
        require_all = False
        for pattern in self.REQUIRE_ALL_PATTERNS:
            m = pattern.search(text)
            if not m:
                continue
            # 检查匹配点前 12 字内是否有否定词
            start = max(0, m.start() - 12)
            prefix = text[start:m.start()]
            if any(cue in prefix for cue in self.NEGATION_CUES):
                continue  # 否定语境，跳过
            require_all = True
            break

        # 2. 解析金额门槛（同样排除否定语境）
        threshold: Optional[Decimal] = None
        inclusive = True
        if not require_all:
            for pattern, inc in self.THRESHOLD_PATTERNS:
                m = pattern.search(text)
                if not m:
                    continue
                start = max(0, m.start() - 12)
                prefix = text[start:m.start()]
                if any(cue in prefix for cue in self.NEGATION_CUES):
                    continue
                threshold = Decimal(m.group(1).replace(",", ""))
                inclusive = inc
                break
            # Unknown prose is insufficient evidence for a mandatory condition.
            if threshold is None:
                raise ValueError('规则正文未明确用途必填范围或可识别的金额门槛，无法判定；请完善规则后重新核验。')

        # 3. 备注能否代替用途
        remark_sub = "备注不能代替用途" not in text

        return PurposePolicy(
            rule_id=rule.rule_id,
            rule_name=rule.rule_name,
            version=rule.version,
            require_all=require_all,
            threshold=threshold,
            inclusive=inclusive,
            remark_can_substitute=remark_sub,
            raw_rule=rule,
        )

    # ---------- 批量判定 ----------

    def evaluate_invoices(
        self, invoices: List[Invoice], policy: PurposePolicy
    ) -> dict:
        """按策略批量判定，返回违规清单与统计"""
        violations = [inv for inv in invoices if policy.is_violation(inv)]
        filled = [inv for inv in invoices if not inv.is_purpose_empty()]
        return {
            "policy": policy,
            "violations": violations,
            "violation_ids": [inv.invoice_id for inv in violations],
            "filled_count": len(filled),
            "empty_count": len(invoices) - len(filled),
            "total": len(invoices),
        }
