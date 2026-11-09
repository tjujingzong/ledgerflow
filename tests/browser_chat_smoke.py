"""Browser acceptance checks. --live uses the running server's configured API.

Requires Playwright + Chromium; start server.py before running this script.
"""
import argparse
import json
from pathlib import Path
import sys
import time

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:5002')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    artifacts = Path(__file__).parent / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    report_path = artifacts / ('browser-chat-live-report.json' if args.live else 'browser-chat-report.json')
    report = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={'width': 1440, 'height': 1080},
                                      permissions=['clipboard-read', 'clipboard-write'], reduced_motion='reduce')
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(args.base_url, wait_until='networkidle')
        page.click('[data-tab="chat"]')
        page.wait_for_function('chatState.sessionId !== null')
        # The browser transport must reconstruct UTF-8 and CRLF even one byte at a time.
        report['transport'] = page.evaluate(r"""async () => {
          const source=': heartbeat\r\n\r\nevent: delta\r\ndata: {"type":"delta","text":"账脉🙂"}\r\n\r\n';
          const bytes=new TextEncoder().encode(source), events=[];
          const stream=new ReadableStream({start(c){for(const byte of bytes)c.enqueue(new Uint8Array([byte]));c.close();}});
          await LedgerSSE.consume(stream.getReader(),e=>events.push(e));
          let rejected=false;
          const broken=new ReadableStream({start(c){c.enqueue(new TextEncoder().encode('data: {"type":"done"}'));c.close();}});
          try{await LedgerSSE.consume(broken.getReader(),()=>{});}catch(_){rejected=true;}
          return {text:events[0]?.text,count:events.length,incompleteRejected:rejected};
        }""")
        assert report['transport'] == {'text': '账脉🙂', 'count': 1, 'incompleteRejected': True}

        if args.live:
            page.evaluate("""() => {
              window.liveEvents=[];window.liveStarted=performance.now();
              const original=LedgerSSE.consume;
              LedgerSSE.consume=(reader,handle)=>original(reader,event=>{
                liveEvents.push({...event,receivedMs:performance.now()-liveStarted});handle(event);
              });
            }""")
            page.fill('#chatInput', '按对方单位汇总2026年9月的银行支出，按支出总额列出前三名，用 Markdown 表格呈现，并附流水编号。')
            started = time.monotonic()
            page.click('#sendChatBtn')
            page.wait_for_selector('.is-streaming .chat-feedback', timeout=2000)
            assert page.locator('#sendChatBtn').is_disabled()
            assert page.locator('#companySelect').is_disabled()
            page.screenshot(path=str(artifacts / 'chat-waiting.png'), full_page=True)
            page.wait_for_function('!chatState.busy', timeout=180000)
            events = page.evaluate('liveEvents')
            statuses = [event for event in events if event['type'] == 'status']
            deltas = [event for event in events if event['type'] == 'delta']
            done = next((event for event in events if event['type'] == 'done'), None)
            assert done and done['success'], done
            assert statuses[0]['receivedMs'] < 2000
            assert len(deltas) > 1
            assert page.locator('.chat-message.bot').last.locator('table').count() > 0
            assert '2,680.50' in done['reply'] or '2680.50' in done['reply']
            record = page.request.get(args.base_url + '/api/records/' + done['recordId'] + '?user_id=U001&company_id=C001').json()
            queries = [tool for tool in record['tools'] if tool['工具'] == 'analyze_finance']
            assert queries and queries[-1]['参数']['operation'] == 'group'
            assert queries[-1]['参数']['group_by'] == ['counterparty']
            result = queries[-1]['结果']
            assert result['rows'][0]['total'] == '2680.50' and len(result['rows']) == 3
            assert result['matchedCount'] == 8 and result['summary']['total'] == '7180.74'
            report['live'] = {'recordId': done['recordId'], 'deltaCount': len(deltas),
                              'firstStatusMs': round(statuses[0]['receivedMs']),
                              'firstTextMs': round(deltas[0]['receivedMs']),
                              'elapsedSeconds': round(time.monotonic() - started, 2),
                              'query': queries[-1]['参数'], 'rows': result['rows']}
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            page.screenshot(path=str(artifacts / 'chat-live-desktop.png'), full_page=True)
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            page.screenshot(path=str(artifacts / 'chat-live-mobile.png'), full_page=True)
            page.set_viewport_size({'width': 1440, 'height': 1080})
            page.locator('.trace-link').last.click()
            page.wait_for_selector('.trace-card[open] .trace-stages li')
            assert page.locator('.trace-card[open] .trace-tool pre').count() >= 2
            assert page.locator('.trace-card[open] .trace-assistant table').count() > 0
            page.screenshot(path=str(artifacts / 'chat-trace.png'), full_page=True)
            page.click('[data-tab="chat"]')

        sample = '# 查询结果\n\n**重点金额**：`2680.50` 元。\n\n| 流水 | 金额 |\n| --- | ---: |\n| T008 | 2680.50 |\n\n- 按银行支出统计\n- 保留并列记录\n\n> 来源：当前企业银行流水\n\n```python\nprint("账脉")\n```\n\n[查看来源](https://example.com)'
        page.evaluate('(text) => appendChat("bot",text)', sample)
        bubble = page.locator('.chat-message.bot .message-bubble').last
        for selector in ('h1', 'strong', 'table', 'ul', 'blockquote', 'pre code', '.copy-code'):
            assert bubble.locator(selector).count() > 0, selector
        assert bubble.locator('a').get_attribute('rel') == 'noopener noreferrer'
        bubble.locator('.copy-code').click()
        page.wait_for_function("[...document.querySelectorAll('.copy-code')].some(el=>el.textContent==='已复制')")
        assert page.evaluate('navigator.clipboard.readText()').replace('\r\n', '\n') == 'print("账脉")\n'
        report['sanitized'] = page.evaluate("""() => {
          const element=document.createElement('div');
          element.innerHTML=renderMarkdown('<script>window.pwned=1</script><img src=x onerror="window.pwned=1"><a href="javascript:alert(1)" onclick="alert(1)">bad</a><iframe src="https://example.com"></iframe><svg onload="alert(1)"></svg>');
          return !element.querySelector('script,img,iframe,svg,[onclick],[onerror],[onload],[href^="javascript:"]');
        }""")
        assert report['sanitized']
        page.screenshot(path=str(artifacts / 'markdown-desktop.png'), full_page=True)
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('#mobileMenuBtn').click()
        page.wait_for_function("document.body.classList.contains('nav-open')")
        page.click('[data-tab="transactions"]')
        assert not page.locator('body').evaluate("el=>el.classList.contains('nav-open')")
        page.locator('#mobileMenuBtn').click()
        page.click('[data-tab="chat"]')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.screenshot(path=str(artifacts / 'markdown-mobile.png'), full_page=True)
        assert not errors, errors
        report['pageErrors'] = errors
        browser.close()
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
