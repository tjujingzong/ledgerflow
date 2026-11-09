"""Optional real-model SSE acceptance against the project's sample bank data.

Loads the same .env configuration as server.py. Never prints credentials.
"""
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


def main():
    if not os.getenv('DEEPSEEK_API_KEY'):
        print('SKIP: configure the model API Key in .env first')
        return
    client = server.app.test_client()
    start = client.post('/api/chat/start', json={
        'user_id': 'U001', 'company_id': 'C001', 'month': 9, 'year': 2026})
    assert start.status_code == 200, start.status_code
    started = time.monotonic()
    response = client.post('/api/chat/stream', json={
        'user_id': 'U001', 'session_id': start.json['sessionId'],
        'message': '帮我查一下9月份哪笔开销最大'}, buffered=False)
    assert response.status_code == 200 and response.mimetype == 'text/event-stream'
    events, timing = [], {}
    with response:
        for frame in response.response:
            for line in frame.decode('utf-8').splitlines():
                if line.startswith('data: '):
                    event = json.loads(line[6:])
                    events.append(event)
                    timing.setdefault(event['type'], round(time.monotonic() - started, 3))
    done = next((event for event in events if event['type'] == 'done'), None)
    assert done and done['success'] and done['reply'].strip(), done
    deltas = [event for event in events if event['type'] == 'delta']
    assert len(deltas) > 1 and timing['status'] < 2
    record = client.get('/api/records/' + done['recordId'] + '?user_id=U001&company_id=C001').json
    queries = [tool for tool in record['tools'] if tool['工具'] == 'analyze_finance']
    assert queries and not queries[-1]['错误'], queries
    result = queries[-1]['结果']
    assert result['dataset'] == 'bank' and result['rows'][0]['id'] == 'T008'
    assert result['rows'][0]['amount'] == '2680.50'
    assert result['matchedCount'] == 8 and result['summary']['total'] == '7180.74'
    assert 'T008' in done['reply'] and any(amount in done['reply'] for amount in ('2680.50', '2,680.50'))
    assert record['stages'] and record['messages'][-1]['content'] == done['reply']
    print(json.dumps({'success': True, 'recordId': done['recordId'],
                      'deltaCount': len(deltas), 'firstEventSeconds': timing,
                      'reply': done['reply']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
