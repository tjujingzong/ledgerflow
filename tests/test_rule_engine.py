# -*- coding: utf-8 -*-
"""
规则引擎专项测试：验证「规则解析 → 策略执行」的正确性

重点测试：
1. R002 v2.0 (C001 9 月：每张必填)
2. R003 v1.0 (C002：≥1000 必填)
3. 否定语境不触发（如「不能套用…」）
4. 无规则时返回 None，不猜测
"""
import pytest
from decimal import Decimal
from pathlib import Path
from src.config.settings import Config
from src.data.database import Database, reset_db
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.knowledge.rule_engine import RuleEngine, PurposePolicy


@pytest.fixture
def env():
    cfg = Config()
    cfg.ensure_directories()
    cfg.database.path = cfg.test_db_path("test_rule_engine.db")
    reset_db()
    db = Database(cfg)
    kb = KnowledgeBase(db)
    kb.bootstrap()
    DataImporter(db).import_from_excel(cfg.assets_dir / "02_示例数据.xlsx")
    engine = RuleEngine(kb)
    return {"db": db, "kb": kb, "engine": engine}


class TestRuleParsing:
    """规则解析测试"""

    def test_c001_sep_every_invoice_required(self, env):
        """C001 9 月：每张必填（R002 v2.0）"""
        policy = env["engine"].build_purpose_policy("C001", 9, 2026)
        assert policy is not None
        assert policy.rule_id == "R002"
        assert policy.version == "2.0"
        assert policy.require_all is True
        assert policy.threshold is None

    def test_c002_amount_threshold_1000(self, env):
        """C002：金额≥1000 才必填（R003 v1.0）"""
        policy = env["engine"].build_purpose_policy("C002", 8, 2026)
        assert policy is not None
        assert policy.rule_id == "R003"
        assert policy.version == "1.0"
        assert policy.require_all is False, "不应是每张必填"
        assert policy.threshold == Decimal("1000.00")
        assert policy.inclusive is True

    def test_no_rule_returns_none(self, env):
        """无适用规则时返回 None，不猜测"""
        policy = env["engine"].build_purpose_policy("C001", 1, 2025)
        assert policy is None


class TestComplianceEvaluation:
    """合规判定测试"""

    def test_c001_violates_when_empty_any_amount(self, env):
        """C001 任意金额空白均违规"""
        from src.data.models import Invoice, User, UserPermission
        from datetime import date

        policy = env["engine"].build_purpose_policy("C001", 9, 2026)
        inv_low = Invoice(
            company_id="C001",
            invoice_id="F100",
            invoice_date=date(2026, 9, 1),
            seller_name="测试供应商",
            project_name="测试项目",
            amount=Decimal("100.00"),  # 低金额
            purpose="",  # 空白
        )
        inv_high = Invoice(
            company_id="C001",
            invoice_id="F101",
            invoice_date=date(2026, 9, 1),
            seller_name="测试供应商",
            project_name="测试项目",
            amount=Decimal("5000.00"),
            purpose="办公用品",  # 已填
        )
        result = env["engine"].evaluate_invoices([inv_low, inv_high], policy)
        assert len(result["violations"]) == 1
        assert result["violation_ids"][0] == "F100"

    def test_c002_below_threshold_not_violated(self, env):
        """C002 低于门槛且不填不违规"""
        from src.data.models import Invoice, User, UserPermission
        from datetime import date

        policy = env["engine"].build_purpose_policy("C002", 8, 2026)
        inv_below = Invoice(
            company_id="C002",
            invoice_id="F200",
            invoice_date=date(2026, 8, 1),
            seller_name="测试",
            project_name="测试",
            amount=Decimal("500.00"),  # <1000
            purpose="",  # 空白但不违规
        )
        inv_above = Invoice(
            company_id="C002",
            invoice_id="F201",
            invoice_date=date(2026, 8, 1),
            seller_name="测试",
            project_name="测试",
            amount=Decimal("1500.00"),  # ≥1000
            purpose="",  # 空白则违规
        )
        result = env["engine"].evaluate_invoices([inv_below, inv_above], policy)
        assert len(result["violations"]) == 1
        assert result["violation_ids"][0] == "F201"

    def test_threshold_inclusive_equals_1000(self, env):
        """门槛包含等号：等于 1000 也必须填"""
        policy = env["engine"].build_purpose_policy("C002", 8, 2026)
        assert policy.inclusive is True

        from src.data.models import Invoice
        from datetime import date

        inv_exactly_1000 = Invoice(
            company_id="C002",
            invoice_id="F202",
            invoice_date=date(2026, 8, 1),
            seller_name="测试",
            project_name="测试",
            amount=Decimal("1000.00"),  # 刚好等于门槛
            purpose="",
        )
        result = env["engine"].evaluate_invoices([inv_exactly_1000], policy)
        assert len(result["violations"]) == 1
