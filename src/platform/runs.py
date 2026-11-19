"""Durable SSE outbox. Disconnecting a viewer never cancels a business run."""
import asyncio
import copy
import json
import threading
import time
import uuid
from flask import Response, g, jsonify, request
from src.core.errors import TaskError
from src.platform.registry import Registry, dumps, stamp
from src.orchestration.task_service import digest
from src.data.database import Database


class Runs:
    TERMINAL = {'completed', 'failed', 'interrupted'}

    def __init__(self, cfg, session, identity, acquire, llm_factory):
        self.cfg, self.session, self.identity, self.acquire = cfg, session, identity, acquire
        self.llm_factory = llm_factory

    @staticmethod
    def recover(db):
        # Called once when the single local server starts, never on request connections.
        with db._transaction() as conn:
            conn.execute("UPDATE durable_runs SET status='interrupted',updated_at=? WHERE status='running'", (stamp(),))

    def get(self, db, rid, user):
        row = db.conn.execute('SELECT * FROM durable_runs WHERE run_id=? AND user_id=?', (rid, user)).fetchone()
        if not row:
            raise TaskError('执行不存在或无权访问。', 404)
        Registry(db).authorize(user, row['company_id'])
        return dict(row)

    def events(self, db, rid, after=0):
        return [{'seq': r['seq'], **json.loads(r['payload'])} for r in db.conn.execute(
            'SELECT seq,payload FROM run_events WHERE run_id=? AND seq>? ORDER BY seq', (rid, after))]

    def start(self):
        body = request.get_json()
        sid, message = body.get('session_id'), body.get('message')
        if not isinstance(sid, str) or not isinstance(message, str) or not 1 <= len(message.strip()) <= 8000:
            raise TaskError('请选择会话并填写1–8000字符的消息。')
        scope = self.session(sid)
        user, company = scope['user_id'], scope['current_company']
        key = body.get('request_key') or uuid.uuid4().hex
        if not isinstance(key, str) or not 8 <= len(key) <= 160:
            raise TaskError('请求编号须为8–160字符。')
        fingerprint = digest({'sid': sid, 'message': message.strip()})
        old = g.db.conn.execute('SELECT * FROM durable_runs WHERE user_id=? AND request_key=?', (user, key)).fetchone()
        if old:
            if old['fingerprint'] != fingerprint:
                raise TaskError('同一请求编号的内容发生变化，未执行。', 409)
            return old['run_id'], True
        if not self.cfg.model.api_key:
            raise TaskError('请先在模型设置中配置并测试API。', 503)
        mutex = self.acquire(user, company)
        try:
            selected = g.db.conn.execute('SELECT agent_id FROM session_agents WHERE session_id=?', (sid,)).fetchone()
            policy = Registry(g.db).resolve(user, company, selected[0] if selected else 'ledger')
            rid = 'run_' + uuid.uuid4().hex
            with g.db._transaction() as conn:
                conn.execute('''INSERT INTO durable_runs
                    (run_id,session_id,user_id,company_id,request_key,fingerprint,status,input,result,agent_snapshot,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (rid, sid, user, company, key, fingerprint, 'running', message.strip(), None, dumps(policy), stamp(), stamp()))
                conn.execute('INSERT OR REPLACE INTO run_metrics(run_id,metrics,started_at) VALUES (?,?,?)', (rid,dumps({}),stamp()))
            thread = threading.Thread(target=self.worker, args=(rid, scope, policy, message.strip(), mutex), daemon=True)
            thread.start()
            return rid, False
        except Exception:
            mutex.release()
            raise

    def worker(self, rid, scope, policy, message, mutex):
        from src.core.agent_loop import CoreAgent
        from src.knowledge.knowledge_base import KnowledgeBase
        from src.memory.memory_manager import MemoryManager
        from src.tools.finance_tools import FinanceTools
        db = Database(self.cfg)
        seq = 0
        def publish(event):
            nonlocal seq
            seq += 1
            with db._transaction() as conn:
                conn.execute('INSERT INTO run_events VALUES (?,?,?,?)', (rid, seq, dumps(event), stamp()))
                if event['type'] == 'done':
                    conn.execute('UPDATE durable_runs SET status=?,result=?,updated_at=? WHERE run_id=?',
                        ('completed' if event.get('success') else 'failed', dumps(event), stamp(), rid))
                    conn.execute('INSERT OR REPLACE INTO run_metrics(run_id,metrics,started_at,completed_at) VALUES (?,?,COALESCE((SELECT started_at FROM run_metrics WHERE run_id=?),?),?)',
                        (rid,dumps(event.get('metrics') or {}),rid,stamp(),stamp()))
        async def execute():
            cfg = copy.deepcopy(self.cfg)
            cfg.model.model_name = policy['agent'].get('model') or cfg.model.model_name
            kb = KnowledgeBase(db)
            agent = CoreAgent(db, kb, MemoryManager(db, cfg), FinanceTools(db, kb), self.llm_factory(cfg), cfg)
            agent.policy = policy
            year, month = map(int, scope['current_month'].split('-')) if scope['current_month'] else (None, None)
            publish({'type': 'status', 'stage':'plan', 'status':'running','label':'已登记任务，可在断线后恢复回复',
                'runId': rid, 'agent': policy['agent']['name'], 'revision': policy['agent']['revision']})
            async for event in agent.process_stream(scope['session_id'], scope['user_id'], scope['current_company'], message, month, year):
                publish(event)
        try:
            asyncio.run(execute())
        except Exception as exc:
            publish({'type': 'error', 'message': str(exc) if isinstance(exc, (TaskError, ValueError)) else '执行中断，请查看已完成操作后继续。'})
        finally:
            with db._transaction() as conn:
                conn.execute("UPDATE durable_runs SET status='failed',updated_at=? WHERE run_id=? AND status='running'", (stamp(), rid))
            db.close()
            mutex.release()

    def stream(self, rid, after=0):
        user = self.identity()
        self.get(g.db, rid, user)
        if type(after) is not int or after < 0:
            raise TaskError('事件游标无效。')
        def generate():
            db = Database(self.cfg)
            cursor, last_heartbeat = after, time.monotonic()
            try:
                yield ': connected\n\n'
                while True:
                    # Recheck permission on every page of the durable outbox.
                    row = self.get(db, rid, user)
                    events = self.events(db, rid, cursor)
                    for event in events:
                        cursor = event.pop('seq')
                        event['seq'] = cursor
                        yield f'id: {cursor}\nevent: {event["type"]}\ndata: {dumps(event)}\n\n'
                    if row['status'] in self.TERMINAL:
                        if row['status'] == 'interrupted':
                            yield 'event: error\ndata: ' + dumps({'type':'error','message':'服务曾重启，本轮已中断。已保存操作和待确认预览保留，请查看任务状态后明确继续；不会自动重复执行。'}) + '\n\n'
                        break
                    if time.monotonic() - last_heartbeat > 10:
                        yield ': keep-alive\n\n'
                        last_heartbeat = time.monotonic()
                    time.sleep(.15)
            finally:
                db.close()
        return Response(generate(), mimetype='text/event-stream', headers={
            'Cache-Control':'no-cache, no-transform', 'X-Accel-Buffering':'no', 'X-Run-ID':rid})

    def stream_chat(self):
        rid, _ = self.start()
        return self.stream(rid)
