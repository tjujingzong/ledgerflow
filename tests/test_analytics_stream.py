"""Query invariants and streaming protocol regression tests; live API is separate."""
import asyncio
import json
import threading
import time

import httpx
import pytest

from src.config.settings import Config
from src.core.llm_client import LLMClient
from src.data.database import Database
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.tools.finance_tools import FinanceTools


@pytest.fixture
def finance(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'finance.db')
    cfg.model.api_key = 'test-only-key'
    db = Database(cfg)
    DataImporter(db).import_from_excel(cfg.assets_dir / '02_示例数据.xlsx')
    KnowledgeBase(db).bootstrap()
    yield cfg, db, FinanceTools(db, KnowledgeBase(db))
    db.close()


EXPENSES = [{'field': 'direction', 'op': 'eq', 'value': 'expense'}]


def analyze(finance, **plan):
    _, db, tools = finance
    return tools.analyze_finance(db.get_user('U001'), 'C001', dataset='bank', month=9, year=2026, **plan)


def test_ranking_uses_expenses_and_preserves_ties(finance):
    result = analyze(finance, filters=EXPENSES, operation='rows', limit=1)
    assert result.success
    assert result.data['rows'][0]['id'] == 'T008'
    assert result.data['rows'][0]['amount'] == '2680.50'
    assert result.data['summary']['total'] == '7180.74'
    _, db, _ = finance
    with db._transaction() as conn:
        conn.execute("""INSERT INTO bank_transactions
            (company_id,transaction_id,transaction_date,direction,amount,counterparty)
            VALUES ('C001','T-TIE','2026-09-30','支出',2680.50,'并列供应商')""")
    tied = analyze(finance, filters=EXPENSES, operation='rows', limit=1)
    assert {row['id'] for row in tied.data['rows']} == {'T008', 'T-TIE'}


def test_same_tool_handles_grouping_filtering_and_date_ranges(finance):
    result = analyze(finance, filters=EXPENSES, operation='group', group_by=['counterparty'], limit=3)
    assert result.success and len(result.data['rows']) == 3
    assert result.data['rows'][0]['total'] == '2680.50'
    result = analyze(finance, filters=EXPENSES, operation='group', group_by=['month'],
                     date_from='2026-08-01', date_to='2026-09-30')
    assert result.success and '2026-09' in [row['month'] for row in result.data['rows']]
    result = analyze(finance, operation='rows', filters=[*EXPENSES, {'field': 'amount', 'op': 'gte', 'value': 1000}])
    assert result.data['matchedCount'] == 2


def test_empty_results_and_permission_are_distinct(finance):
    _, db, tools = finance
    empty = tools.analyze_finance(db.get_user('U001'), 'C001', dataset='bank', month=7, operation='summary')
    denied = tools.analyze_finance(db.get_user('U002'), 'C002', dataset='bank', month=9)
    assert empty.success and empty.data['summary'] == {'count': 0, 'total': '0.00', 'average': '0.00', 'min': None, 'max': None}
    assert not denied.success and denied.data is None and '无权限' in denied.error


@pytest.mark.parametrize('plan', [
    {'filters': [{'field': 'amount; DROP TABLE invoices', 'op': 'eq', 'value': 0}]},
    {'filters': [{'field': 'amount', 'op': 'gte', 'value': 'NaN'}]},
    {'filters': [{'field': 'direction', 'op': 'eq', 'value': 'all'}]},
    {'operation': 'group', 'group_by': ['purpose']},
    {'date_from': '2026-09-01'}, {'limit': 101}, {'sql': 'SELECT * FROM users'},
])
def test_invalid_queries_cannot_expand_access_or_execute_code(finance, plan):
    result = analyze(finance, **plan)
    assert not result.success and result.error
    assert finance[1].conn.execute('SELECT count(*) FROM invoices').fetchone()[0] > 0


