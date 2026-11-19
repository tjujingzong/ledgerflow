"""
数据模型定义：发票、银行流水、企业、用户、规则、记忆等
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Optional, List, Any


class UserPermission(Enum):
    """用户权限枚举"""
    READ_WRITE = "可查看并修改"
    READ_ONLY = "仅查看"
    NO_ACCESS = "无权访问"


class RuleStatus(Enum):
    """规则状态枚举"""
    ACTIVE = "启用"
    INACTIVE = "已停用"


class TransactionDirection(Enum):
    """银行交易方向枚举"""
    INCOME = "收入"
    EXPENSE = "支出"


class ConversationRole(Enum):
    """对话角色"""
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL_RESULT = "tool_result"


# ==================== 实体数据类 ====================

@dataclass
class Company:
    """企业信息"""
    company_id: str          # C001, C002
    name: str                # 甲企业（比赛模拟）
    short_name: str          # 甲企业

    @property
    def display_name(self) -> str:
        return self.short_name


@dataclass
class User:
    """用户信息"""
    user_id: str             # U001, U002
    name: str                # 测试用户一
    permissions: dict = field(default_factory=dict)  # {company_id: UserPermission}

    def get_permission(self, company_id: str) -> UserPermission:
        """获取指定企业的权限"""
        return self.permissions.get(company_id, UserPermission.NO_ACCESS)

    def can_read(self, company_id: str) -> bool:
        return self.get_permission(company_id) in (UserPermission.READ_WRITE, UserPermission.READ_ONLY)

    def can_write(self, company_id: str) -> bool:
        return self.get_permission(company_id) == UserPermission.READ_WRITE


@dataclass
class Invoice:
    """发票信息"""
    company_id: str          # C001
    invoice_id: str          # F011
    invoice_date: date
    seller_name: str         # 销售方名称
    project_name: str        # 项目名称（票面）
    amount: Decimal          # 价税合计
    purpose: Optional[str] = None    # 用途（可修改）
    remark: Optional[str] = None     # 备注（可修改）

    def is_purpose_empty(self) -> bool:
        """判断用途是否为空"""
        return self.purpose is None or self.purpose.strip() == ""

    def is_remark_empty(self) -> bool:
        """判断备注是否为空"""
        return self.remark is None or self.remark.strip() == ""

    def to_dict(self) -> dict:
        return {
            "企业编号": self.company_id,
            "发票编号": self.invoice_id,
            "开票日期": self.invoice_date.isoformat(),
            "销售方名称": self.seller_name,
            "项目名称": self.project_name,
            "价税合计": float(self.amount),
            "用途": self.purpose if self.purpose else "",
            "备注": self.remark if self.remark else "",
        }


@dataclass
class BankTransaction:
    """银行流水信息"""
    company_id: str
    transaction_id: str      # T013
    transaction_date: date
    direction: TransactionDirection
    amount: Decimal          # 正数金额
    counterparty: str        # 对方名称
    remark: Optional[str] = None  # 流水备注

    def to_dict(self) -> dict:
        return {
            "企业编号": self.company_id,
            "流水编号": self.transaction_id,
            "交易日期": self.transaction_date.isoformat(),
            "收支方向": self.direction.value,
            "金额": float(self.amount),
            "对方名称": self.counterparty,
            "备注": self.remark if self.remark else "",
        }


@dataclass
class KnowledgeRule:
    """知识库规则"""
    rule_id: str             # R001
    rule_name: str           # 金额统计说明
    version: str             # 1.0
    applicable_companies: List[str]  # ["C001", "C002"]
    effective_date: date
    status: RuleStatus
    content: str             # 规则正文

    @property
    def display_version(self) -> str:
        return f"{self.rule_name} {self.version}版"

    def is_applicable_to(self, company_id: str) -> bool:
        return company_id in self.applicable_companies

    def to_dict(self) -> dict:
        return {
            "规则编号": self.rule_id,
            "规则名称": self.rule_name,
            "版本": self.version,
            "适用企业": ", ".join(self.applicable_companies),
            "生效日期": self.effective_date.isoformat(),
            "状态": self.status.value,
            "内容": self.content,
        }


@dataclass
class Memory:
    """记忆条目"""
    memory_id: str
    user_id: str
    company_id: Optional[str]
    memory_type: str         # task_state / preference / context
    content: str
    importance: float        # 0.0 - 1.0
    created_at: datetime
    expires_at: Optional[datetime]
    tags: List[str] = field(default_factory=list)
    is_deleted: bool = False

    def to_dict(self) -> dict:
        return {
            "记忆ID": self.memory_id,
            "用户": self.user_id,
            "企业": self.company_id or "全部",
            "类型": self.memory_type,
            "内容": self.content,
            "重要性": self.importance,
            "创建时间": self.created_at.isoformat(),
            "过期时间": self.expires_at.isoformat() if self.expires_at else "永久",
            "标签": ", ".join(self.tags),
            "状态": "已删除" if self.is_deleted else "有效",
        }


# ==================== 工具调用记录 ====================

@dataclass
class ToolCall:
    """工具调用记录"""
    call_id: str
    tool_name: str
    parameters: dict
    result: Optional[Any] = None
    error: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "调用ID": self.call_id,
            "工具": self.tool_name,
            "参数": self.parameters,
            "结果": self.result,
            "错误": self.error,
            "时间": self.timestamp.isoformat(),
        }


@dataclass
class RunRecord:
    """运行记录"""
    record_id: str
    session_id: str
    user_id: str
    company_id: Optional[str]
    messages: List[dict] = field(default_factory=list)  # 完整对话历史
    tool_calls: List[ToolCall] = field(default_factory=list)
    memories_used: List[str] = field(default_factory=list)  # 使用的记忆ID
    rules_applied: List[str] = field(default_factory=list)  # 应用的规则ID
    created_at: datetime = field(default_factory=datetime.now)
    events: List[dict] = field(default_factory=list)
    model_inputs: List[dict] = field(default_factory=list)
    # Persisted operational evidence: phase timings, provider usage/retries and
    # tool execution durations.  It is deliberately a JSON-shaped dict so the
    # local SQLite store can evolve without losing older run records.
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "记录ID": self.record_id,
            "会话ID": self.session_id,
            "用户": self.user_id,
            "企业": self.company_id or "全部",
            "消息数": len(self.messages),
            "工具调用数": len(self.tool_calls),
            "使用记忆数": len(self.memories_used),
            "应用规则数": len(self.rules_applied),
            "创建时间": self.created_at.isoformat(),
            "消息详情": self.messages,
            "工具调用详情": [tc.to_dict() for tc in self.tool_calls],
            "运行指标": self.metrics,
        }
