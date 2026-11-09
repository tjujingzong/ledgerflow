# -*- coding: utf-8 -*-
"""端到端测试：覆盖三个场景"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from src.config.settings import Config
from src.data.database import Database, reset_db
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.tools.finance_tools import FinanceTools
from src.data.models import User, UserPermission


def main():
    # 初始化
    cfg = Config()
    cfg.ensure_directories()
    cfg.database.path = cfg.test_db_path("test_e2e.db")
    reset_db()
    db = Database(cfg)
    kb = KnowledgeBase(db)
    kb.bootstrap()
    importer = DataImporter(db)
    stats = importer.import_from_excel(cfg.assets_dir / "02_示例数据.xlsx")
    print(f"✅ 数据导入: {stats}")

    u1 = User(user_id="U001", name="测试用户一", permissions={
        "C001": UserPermission.READ_WRITE,
        "C002": UserPermission.READ_WRITE,
    })
    u2 = User(user_id="U002", name="测试用户二", permissions={
        "C001": UserPermission.READ_ONLY,
        "C002": UserPermission.NO_ACCESS,
    })

    tools = FinanceTools(db, kb)

    # ========== 场景 1: 查询 ==========
    print("\n=== 场景 1: 金额查询 ===")
    r1 = tools.query_all_amounts(u1, "C001", 9, 2026)
    d = r1.data
    print(f"  C001 9月发票: {d['发票']['价税合计总额']:.2f}元 ({d['发票']['发票张数']}张)")
    print(f"  C001 9月银行: 收入 {d['银行流水']['银行收入总额']:.2f}, 支出 {d['银行流水']['银行支出总额']:.2f}")
    assert abs(d['发票']['价税合计总额'] - 9622.06) < 0.01
    assert d['发票']['发票张数'] == 10
    assert abs(d['银行流水']['银行支出总额'] - 7180.74) < 0.01

    # 7月无记录
    r1b = tools.query_all_amounts(u1, "C001", 7, 2026)
    print(f"  C001 7月: {r1b.data['message']}")
    assert '没有发票记录' in r1b.data['message']

    # ========== 场景 2: 权限控制 ==========
    print("\n=== 场景 2: 权限控制 ===")
    r2a = tools.check_purpose_compliance(u2, "C002", 9, 2026)
    print(f"  U002 查 C002: success={r2a.success}, error={r2a.error}")
    assert not r2a.success and "无权限" in r2a.error

    r2b = tools.query_invoice_amounts(u2, "C001", 9, 2026)
    print(f"  U002 查 C001(只读): success={r2b.success}")
    assert r2b.success

    r2c = tools.supplement_invoice_purpose(u2, "C001", "F001", "测试")
    print(f"  U002 改 C001: success={r2c.success}, error={r2c.error}")
    assert not r2c.success and "无权限" in r2c.error

    # ========== 场景 3: 检查用途完整性 ==========
    print("\n=== 场景 3: 用途检查 ===")
    r3 = tools.check_purpose_compliance(u1, "C001", 9, 2026)
    print(f"  C001 不合规: {r3.data['不合规发票编号']} (共{r3.data['真正不合规']}张)")
    print(f"  依据: {r3.data['适用规则']}")
    assert sorted(r3.data['不合规发票编号']) == ['F002', 'F003', 'F004', 'F006', 'F009']

    r3b = tools.check_purpose_compliance(u1, "C002", 9, 2026)
    print(f"  C002 不合规: {r3b.data['不合规发票编号']} (共{r3b.data['真正不合规']}张)")
    # C002 R003: 只有>=1000且未填才不合规
    c002_missing = [inv for inv in db.get_invoices("C002", 9, 2026) if inv.is_purpose_empty()]
    c002_noncompliant = [inv for inv in c002_missing if inv.amount >= 1000]
    print(f"  未填: {[i.invoice_id for i in c002_missing]}, >=1000: {[i.invoice_id for i in c002_noncompliant]}")
    assert r3b.data['真正不合规'] == len(c002_noncompliant)

    # ========== 场景 4: 补充用途 ==========
    print("\n=== 场景 4: 补充用途 ===")
    r4 = tools.supplement_invoice_purpose(u1, "C001", "F002", "购买打印纸")
    print(f"  补充 F002: success={r4.success}, 新值={r4.data['新用途']}")
    assert r4.success

    # 验证保存后重新查询
    r4b = tools.query_invoice_amounts(u1, "C001", 9, 2026)
    f002 = next(i for i in r4b.data['发票列表'] if i['发票编号'] == 'F002')
    print(f"  确认保存: F002 用途={f002['用途']}")
    assert f002['用途'] == "购买打印纸"

    # 重复修改不应导致重复
    r4c = tools.supplement_invoice_purpose(u1, "C001", "F003", "打印宣传册")
    assert r4c.success

    # ========== 场景 5: 再次检查 ==========
    print("\n=== 场景 5: 再次检查 ===")
    r5 = tools.check_purpose_compliance(u1, "C001", 9, 2026)
    print(f"  C001 剩余不合规: {r5.data['不合规发票编号']} (共{r5.data['真正不合规']}张)")
    assert len(r5.data['不合规发票编号']) == 3  # 从5降到3

    print("\n🎉 全部测试通过！")


if __name__ == "__main__":
    main()
