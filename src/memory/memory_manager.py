"""
记忆管理：短期记忆（对话历史）+ 长期记忆（跨会话持久化）

设计要点：
- 仅保存用户明确提出的长期信息，任务进度由执行器维护
- 用户与企业作用域隔离
- 任务状态记忆：每个用户/企业最多一条未完成任务记忆
- 过期机制：支持自动过期清理
"""
import uuid
import json
from datetime import datetime, timedelta
from typing import List, Optional

from src.config.settings import Config
from src.data.database import Database
from src.data.models import Memory, ConversationRole


class MemoryManager:
    """记忆管理器"""

    def __init__(self, db: Database, config: Optional[Config] = None):
        self.db = db
        self.config = config or Config()

    # ==================== 短期记忆（对话历史）====================

    def add_short_term_message(
        self,
        session_id: str,
        role: ConversationRole,
        content: str,
        metadata: Optional[dict] = None,
    ):
        """Persist conversation independently of immutable execution records."""
        with self.db._transaction() as conn:
            conn.execute("""INSERT INTO conversation_messages
                (session_id,role,content,metadata,created_at) VALUES (?,?,?,?,?)""",
                (session_id, role.value, content, json.dumps(metadata or {}, ensure_ascii=False),
                 datetime.now().isoformat()))

    def get_recent_messages(self, session_id: str, limit: int = 20) -> List[dict]:
        """获取最近 N 轮消息"""
        rows = self.db.conn.execute("""SELECT role,content,metadata,created_at
            FROM conversation_messages WHERE session_id=? ORDER BY id DESC LIMIT ?""",
            (session_id, limit)).fetchall()
        return [{"role": r["role"], "content": r["content"],
                 "metadata": json.loads(r["metadata"]), "timestamp": r["created_at"]}
                for r in reversed(rows)]

    # ==================== 长期记忆 CRUD ====================

    def save_long_term_memory(
        self,
        user_id: str,
        content: str,
        memory_type: str = "task_state",
        company_id: Optional[str] = None,
        importance: float = 0.5,
        tags: Optional[List[str]] = None,
        ttl_days: Optional[int] = None,
        topic: Optional[str] = None,
    ) -> str:
        """保存长期记忆"""
        if memory_type == "task_state":
            return self.update_task_state(user_id, company_id, content, importance)
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 2000:
            raise ValueError('记忆内容应为 1–2000 字符。')
        if memory_type not in {'preference', 'context'}:
            raise ValueError('不支持的长期记忆类型。')
        if ttl_days is not None and (type(ttl_days) is not int or not 1<=ttl_days<=365):
            raise ValueError('有效期须为1–365天。')
        if topic is not None:
            if not isinstance(topic,str) or not 1<=len(topic.strip())<=80:
                raise ValueError('记忆主题应为1–80字符。')
            previous=self.db.conn.execute('SELECT memory_id FROM memory_topics WHERE user_id=? AND company_id=? AND type=? AND topic=?',
                (user_id,company_id or '',memory_type,topic.strip())).fetchone()
            if previous:
                row=self.db.conn.execute('SELECT 1 FROM memories WHERE memory_id=? AND is_deleted=0',(previous[0],)).fetchone()
                if row:
                    self.update_memory(previous[0],user_id,company_id,content)
                    if ttl_days:
                        with self.db._transaction() as conn:
                            conn.execute('UPDATE memories SET expires_at=? WHERE memory_id=?',((datetime.now()+timedelta(days=ttl_days)).isoformat(),previous[0]))
                    return previous[0]
        old = self.db.conn.execute("""SELECT memory_id FROM memories WHERE user_id=?
            AND company_id IS ? AND memory_type=? AND content=? AND is_deleted=0""",
            (user_id, company_id, memory_type, content.strip())).fetchone()
        if old:
            return old[0]
        mid = f"mem_{uuid.uuid4().hex[:8]}"
        now = datetime.now()
        expires = None
        if ttl_days:
            expires = now + timedelta(days=ttl_days)
        mem = Memory(
            memory_id=mid,
            user_id=user_id,
            company_id=company_id,
            memory_type=memory_type,
            content=content,
            importance=importance,
            created_at=now,
            expires_at=expires,
            tags=tags or [],
        )
        self.db.save_memory(mem)
        if topic:
            with self.db._transaction() as conn:
                conn.execute('INSERT INTO memory_topics VALUES (?,?,?,?,?) ON CONFLICT(user_id,company_id,type,topic) DO UPDATE SET memory_id=excluded.memory_id',
                    (user_id,company_id or '',memory_type,topic.strip(),mid))
        return mid

    def retrieve_memories(
        self,
        user_id: str,
        company_id: Optional[str] = None,
        memory_type: Optional[str] = None,
        min_importance: Optional[float] = None,
    ) -> List[Memory]:
        """检索长期记忆"""
        # Remove expired active content and invalidate every cached prompt copy.
        from src.platform.context import invalidate
        with self.db._transaction() as conn:
            expired=conn.execute('SELECT memory_id FROM memories WHERE user_id=? AND company_id IS ? AND is_deleted=0 AND expires_at IS NOT NULL AND expires_at<=?',
                (user_id,company_id,datetime.now().isoformat())).fetchall()
            if expired:
                conn.execute("UPDATE memories SET is_deleted=1,content='',tags='[]' WHERE user_id=? AND company_id IS ? AND expires_at IS NOT NULL AND expires_at<=?",(user_id,company_id,datetime.now().isoformat()))
                invalidate(self.db,user_id,company_id)
        memories = self.db.get_memories(user_id, company_id, memory_type)
        # 过滤过期
        now = datetime.now()
        memories = [m for m in memories if m.expires_at is None or m.expires_at > now]
        if min_importance is not None:
            memories = [m for m in memories if m.importance >= min_importance]
        return memories

    def get_task_state(self, user_id: str, company_id: Optional[str] = None) -> Optional[str]:
        """获取未完成任务状态"""
        return self.db.get_active_task_memory(user_id, company_id)

    def update_task_state(
        self,
        user_id: str,
        company_id: Optional[str],
        state: str,
        importance: float = 0.9,
    ):
        """更新任务状态记忆（每个用户/企业最多一条）"""
        if not isinstance(state, str) or len(state) > 40000:
            raise ValueError('任务状态必须是 40000 字符以内的文本。')
        mid = f"mem_{uuid.uuid4().hex[:8]}"
        with self.db._transaction() as conn:
            conn.execute("UPDATE memories SET is_deleted=1 WHERE user_id=? AND company_id IS ? AND memory_type='task_state' AND is_deleted=0", (user_id, company_id))
            if state:
                conn.execute("""INSERT INTO memories (memory_id,user_id,company_id,memory_type,content,
                    importance,created_at,tags,is_deleted) VALUES (?,?,?,'task_state',?,?,?, ?,0)""",
                    (mid,user_id,company_id,state,importance,datetime.now().isoformat(),json.dumps(['task','persistent'])))
        return mid if state else None

    def task(self, user_id, company_id):
        raw = self.get_task_state(user_id, company_id)
        if not raw:
            return None
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else {'goal': raw, 'status': 'waiting_input'}
        except ValueError:
            return {'goal': raw, 'status': 'waiting_input'}

    def update_memory(self, memory_id, user_id, company_id, content, *, importance=None, tags=None, ttl_days=None):
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 2000:
            raise ValueError('记忆内容应为 1–2000 字符。')
        row = self.db.conn.execute("SELECT * FROM memories WHERE memory_id=? AND user_id=? AND company_id IS ? AND is_deleted=0", (memory_id,user_id,company_id)).fetchone()
        if not row:
            raise ValueError('记忆不存在或不属于当前用户和企业。')
        if row['memory_type'] == 'task_state':
            raise ValueError('任务进度由任务流程维护，请在对话中更正或取消任务。')
        if ttl_days is not None and (type(ttl_days) is not int or not 1<=ttl_days<=365):
            raise ValueError('有效期须为1–365天。')
        with self.db._transaction() as conn:
            conn.execute("UPDATE memories SET content=?, importance=?, tags=? WHERE memory_id=?",
                (content.strip(), importance if importance is not None else row['importance'],
                 json.dumps(tags,ensure_ascii=False) if tags is not None else row['tags'],memory_id))
            if ttl_days is not None:
                conn.execute('UPDATE memories SET expires_at=? WHERE memory_id=?',((datetime.now()+timedelta(days=ttl_days)).isoformat(),memory_id))
            from src.platform.context import invalidate
            from src.platform.registry import stamp
            from src.orchestration.task_service import digest
            invalidate(self.db,user_id,company_id)
            conn.execute('INSERT INTO memory_history(memory_id,user_id,company_id,action,old_content,new_content,at) VALUES (?,?,?,?,?,?,?)',
                (memory_id,user_id,company_id,'correct',digest(row['content']),digest(content.strip()),stamp()))
        return memory_id

    def delete_memory(self, memory_id: str, user_id: str) -> bool:
        row=self.db.conn.execute('SELECT * FROM memories WHERE memory_id=? AND user_id=? AND is_deleted=0',(memory_id,user_id)).fetchone()
        if not row:
            return False
        if row['memory_type']=='task_state':
            raise ValueError('任务进度请通过取消任务维护。')
        from src.platform.context import invalidate
        from src.platform.registry import stamp
        with self.db._transaction() as conn:
            conn.execute("UPDATE memories SET is_deleted=1,content='',tags='[]' WHERE memory_id=? AND user_id=?",(memory_id,user_id))
            conn.execute('DELETE FROM memory_topics WHERE memory_id=?',(memory_id,))
            invalidate(self.db,user_id,row['company_id'])
            conn.execute('INSERT INTO memory_history(memory_id,user_id,company_id,action,at) VALUES (?,?,?,?,?)',
                (memory_id,user_id,row['company_id'],'delete',stamp()))
        return True

    def list_memories(self, user_id: str, company_id: Optional[str] = None) -> List[Memory]:
        return self.retrieve_memories(user_id, company_id)

    # ==================== 内部方法 ====================

    def _load_messages(self, record_id: str) -> List[dict]:
        records = self.db.get_run_records(limit=999)
        for r in records:
            if r["record_id"] == record_id:
                try:
                    return __import__("json").loads(r.get("messages", "[]"))
                except Exception:
                    return []
        return []

    def _save_messages(self, record_id: str, messages: List[dict]):
        # 重新保存整个记录（简化实现，实际可优化）
        records = self.db.get_run_records(limit=999)
        for r in records:
            if r["record_id"] == record_id:
                import json
                from datetime import datetime as dt
                # 需要更新 run_records 表
                self.db.conn.execute(
                    "UPDATE run_records SET messages = ? WHERE record_id = ?",
                    (json.dumps(messages, ensure_ascii=False), record_id)
                )
                self.db.conn.commit()
                return
