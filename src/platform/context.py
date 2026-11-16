"""Rebuildable compact context with explicit source pointers and invalidation."""
import json
from src.platform.registry import dumps, stamp


def invalidate(db, user, company):
    # Keep audit records, but never replay old conversational copies of revoked
    # preferences, disabled rules or superseded documents into a new model call.
    maximum=db.conn.execute('SELECT COALESCE(MAX(id),0) FROM conversation_messages').fetchone()[0]
    db.conn.execute('INSERT INTO context_epochs VALUES (?,?,?) ON CONFLICT(user_id,company_id) DO UPDATE SET cutoff_id=excluded.cutoff_id',
        (user,company or '',maximum))
    db.conn.execute('DELETE FROM conversation_summaries WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=? AND current_company IS ?)',(user,company))


def history(db, session, limit=20):
    scope=db.get_session(session)
    if not scope:
        return [],None
    epoch=db.conn.execute('SELECT cutoff_id FROM context_epochs WHERE user_id=? AND company_id=?',
        (scope['user_id'],scope['current_company'] or '')).fetchone()
    cutoff=epoch[0] if epoch else 0
    rows=db.conn.execute('SELECT id,role,content FROM conversation_messages WHERE session_id=? AND id>? ORDER BY id DESC LIMIT ?',
        (session,cutoff,limit)).fetchall()
    rows=list(reversed(rows))
    start=rows[0]['id'] if rows else cutoff+1
    omitted=db.conn.execute('SELECT id,role,content FROM conversation_messages WHERE session_id=? AND id>? AND id<? ORDER BY id DESC LIMIT 12',
        (session,cutoff,start)).fetchall()
    # Task constraints and pending objects live separately and are never inferred
    # from a lossy summary. History index is data, not fresh authorization.
    summary={'kind':'历史索引，不能当作当前规则、偏好或保存授权','throughId':start-1,
        'recentTopics':[{'messageId':r['id'],'role':r['role'],'excerpt':r['content'][:200]} for r in reversed(omitted)],
        'source':'read_conversation 工具可按消息编号回溯，历史金额需重新查询'} if omitted else None
    if summary:
        with db._transaction() as conn:
            conn.execute('INSERT INTO conversation_summaries VALUES (?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET through_id=excluded.through_id,document=excluded.document,updated_at=excluded.updated_at',
                (session,start-1,dumps(summary),stamp()))
    return [{'role':r['role'],'content':r['content']} for r in rows],summary


def invalidate_company(db, company):
    for row in db.conn.execute('SELECT DISTINCT user_id FROM sessions WHERE current_company=?',(company,)).fetchall():
        invalidate(db,row[0],company)
