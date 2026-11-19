"""
数据库层：SQLite 操作，支持发票、银行流水、规则、记忆等的 CRUD
"""
import sqlite3
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import List, Optional, Tuple

from src.config.settings import Config, get_config
from src.data.models import (
    Company, User, Invoice, BankTransaction,
    KnowledgeRule, RuleStatus, TransactionDirection, Memory, UserPermission,
    RunRecord, ToolCall,
)


class Database:
    """SQLite 数据库管理器"""

    def __init__(self, config: Optional[Config] = None):
        self.config = config or get_config()
        db_path = str(self.config.database.path)
        if db_path != ":memory:":
            Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._create_tables()

    def _create_tables(self):
        """创建所有数据表"""
        cursor = self.conn.cursor()

        # 企业表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS companies (
                company_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                short_name TEXT NOT NULL
            )
        """)

        # 用户表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                name TEXT NOT NULL
            )
        """)

        # 用户权限表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_permissions (
                user_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                permission TEXT NOT NULL,
                PRIMARY KEY (user_id, company_id),
                FOREIGN KEY (user_id) REFERENCES users(user_id),
                FOREIGN KEY (company_id) REFERENCES companies(company_id)
            )
        """)

        # 发票表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS invoices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                invoice_id TEXT NOT NULL,
                invoice_date DATE NOT NULL,
                seller_name TEXT NOT NULL,
                project_name TEXT NOT NULL,
                amount REAL NOT NULL,
                purpose TEXT,
                remark TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(company_id, invoice_id)
            )
        """)
        invoice_columns={row[1] for row in cursor.execute('PRAGMA table_info(invoices)')}
        if 'lifecycle_status' not in invoice_columns:
            cursor.execute("ALTER TABLE invoices ADD COLUMN lifecycle_status TEXT NOT NULL DEFAULT 'active'")
        if 'correction_of' not in invoice_columns:
            cursor.execute("ALTER TABLE invoices ADD COLUMN correction_of TEXT")

        # 银行流水表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bank_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                transaction_id TEXT NOT NULL,
                transaction_date DATE NOT NULL,
                direction TEXT NOT NULL,
                amount REAL NOT NULL,
                counterparty TEXT NOT NULL,
                remark TEXT,
                UNIQUE(company_id, transaction_id)
            )
        """)

        # 知识库规则表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT NOT NULL,
                rule_name TEXT NOT NULL,
                version TEXT NOT NULL,
                applicable_companies TEXT NOT NULL,
                effective_date DATE NOT NULL,
                status TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(rule_id, version)
            )
        """)

        # 记忆表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                memory_id TEXT UNIQUE NOT NULL,
                user_id TEXT NOT NULL,
                company_id TEXT,
                memory_type TEXT NOT NULL,
                content TEXT NOT NULL,
                importance REAL NOT NULL DEFAULT 0.5,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                tags TEXT,
                is_deleted INTEGER DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            )
        """)

        # 运行记录表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS run_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                session_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                company_id TEXT,
                messages TEXT NOT NULL,
                tool_calls TEXT NOT NULL,
                memories_used TEXT,
                rules_applied TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 会话表
        # Additive migration keeps existing local execution history readable.
        if 'events' not in {row[1] for row in cursor.execute('PRAGMA table_info(run_records)')}:
            cursor.execute("ALTER TABLE run_records ADD COLUMN events TEXT NOT NULL DEFAULT '[]'")
        if 'model_inputs' not in {row[1] for row in cursor.execute('PRAGMA table_info(run_records)')}:
            cursor.execute("ALTER TABLE run_records ADD COLUMN model_inputs TEXT NOT NULL DEFAULT '[]'")
        if 'metrics' not in {row[1] for row in cursor.execute('PRAGMA table_info(run_records)')}:
            cursor.execute("ALTER TABLE run_records ADD COLUMN metrics TEXT NOT NULL DEFAULT '{}'")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                current_company TEXT,
                current_month TEXT,
                is_active INTEGER DEFAULT 1,
                last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            )
        """)

        cursor.execute("""CREATE TABLE IF NOT EXISTS conversation_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversation_session ON conversation_messages(session_id,id)")
        if not cursor.execute("SELECT 1 FROM sqlite_master WHERE name='idx_one_task_memory'").fetchone():
            cursor.execute("""UPDATE memories SET is_deleted=1 WHERE memory_type='task_state' AND is_deleted=0
                AND rowid NOT IN (SELECT MAX(rowid) FROM memories WHERE memory_type='task_state' AND is_deleted=0
                                 GROUP BY user_id,company_id)""")
            cursor.execute("""CREATE UNIQUE INDEX idx_one_task_memory
                ON memories(user_id,ifnull(company_id,'')) WHERE memory_type='task_state' AND is_deleted=0""")

        self.conn.commit()
        from src.platform.schema import initialize
        initialize(self.conn)

    @contextmanager
    def _transaction(self):
        """事务上下文管理器"""
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ==================== 企业/用户 ====================

    def get_company(self, company_id: str) -> Optional[Company]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,))
        row = cursor.fetchone()
        if row:
            return Company(company_id=row["company_id"], name=row["name"], short_name=row["short_name"])
        return None

    def get_all_companies(self) -> List[Company]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM companies")
        return [Company(company_id=r["company_id"], name=r["name"], short_name=r["short_name"]) for r in cursor.fetchall()]

    def get_user(self, user_id: str) -> Optional[User]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            return None
        cursor.execute("SELECT company_id, permission FROM user_permissions WHERE user_id = ?", (user_id,))
        perms = {r["company_id"]: r["permission"] for r in cursor.fetchall()}
        perm_map = {k: UserPermission(v) for k, v in perms.items()}
        return User(user_id=row["user_id"], name=row["name"], permissions=perm_map)

    def get_all_users(self) -> List[User]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM users")
        users = []
        for row in cursor.fetchall():
            uid = row["user_id"]
            cursor.execute("SELECT company_id, permission FROM user_permissions WHERE user_id = ?", (uid,))
            perms = {r["company_id"]: UserPermission(r["permission"]) for r in cursor.fetchall()}
            users.append(User(user_id=uid, name=row["name"], permissions=perms))
        return users

    # ==================== 发票 ====================

    @staticmethod
    def _parse_date(value) -> date:
        """将数据库中的日期值统一转换为 date 对象"""
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
        return value

    def get_invoices(self, company_id: str, month: int, year: int = 2026) -> List[Invoice]:
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT company_id, invoice_id, invoice_date, seller_name, project_name,
                      amount, purpose, remark FROM invoices
               WHERE company_id = ? AND strftime('%Y', invoice_date) = ? AND strftime('%m', invoice_date) = ?""",
            (company_id, f"{year}", f"{month:02d}")
        )
        invoices = []
        for row in cursor.fetchall():
            inv = Invoice(
                company_id=row["company_id"],
                invoice_id=row["invoice_id"],
                invoice_date=self._parse_date(row["invoice_date"]),
                seller_name=row["seller_name"],
                project_name=row["project_name"],
                amount=Decimal(str(row["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                purpose=row["purpose"],
                remark=row["remark"],
            )
            invoices.append(inv)
        return invoices

    def get_invoice(self, company_id: str, invoice_id: str) -> Optional[Invoice]:
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT * FROM invoices WHERE company_id = ? AND invoice_id = ?",
            (company_id, invoice_id)
        )
        row = cursor.fetchone()
        if not row:
            return None
        return Invoice(
            company_id=row["company_id"],
            invoice_id=row["invoice_id"],
            invoice_date=self._parse_date(row["invoice_date"]),
            seller_name=row["seller_name"],
            project_name=row["project_name"],
            amount=Decimal(str(row["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            purpose=row["purpose"],
            remark=row["remark"],
        )

    def get_all_invoices(self) -> List[Invoice]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM invoices ORDER BY company_id, invoice_date, invoice_id")
        invoices = []
        for row in cursor.fetchall():
            invoices.append(Invoice(
                company_id=row["company_id"],
                invoice_id=row["invoice_id"],
                invoice_date=self._parse_date(row["invoice_date"]),
                seller_name=row["seller_name"],
                project_name=row["project_name"],
                amount=Decimal(str(row["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                purpose=row["purpose"],
                remark=row["remark"],
            ))
        return invoices

    def update_invoice_purpose(self, company_id: str, invoice_id: str, purpose: str) -> bool:
        """更新发票用途"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE invoices SET purpose = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE company_id = ? AND invoice_id = ?""",
                (purpose, company_id, invoice_id)
            )
            return cursor.rowcount > 0

    def update_invoice_remark(self, company_id: str, invoice_id: str, remark: str) -> bool:
        """更新发票备注"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE invoices SET remark = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE company_id = ? AND invoice_id = ?""",
                (remark, company_id, invoice_id)
            )
            return cursor.rowcount > 0

    # ==================== 银行流水 ====================

    def get_bank_transactions(self, company_id: str, month: int, year: int = 2026) -> List[BankTransaction]:
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT * FROM bank_transactions
               WHERE company_id = ? AND strftime('%Y', transaction_date) = ? AND strftime('%m', transaction_date) = ?
               ORDER BY transaction_date, transaction_id""",
            (company_id, f"{year}", f"{month:02d}")
        )
        transactions = []
        for row in cursor.fetchall():
            transactions.append(BankTransaction(
                company_id=row["company_id"],
                transaction_id=row["transaction_id"],
                transaction_date=self._parse_date(row["transaction_date"]),
                direction=TransactionDirection(row["direction"]),
                amount=Decimal(str(row["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                counterparty=row["counterparty"],
                remark=row["remark"],
            ))
        return transactions

    def get_all_bank_transactions(self) -> List[BankTransaction]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM bank_transactions ORDER BY company_id, transaction_date, transaction_id")
        transactions = []
        for row in cursor.fetchall():
            transactions.append(BankTransaction(
                company_id=row["company_id"],
                transaction_id=row["transaction_id"],
                transaction_date=self._parse_date(row["transaction_date"]),
                direction=TransactionDirection(row["direction"]),
                amount=Decimal(str(row["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                counterparty=row["counterparty"],
                remark=row["remark"],
            ))
        return transactions

    # ==================== 知识库规则 ====================

    @staticmethod
    def _parse_date(value) -> date:
        """将数据库中的日期值统一转换为 date 对象"""
        if isinstance(value, date):
            return value
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
        return value

    def add_rule(self, rule: KnowledgeRule) -> bool:
        """添加或更新规则"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            companies_json = json.dumps(rule.applicable_companies, ensure_ascii=False)
            eff = rule.effective_date
            if isinstance(eff, date):
                eff = eff.isoformat()
            cursor.execute(
                """INSERT OR REPLACE INTO knowledge_rules
                   (rule_id, rule_name, version, applicable_companies, effective_date, status, content)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (rule.rule_id, rule.rule_name, rule.version, companies_json,
                 eff, rule.status.value, rule.content)
            )
            return True

    def get_active_rules(self, company_id: Optional[str] = None, month: Optional[int] = None) -> List[KnowledgeRule]:
        """获取当前有效规则（根据企业、月份筛选）"""
        cursor = self.conn.cursor()
        query = """SELECT rule_id, rule_name, version, applicable_companies, effective_date, status, content
                   FROM knowledge_rules WHERE status = '启用'"""
        params = []

        if company_id:
            query += " AND applicable_companies LIKE '%' || ? || '%'"
            params.append(company_id)

        if month:
            year = 2026
            query += " AND effective_date <= ?"
            params.append(f"{year}-{month:02d}-01")

        query += " ORDER BY rule_id, version DESC"

        cursor.execute(query, params)
        rules = []
        for row in cursor.fetchall():
            companies = json.loads(row["applicable_companies"])
            if company_id and company_id not in companies:
                continue
            rules.append(KnowledgeRule(
                rule_id=row["rule_id"],
                rule_name=row["rule_name"],
                version=row["version"],
                applicable_companies=companies,
                effective_date=self._parse_date(row["effective_date"]),
                status=RuleStatus(row["status"]),
                content=row["content"],
            ))
        return rules

    def get_rule(self, rule_id: str, version: Optional[str] = None) -> Optional[KnowledgeRule]:
        """获取指定规则"""
        cursor = self.conn.cursor()
        if version:
            cursor.execute(
                "SELECT * FROM knowledge_rules WHERE rule_id = ? AND version = ? AND status = '启用'",
                (rule_id, version)
            )
        else:
            cursor.execute(
                """SELECT * FROM knowledge_rules WHERE rule_id = ? AND status = '启用'
                   ORDER BY version DESC LIMIT 1""",
                (rule_id,)
            )
        row = cursor.fetchone()
        if not row:
            return None
        companies = json.loads(row["applicable_companies"])
        return KnowledgeRule(
            rule_id=row["rule_id"],
            rule_name=row["rule_name"],
            version=row["version"],
            applicable_companies=companies,
            effective_date=self._parse_date(row["effective_date"]),
            status=RuleStatus(row["status"]),
            content=row["content"],
        )

    def deactivate_rule(self, rule_id: str, version: str) -> bool:
        """停用规则"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE knowledge_rules SET status = '已停用' WHERE rule_id = ? AND version = ?",
                (rule_id, version)
            )
            return cursor.rowcount > 0

    def activate_rule(self, rule_id: str, version: str) -> bool:
        """启用规则"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE knowledge_rules SET status = '启用' WHERE rule_id = ? AND version = ?",
                (rule_id, version)
            )
            return cursor.rowcount > 0

    def get_all_rules(self) -> List[KnowledgeRule]:
        """获取所有规则（含已停用）"""
        cursor = self.conn.cursor()
        cursor.execute("""SELECT * FROM knowledge_rules ORDER BY rule_id, version DESC""")
        rules = []
        for row in cursor.fetchall():
            companies = json.loads(row["applicable_companies"])
            rules.append(KnowledgeRule(
                rule_id=row["rule_id"],
                rule_name=row["rule_name"],
                version=row["version"],
                applicable_companies=companies,
                effective_date=self._parse_date(row["effective_date"]),
                status=RuleStatus(row["status"]),
                content=row["content"],
            ))
        return rules

    # ==================== 记忆管理 ====================

    def save_memory(self, memory: Memory) -> str:
        """保存记忆"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            tags_json = json.dumps(memory.tags, ensure_ascii=False)
            cursor.execute(
                """INSERT INTO memories
                   (memory_id, user_id, company_id, memory_type, content, importance,
                    created_at, expires_at, tags, is_deleted)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
                (
                    memory.memory_id, memory.user_id, memory.company_id,
                    memory.memory_type, memory.content, memory.importance,
                    memory.created_at.isoformat(),
                    memory.expires_at.isoformat() if memory.expires_at else None,
                    tags_json,
                )
            )
            return memory.memory_id

    def get_memories(self, user_id: str, company_id: Optional[str] = None,
                     memory_type: Optional[str] = None) -> List[Memory]:
        """获取用户的记忆"""
        cursor = self.conn.cursor()
        query = """SELECT * FROM memories
                   WHERE user_id = ? AND is_deleted = 0"""
        params = [user_id]

        if company_id:
            query += " AND (company_id = ? OR company_id IS NULL)"
            params.append(company_id)
        else:
            query += " AND (company_id IS NULL OR company_id = ?)"
            params.append(None)

        if memory_type:
            query += " AND memory_type = ?"
            params.append(memory_type)

        query += " ORDER BY importance DESC, created_at DESC"
        cursor.execute(query, params)

        memories = []
        for row in cursor.fetchall():
            tags = json.loads(row["tags"]) if row["tags"] else []
            expires = datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None
            memories.append(Memory(
                memory_id=row["memory_id"],
                user_id=row["user_id"],
                company_id=row["company_id"],
                memory_type=row["memory_type"],
                content=row["content"],
                importance=row["importance"],
                created_at=datetime.fromisoformat(row["created_at"]),
                expires_at=expires,
                tags=tags,
            ))
        return memories

    def get_active_task_memory(self, user_id: str, company_id: Optional[str] = None) -> Optional[str]:
        """获取未完成任务记忆（每个用户最多一个）"""
        memories = self.get_memories(user_id, company_id, "task_state")
        for m in memories:
            if m.expires_at and m.expires_at < datetime.now():
                continue
            return m.content
        return None

    def delete_memory(self, memory_id: str, user_id: str) -> bool:
        """删除记忆"""
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE memories SET is_deleted = 1 WHERE memory_id = ? AND user_id = ?",
                (memory_id, user_id)
            )
            return cursor.rowcount > 0

    def update_memory_importance(self, memory_id: str, importance: float) -> bool:
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE memories SET importance = ? WHERE memory_id = ?",
                (importance, memory_id)
            )
            return cursor.rowcount > 0

    # ==================== 会话管理 ====================

    def save_session(self, session_id: str, user_id: str, company_id: Optional[str] = None):
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO sessions (session_id, user_id, current_company, last_active)
                   VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(session_id) DO UPDATE SET
                       current_company = excluded.current_company,
                       last_active = CURRENT_TIMESTAMP""",
                (session_id, user_id, company_id)
            )

    def get_session(self, session_id: str) -> Optional[dict]:
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)

    # ==================== 运行记录 ====================

    def save_run_record(self, record: RunRecord) -> str:
        def audit_json(value):
            text=json.dumps(value,ensure_ascii=False)
            if self.config.model.api_key:
                text=text.replace(self.config.model.api_key,'[密钥已隐藏]')
            return text
        with self._transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO run_records
                   (record_id, session_id, user_id, company_id, messages, tool_calls,
                   memories_used, rules_applied, created_at, events, model_inputs, metrics)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record.record_id, record.session_id, record.user_id,
                    record.company_id,
                    audit_json(record.messages),
                    audit_json([tc.to_dict() for tc in record.tool_calls]),
                    audit_json(record.memories_used),
                    audit_json(record.rules_applied),
                    record.created_at.isoformat(),
                    audit_json(record.events),
                    audit_json(record.model_inputs),
                    audit_json(record.metrics),
                )
            )
            return record.record_id

    def get_run_records(self, session_id: Optional[str] = None, limit: int = 20) -> List[dict]:
        cursor = self.conn.cursor()
        if session_id:
            cursor.execute(
                """SELECT * FROM run_records WHERE session_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (session_id, limit)
            )
        else:
            cursor.execute(
                """SELECT * FROM run_records ORDER BY created_at DESC LIMIT ?""",
                (limit,)
            )
        records = []
        for row in cursor.fetchall():
            records.append({
                "record_id": row["record_id"],
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "company_id": row["company_id"],
                "message_count": len(json.loads(row["messages"])) if row["messages"] else 0,
                "tool_call_count": len(json.loads(row["tool_calls"])) if row["tool_calls"] else 0,
                "created_at": row["created_at"],
            })
        return records

    def get_session_messages(self, session_id: str, limit: int = 50) -> List[dict]:
        """获取会话的完整消息历史"""
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT messages FROM run_records WHERE session_id = ?
               ORDER BY created_at DESC LIMIT 1""",
            (session_id,)
        )
        row = cursor.fetchone()
        if not row or not row["messages"]:
            return []
        return json.loads(row["messages"])

    # ==================== 统计 ====================

    def get_invoice_stats(self, company_id: str, month: int, year: int = 2026) -> dict:
        """发票金额统计"""
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT COUNT(*) as count, COALESCE(SUM(amount), 0) as total
               FROM invoices
               WHERE company_id = ? AND strftime('%Y', invoice_date) = ? AND strftime('%m', invoice_date) = ?""",
            (company_id, f"{year}", f"{month:02d}")
        )
        row = cursor.fetchone()
        return {"count": row["count"], "total": float(row["total"])}

    def get_bank_stats(self, company_id: str, month: int, year: int = 2026) -> dict:
        """银行收支统计"""
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT
                   SUM(CASE WHEN direction = '收入' THEN amount ELSE 0 END) as income,
                   SUM(CASE WHEN direction = '支出' THEN amount ELSE 0 END) as expense,
                   COUNT(*) as count
               FROM bank_transactions
               WHERE company_id = ? AND strftime('%Y', transaction_date) = ? AND strftime('%m', transaction_date) = ?""",
            (company_id, f"{year}", f"{month:02d}")
        )
        row = cursor.fetchone()
        return {
            "income": float(row["income"] or 0),
            "expense": float(row["expense"] or 0),
            "count": row["count"],
        }

    def close(self):
        self.conn.close()


# 全局数据库单例
_db_instance: Optional[Database] = None


def get_db(config: Optional[Config] = None) -> Database:
    global _db_instance
    if _db_instance is None:
        _db_instance = Database(config)
    return _db_instance


def reset_db():
    global _db_instance
    if _db_instance:
        _db_instance.close()
    _db_instance = None
