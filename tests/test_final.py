# -*- coding: utf-8 -*-
"""最终验收测试：覆盖三个场景，输出简洁结果"""
import json
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0, str(Path(__file__).parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
from src.config.settings import Config
from src.data.database import Database
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.tools.finance_tools import FinanceTools
from src.data.models import User, UserPermission


def run_scenarios(cfg, db):
    print("=" * 70)
    print("账脉 LedgerFlow 最终验收测试")
    print("=" * 70)

    # 初始化
    kb = KnowledgeBase(db)
    count = kb.bootstrap()
    DataImporter(db).import_from_excel(cfg.assets_dir / "02_示例数据.xlsx")
    u1 = User(user_id="U001", name="测试用户一", permissions={
        "C001": UserPermission.READ_WRITE,
        "C002": UserPermission.READ_WRITE,
    })
    u2 = User(user_id="U002", name="测试用户二", permissions={
        "C001": UserPermission.READ_ONLY,
        "C002": UserPermission.NO_ACCESS,
    })
    tools = FinanceTools(db, kb)
    print(f"\n✅ 初始化：导入{count}条规则")

    # ========== 场景 1: 查询金额 ==========
    print("\n【场景 1】金额查询")
    r1 = tools.query_all_amounts(u1, "C001", 9, 2026)
    inv = r1.data["发票"]
    bank = r1.data["银行流水"]
    print(f"  C001 9 月发票总额：{inv['价税合计总额']:.2f}元（{inv['发票张数']}张）")
    print(f"  C001 9 月银行收入：{bank['银行收入总额']:.2f}元，支出：{bank['银行支出总额']:.2f}元（{bank['流水条数']}笔）")
    assert abs(inv['价税合计总额'] - 9622.06) < 0.01
    assert inv['发票张数'] == 10
    assert abs(bank['银行支出总额'] - 7180.74) < 0.01
    print("  ✅ 数据核对正确")

    r1_empty = tools.query_all_amounts(u1, "C001", 7, 2026)
    print(f"  空值测试：{r1_empty.data['发票']['message']}")
    assert '没有发票记录' in r1_empty.data['发票']['message']
    print("  ✅ 空值处理正确")

    # ========== 场景 2: 检查用途完整性 ==========
    print("\n【场景 2】检查发票用途完整性")
    r2 = tools.check_purpose_compliance(u1, "C001", 9, 2026)
    print(f"  C001 9 月：总{r2.data['总发票数']}张，已填{r2.data['已填写用途']}张，未填{r2.data['未填写用途']}张")
    print(f"  不合规发票：{sorted(r2.data['不合规发票编号'])}")
    print(f"  依据规则：{r2.data['适用规则']}")
    assert sorted(r2.data['不合规发票编号']) == ['F002', 'F003', 'F004', 'F006', 'F009']
    print("  ✅ 规则应用正确")

    # ========== 场景 3: 补充发票用途 ==========
    print("\n【场景 3】补充发票用途并保存")
    r3a = tools.supplement_invoice_purpose(u1, "C001", "F002", "购买打印纸和墨盒")
    print(f"  F002: {r3a.data['新用途']}")
    assert r3a.success and r3a.data['新用途'] == "购买打印纸和墨盒"
    print("  ✅ 修改成功")

    r3b = tools.supplement_invoice_purpose(u1, "C001", "F003", "员工培训资料")
    print(f"  F003: {r3b.data['新用途']}")
    assert r3b.success
    print("  ✅ 批量修改正确")

    # 验证保存后重新查询确认
    r3c = tools.query_invoice_amounts(u1, "C001", 9, 2026)
    f002 = next(i for i in r3c.data['发票列表'] if i['发票编号'] == 'F002')
    assert f002['用途'] == "购买打印纸和墨盒"
    print("  ✅ 保存后重新查询确认正确")

    # ========== 场景 4: 权限控制 ==========
    print("\n【场景 4】权限控制")
    r4a = tools.check_purpose_compliance(u2, "C002", 9, 2026)
    print(f"  U002 查 C002: {r4a.success} (预期失败)")
    assert not r4a.success and ("无权限" in r4a.error or "权限" in r4a.error)

    r4b = tools.query_invoice_amounts(u2, "C001", 9, 2026)
    print(f"  U002 只读 C001: {r4b.success} (预期成功)")
    assert r4b.success

    r4c = tools.supplement_invoice_purpose(u2, "C001", "F001", "测试")
    print(f"  U002 修改 C001: {r4c.success} (预期失败)")
    assert not r4c.success and ("无权限" in r4c.error or "权限" in r4c.error)
    print("  ✅ 权限检查正确")

    print("\n" + "=" * 70)
    print("金额、规则、补录回读与权限四个场景全部通过。")
    print("流式对话和执行轨迹由 test_analytics_stream.py 与 semifinal_browser_smoke.py 验证。")
    print("=" * 70)


def main():
    # Import is intentionally idempotent and preserves edits. Each acceptance
    # run needs a fresh database so previous write checks cannot change fixtures.
    with TemporaryDirectory(prefix='ledgerflow-final-') as directory:
        cfg = Config()
        cfg.database.path = str(Path(directory) / 'final_test.db')
        with closing(Database(cfg)) as db:
            run_scenarios(cfg, db)


if __name__ == "__main__":
    main()
