"""
数据导入器：从 Excel 读取示例数据并导入数据库
支持幂等导入（重复导入不会产生重复数据）
"""
import sys
from datetime import datetime, date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import openpyxl

from src.data.database import Database
from src.data.models import (
    Company, User, UserPermission, Invoice, BankTransaction,
    KnowledgeRule, RuleStatus,
)


class DataImporter:
    """示例数据导入器"""

    def __init__(self, db: Database):
        self.db = db

    def import_from_excel(self, xlsx_path: Path) -> dict:
        """从 Excel 导入全部数据"""
        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        stats = {}

        stats["companies_users"] = self._import_companies_users(wb)
        stats["invoices"] = self._import_invoices(wb)
        stats["bank"] = self._import_bank(wb)
        return stats

    def _import_companies_users(self, wb) -> dict:
        ws = wb["企业与用户"]
        rows = list(ws.iter_rows(values_only=True))

        companies = []
        users = []
        permissions = []

        # 解析企业（第 5-6 行）
        for row in rows:
            if row[0] == "C001" or row[0] == "C002":
                if row[1] and "企业" in str(row[1]):
                    companies.append((row[0], row[1], row[2]))

        # 解析用户权限（第 11-12 行）
        for row in rows:
            if row[0] in ("U001", "U002"):
                uid, uname = row[0], row[1]
                users.append((uid, uname))
                if row[2]:
                    permissions.append((uid, "C001", row[2]))
                if row[3]:
                    permissions.append((uid, "C002", row[3]))

        with self.db._transaction() as conn:
            cur = conn.cursor()
            for cid, name, short in companies:
                cur.execute(
                    "INSERT OR REPLACE INTO companies (company_id, name, short_name) VALUES (?,?,?)",
                    (cid, name, short)
                )
            for uid, uname in users:
                cur.execute(
                    "INSERT OR REPLACE INTO users (user_id, name) VALUES (?,?)",
                    (uid, uname)
                )
            for uid, cid, perm in permissions:
                cur.execute(
                    """INSERT OR REPLACE INTO user_permissions (user_id, company_id, permission)
                       VALUES (?,?,?)""",
                    (uid, cid, perm)
                )

        return {"companies": len(companies), "users": len(users), "permissions": len(permissions)}

    def _import_invoices(self, wb) -> dict:
        ws = wb["发票"]
        count = 0
        with self.db._transaction() as conn:
            cur = conn.cursor()
            for row in ws.iter_rows(values_only=True):
                if not row or row[0] not in ("C001", "C002"):
                    continue
                company_id = row[0]
                invoice_id = row[1]
                inv_date = row[2]
                seller = row[3]
                project = row[4]
                amount = row[5]
                purpose = row[6]
                remark = row[7]

                if isinstance(inv_date, datetime):
                    inv_date = inv_date.date()
                elif isinstance(inv_date, str):
                    inv_date = datetime.fromisoformat(inv_date).date()

                # 规范化空值：None 或纯空白都存为 NULL
                purpose = self._normalize_text(purpose)
                remark = self._normalize_text(remark)

                cur.execute(
                    """INSERT INTO invoices
                       (company_id, invoice_id, invoice_date, seller_name, project_name,
                        amount, purpose, remark)
                       VALUES (?,?,?,?,?,?,?,?)
                       ON CONFLICT(company_id, invoice_id) DO UPDATE SET
                         invoice_date=excluded.invoice_date,
                         seller_name=excluded.seller_name,
                         project_name=excluded.project_name,
                         amount=excluded.amount""",
                    (company_id, invoice_id, inv_date.isoformat(), seller, project,
                     float(amount), purpose, remark)
                )
                count += 1
        return {"invoices": count}

    def _import_bank(self, wb) -> dict:
        ws = wb["银行流水"]
        count = 0
        with self.db._transaction() as conn:
            cur = conn.cursor()
            for row in ws.iter_rows(values_only=True):
                if not row or row[0] not in ("C001", "C002"):
                    continue
                company_id = row[0]
                tid = row[1]
                tdate = row[2]
                direction = row[3]
                amount = row[4]
                counterparty = row[5]
                remark = row[6]

                if isinstance(tdate, datetime):
                    tdate = tdate.date()
                elif isinstance(tdate, str):
                    tdate = datetime.fromisoformat(tdate).date()

                cur.execute(
                    """INSERT INTO bank_transactions
                       (company_id, transaction_id, transaction_date, direction, amount,
                        counterparty, remark)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(company_id, transaction_id) DO UPDATE SET
                         transaction_date=excluded.transaction_date,
                         direction=excluded.direction,
                         amount=excluded.amount,
                         counterparty=excluded.counterparty,
                         remark=excluded.remark""",
                    (company_id, tid, tdate.isoformat(), direction, float(amount),
                     counterparty, self._normalize_text(remark))
                )
                count += 1
        return {"bank": count}

    @staticmethod
    def _normalize_text(value) -> Optional[str]:
        """规范化文本：None 或纯空白返回 None"""
        if value is None:
            return None
        s = str(value).strip()
        return s if s else None


def main():
    """命令行入口：导入示例数据"""
    import argparse
    from src.config.settings import Config

    parser = argparse.ArgumentParser(description="导入示例数据")
    parser.add_argument("--excel", default=None, help="Excel 文件路径")
    parser.add_argument("--db", default=None, help="数据库文件路径")
    args = parser.parse_args()

    cfg = Config()
    cfg.ensure_directories()
    excel_path = Path(args.excel) if args.excel else cfg.assets_dir / "02_示例数据.xlsx"
    db_path = Path(args.db) if args.db else cfg.runtime_db_path("finance_harness.db")
    cfg.database.path = db_path
    db = Database(cfg)

    importer = DataImporter(db)
    stats = importer.import_from_excel(excel_path)
    print("导入完成：")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    db.close()


if __name__ == "__main__":
    main()