def test_provider_stream_reassembles_tool_arguments_and_never_relays_reasoning(monkeypatch):
    class Bytes(httpx.AsyncByteStream):
        async def __aiter__(self):
            packets = [
                {'delta': {'reasoning_content': 'private deliberation'}},
                {'delta': {'content': '查询中'}},
                {'delta': {'tool_calls': [{'index': 0, 'id': 'call_1', 'function': {'name': 'analyze_', 'arguments': '{"dataset":'}}]}},
                {'delta': {'tool_calls': [{'index': 0, 'function': {'name': 'finance', 'arguments': '"bank"}'}}]}},
                {'delta': {}, 'finish_reason': 'tool_calls'},
            ]
            raw = ''.join('data: ' + json.dumps({'choices': [packet]}, ensure_ascii=False) + '\n\n' for packet in packets).encode()
            # Split inside Chinese UTF-8 and across SSE delimiters.
            for index in range(0, len(raw), 3):
                yield raw[index:index+3]
            yield b'data: [DONE]\n\n'

    actual_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda req: httpx.Response(200, stream=Bytes(), headers={'content-type': 'text/event-stream'}))
    monkeypatch.setattr('src.core.llm_client.httpx.AsyncClient', lambda **kwargs: actual_client(**kwargs, transport=transport))

    async def collect():
        return [event async for event in LLMClient(Config()).stream_assistant_response('system', [])]
    events = asyncio.run(collect())
    assert [event['text'] for event in events if event['type'] == 'delta'] == ['查询中']
    call = events[-1]['response']['tool_calls'][0]
    assert call['function'] == {'name': 'analyze_finance', 'arguments': '{"dataset":"bank"}'}
    assert 'private deliberation' not in json.dumps(events)


class ScriptedLLM:
    def __init__(self, config):
        self.turn = 0

    async def stream_assistant_response(self, system, messages, tools):
        self.turn += 1
        if self.turn == 1:
            yield {'type': 'response', 'response': {'content': '', 'tool_calls': [{'id': 'call_test', 'type': 'function', 'function': {
                'name': 'analyze_finance', 'arguments': json.dumps({'dataset': 'bank', 'filters': EXPENSES, 'limit': 1})}}]}}
        else:
            for text in ['最大支出为 **', '2,680.50', ' 元**（T008）。']:
                yield {'type': 'delta', 'text': text}
            yield {'type': 'response', 'response': {'content': '最大支出为 **2,680.50 元**（T008）。'}}


def test_sse_auth_events_persistence_and_session_lock(finance, monkeypatch):
    import server
    monkeypatch.setattr(server, 'LLMClient', ScriptedLLM)
    app = server.create_app(finance[0])
    client = app.test_client()
    sid = client.post('/api/chat/start', json={'user_id': 'U001', 'company_id': 'C001', 'month':9, 'year':2026}).json['sessionId']
    assert client.post('/api/chat/stream', json={'user_id': 'U002', 'session_id': sid, 'message': '最大支出'}).status_code == 404
    response = client.post('/api/chat/stream', json={'user_id': 'U001', 'session_id': sid, 'message': '最大支出'})
    assert response.mimetype == 'text/event-stream'
    events = [json.loads(line[6:]) for line in response.data.decode().splitlines() if line.startswith('data: ')]
    assert events[0]['type'] == 'status'
    assert sum(event['type'] == 'delta' for event in events) == 3
    assert events[-1]['type'] == 'done' and events[-1]['success']
    record = client.get('/api/records/' + events[-1]['recordId']).json
    assert record['tools'][0]['结果']['rows'][0]['id'] == 'T008'
    assert any(stage.get('parameters') for stage in record['stages'])
    assert record['messages'][-1]['content'] == events[-1]['reply']
    # Same session is usable again after the streaming worker releases its lock.
    assert client.post('/api/chat/stream', json={'session_id': sid, 'message': '再次查询'}).status_code == 200


def test_disconnect_keeps_run_then_releases_lock_and_preserves_audit(finance, monkeypatch):
    import server
    waiting = threading.Event()
    release = threading.Event()
    class WaitingLLM:
        def __init__(self, config): pass
        async def stream_assistant_response(self, *args):
            waiting.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            yield {'type':'response','response':{'content':'任务已完成'}}
    monkeypatch.setattr(server, 'LLMClient', WaitingLLM)
    client = server.create_app(finance[0]).test_client()
    sid = client.post('/api/chat/start', json={'user_id': 'U001', 'company_id': 'C001'}).json['sessionId']
    response = client.post('/api/chat/stream', json={'session_id': sid, 'message': '测试断线'}, buffered=False)
    assert waiting.wait(3)
    busy = client.post('/api/chat/stream', json={'session_id': sid, 'message': '重复提交'})
    assert busy.status_code == 409
    response.close()
    # A disconnected viewer does not cancel or restart the original work.
    assert client.post('/api/chat/stream',json={'session_id':sid,'message':'断线后重复请求'}).status_code==409
    release.set()
    for _ in range(100):
        records = client.get('/api/records').json
        if records:
            break
        time.sleep(.01)
    assert records and records[0]['stages'][-1]['status'] == 'completed'
