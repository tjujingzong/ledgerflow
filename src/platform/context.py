"""Rebuildable compact context with explicit source pointers and invalidation."""
import json
import re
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
    summary = semantic_summary(omitted, start-1) if omitted else None
    if summary:
        with db._transaction() as conn:
            conn.execute('INSERT INTO conversation_summaries VALUES (?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET through_id=excluded.through_id,document=excluded.document,updated_at=excluded.updated_at',
                (session,start-1,dumps(summary),stamp()))
    return [{'role':r['role'],'content':r['content']} for r in rows],summary


def semantic_summary(rows, through_id):
    """Build a compact, inspectable conversation summary from old turns.

    This is intentionally extractive and deterministic: facts are copied with
    message references, constraints and open questions remain explicit, and a
    failed summary can never erase the original conversation ledger.
    """
    facts=[]; constraints=[]; open_questions=[]; topics=[]
    for row in reversed(rows):
        text=str(row['content'] or '').strip()
        if not text: continue
        ids=sorted(set(re.findall(r'\b(?:F|T|R|doc_|corr_|review_)[A-Za-z0-9_-]{2,32}\b',text)))
        amounts=sorted(set(re.findall(r'(?:¥|￥)?\d[\d,]*(?:\.\d{1,2})?\s*(?:元)?',text)))
        periods=sorted(set(re.findall(r'(?:20\d{2}年)?\s*[1-9两三四五六七八九十]{1,3}\s*月',text)))
        if ids or amounts or periods:
            facts.append({'messageId':row['id'],'role':row['role'],'ids':ids[:8],'amounts':amounts[:8],'periods':periods[:4],
                          'excerpt':text[:240]})
        if any(word in text for word in ('必须','只要','仅修改','不要','不能','先','尚未保存','不自动')):
            constraints.append({'messageId':row['id'],'text':text[:240]})
        if text.endswith(('吗','？','?')) or '请确认' in text or '待补充' in text:
            open_questions.append({'messageId':row['id'],'text':text[:240]})
        topic=text[:32].replace('\n',' ')
        if topic and topic not in topics: topics.append(topic)
    return {'kind':'语义摘要（可回溯，不是授权）','version':2,'throughId':through_id,
            'facts':facts[:20],'constraints':constraints[:12],'openQuestions':open_questions[:8],
            'topics':topics[:8],'source':'read_conversation 工具可按消息编号回溯；金额、权限和规则必须重新查询'}


def invalidate_company(db, company):
    for row in db.conn.execute('SELECT DISTINCT user_id FROM sessions WHERE current_company=?',(company,)).fetchall():
        invalidate(db,row[0],company)
