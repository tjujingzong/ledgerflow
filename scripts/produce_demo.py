"""Create a narrated, captioned 1080p MP4 from genuine browser/API operations.

Requires FFmpeg/FFprobe on PATH and requirements-video.txt. Intermediate media
stays in ignored tests/artifacts/video-production; no credentials enter outputs.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'deliverables'
WORK = ROOT / 'tests/artifacts/video-production'
STORY = OUT / 'narration.json'
FPS = 25
WIDTH, HEIGHT = 1920, 1080


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def probe(path):
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_format', '-show_streams', '-show_chapters', '-of', 'json', str(path)
    ]))


def duration(path):
    return float(probe(path)['format']['duration'])


def source_rows(locator):
    locator.evaluate("el=>el.scrollIntoView({block:'center'})")
    locator.evaluate(r"""el=>{
      const index=el.textContent.split('\n').findIndex(line=>line.includes('"rows"'));
      el.scrollTop=index*parseFloat(getComputedStyle(el).lineHeight)-18;
    }""")


async def voices():
    import edge_tts
    story = read(STORY)
    semaphore = asyncio.Semaphore(3)

    async def sentence(scene, index, text):
        file = WORK / 'voice' / f'{scene["id"]}-{index:02d}.mp3'
        file.parent.mkdir(parents=True, exist_ok=True)
        signature = hashlib.sha256((story['voice'] + story['rate'] + text).encode()).hexdigest()
        sidecar = file.with_suffix('.json')
        async with semaphore:
            if not file.exists() or not sidecar.exists() or read(sidecar).get('signature') != signature:
                for attempt in range(3):
                    try:
                        await edge_tts.Communicate(text, story['voice'], rate=story['rate']).save(str(file))
                        write(sidecar, {'signature': signature})
                        break
                    except Exception:
                        if attempt == 2:
                            raise
                        await asyncio.sleep(2 + attempt)
            seconds = duration(file)
            assert seconds > 0.5, f'Empty narration: {file.name}'
            print(f'VOICE {scene["id"]} / {index + 1}: {seconds:.2f}s', flush=True)
            return {'text': text, 'file': str(file.relative_to(ROOT)), 'duration': seconds}

    for scene in story['scenes']:
        scene['sentences'] = await asyncio.gather(*[
            sentence(scene, i, text) for i, text in enumerate(scene['lines'])
        ])
        # Short silence around each chapter, and a natural pause between sentences.
        scene['duration'] = math.ceil((0.65 + sum(s['duration'] + 0.28 for s in scene['sentences']) + 0.4) * FPS) / FPS
        print(f'CHAPTER {scene["id"]}: {scene["duration"]:.2f}s', flush=True)
    total = sum(s['duration'] for s in story['scenes'])
    assert total < 300, f'Narration exceeds the competition limit: {total:.1f}s'
    story['duration'] = round(total, 2)
    write(WORK / 'voice-timing.json', story)
    print(f'Narration ready: {total:.2f}s', flush=True)


def record():
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server, WSGIRequestHandler
    from src.config.settings import get_config
    from src.data.database import Database
    import server

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args):
            pass

    cfg = get_config()
    assert cfg.model.api_key, 'Configure the real LLM API in .env before recording.'
    report = {'realModel': True, 'isolatedDatabase': True, 'shots': {}, 'turns': [], 'assertions': {}}
    with TemporaryDirectory(prefix='ledgerflow-narrated-') as folder:
        cfg.database.path = str(Path(folder) / 'demo.db')
        app = server.create_app(cfg)
        http = make_server('127.0.0.1', 5004, app, threaded=True, request_handler=Quiet)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        base = 'http://127.0.0.1:5004'
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                context = browser.new_context(
                    viewport={'width': 1600, 'height': 780},
                    record_video_dir=str(WORK / 'raw'),
                    record_video_size={'width': 1600, 'height': 780},
                    reduced_motion='reduce',
                )
                page = context.new_page()
                began = time.monotonic()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base, wait_until='networkidle')
                page.wait_for_function("document.querySelector('#invoiceTotal').innerText.includes('9,622.06')")
                # Recording-only pointer. It changes neither product state nor results.
                page.evaluate("""() => {
                  const cursor = document.createElement('div'); cursor.id='recordingPointer';
                  cursor.style.cssText='position:fixed;z-index:2147483647;width:20px;height:20px;border:2px solid #bd6749;border-radius:50%;pointer-events:none;transform:translate(-50%,-50%);box-shadow:0 0 0 4px #bd67491a;left:-50px;top:-50px';
                  document.body.append(cursor);
                  document.addEventListener('mousemove',e=>{cursor.style.left=e.clientX+'px';cursor.style.top=e.clientY+'px'});
                  document.addEventListener('pointerdown',()=>cursor.style.background='#bd674933');
                  document.addEventListener('pointerup',()=>cursor.style.background='transparent');
                  window.demoEvents=[];
                  const consume=LedgerSSE.consume;
                  LedgerSSE.consume=(reader,handle)=>consume(reader,event=>{demoEvents.push(event);handle(event)});
                }""")

                def at():
                    return round(time.monotonic() - began, 3)

                def hold(name, action=None, seconds=3.5):
                    start = at()
                    if action:
                        action()
                    page.wait_for_timeout(seconds * 1000)
                    report['shots'][name] = {'start': start, 'end': at()}
                    page.screenshot(path=str(WORK / f'{name}.png'))
                    print(f'SHOT {name}', flush=True)
                    write(WORK / 'recording-progress.json', report)

                def click(selector):
                    locator = page.locator(selector)
                    locator.scroll_into_view_if_needed()
                    box = locator.bounding_box()
                    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2, steps=16)
                    page.wait_for_timeout(250)
                    locator.click()

                def nav(tab):
                    click(f'[data-tab="{tab}"]')
                    page.wait_for_timeout(600)

                def send(text, prefix, keep_input=True):
                    page.evaluate('demoEvents=[]')
                    start = at()
                    click('#chatInput')
                    page.locator('#chatInput').press_sequentially(text, delay=42)
                    page.wait_for_timeout(500)
                    click('#sendChatBtn')
                    page.wait_for_timeout(2200)
                    if keep_input:
                        report['shots'][prefix + '_input'] = {'start': start, 'end': at()}
                    page.wait_for_function('!chatState.busy', timeout=240000)
                    done = page.evaluate("demoEvents.find(e=>e.type==='done')")
                    assert done and done['success'], f'Model request did not complete: {prefix}'
                    events = page.evaluate('demoEvents')
                    assert sum(event['type'] == 'delta' for event in events) > 1
                    record_data = page.request.get(base + '/api/records/' + done['recordId'] + '?user_id=U001&company_id=C001').json()
                    report['turns'].append({'request': text, 'response': done, 'record': record_data})
                    hold(prefix + '_result', seconds=4.5)
                    # Include the end of the genuine streamed answer before the
                    # settled result, instead of cutting away all SSE deltas.
                    result_shot = report['shots'][prefix + '_result']
                    result_shot['start'] = max(0, result_shot['start'] - 2)
                    return done

                hold('overview', seconds=4.5)
                nav('chat')
                maximum = send('2026年9月哪笔银行支出最大？给出编号、金额和依据。', 'query')
                assert 'T008' in maximum['reply'] and '2680' in maximum['reply'].replace(',', '')
                report['assertions']['maximum'] = 'T008 / 2680.50'
                nav('transactions')
                page.select_option('#transactionFilter', 'expense')
                bank = page.locator('#transactionTable tbody tr').filter(has_text='T008')
                bank.wait_for(state='visible')
                assert bank.count() == 1 and '2680.50' in bank.inner_text().replace(',', '')
                hold('bank', lambda: bank.hover(), seconds=4.5)

                nav('chat')
                review = send('核验本期发票用途，保留所有未完成项，稍后优先处理 F009。', 'review')
                assert review['progress']['priorityInvoiceId'] == 'F009'
                assert len(review['progress']['pendingInvoices']) == 5
                missing = send('先给这张补用途。', 'missing', keep_input=False)
                assert missing['outcome']['status'] == 'waiting_input'
                send('用途填写：车间生产设备维修。', 'purpose')
                revised = send('刚才的用途更正为：九月车间生产设备维修配件。', 'revise', keep_input=False)
                assert revised['outcome']['preview']['change']['after'] == '九月车间生产设备维修配件'
                with closing(Database(cfg)) as db:
                    assert not db.get_invoice('C001', 'F009').purpose
                report['assertions']['previewDoesNotWrite'] = True

                remembered = send('本轮只新增一条长期回复偏好：查询结果先给金额，再列凭证编号。请保存到长期记忆，新对话也保留。不要修改或确认发票。', 'remember', keep_input=False)
                if not remembered['outcome']['savedMemories']:
                    remembered = send('我现在只要求保存长期偏好，不处理发票。请记住：查询结果先给金额，再列凭证编号。', 'remember', keep_input=False)
                assert remembered['outcome']['savedMemories']
                def new_chat():
                    old = page.evaluate('chatState.sessionId')
                    page.once('dialog', lambda dialog: dialog.accept())
                    click('#clearChatBtn')
                    page.wait_for_function('(old)=>chatState.sessionId!==old', arg=old)
                hold('new_chat', new_chat)
                resumed = send('继续上次未完成的任务，请先展示当前预览。', 'resume', keep_input=False)
                assert resumed['outcome']['status'] == 'waiting_confirmation'
                assert resumed['outcome']['preview']['change']['after'] == '九月车间生产设备维修配件'
                with closing(Database(cfg)) as db:
                    assert not db.get_invoice('C001', 'F009').purpose
                report['assertions']['resumeRequiresConfirmation'] = True

                start = at()
                click('#taskProgress [data-task-action="confirm"]')
                page.wait_for_function('!chatState.busy', timeout=30000)
                report['shots']['confirm'] = {'start': start, 'end': at() + 2}
                page.wait_for_timeout(2000)
                with closing(Database(cfg)) as db:
                    assert db.get_invoice('C001', 'F009').purpose == '九月车间生产设备维修配件'
                report['assertions']['savedReadBack'] = True
                assert '待办 4 项' in page.locator('#taskProgress').inner_text() or '剩余' in page.locator('#taskProgress').inner_text()
                hold('saved')
                nav('invoicing')
                page.uncheck('#onlyMissingPurpose')
                page.wait_for_function("document.querySelector('#invoiceTable tbody').innerText.includes('九月车间生产设备维修配件')")
                row = page.locator('#invoiceTable tbody tr').filter(has_text='F009')
                hold('invoice', lambda: row.hover(), seconds=4.5)

                nav('rules')
                page.wait_for_selector('.rule-card')
                hold('rules')
                edit = '[data-rule-edit="R002"][data-rule-version="2.0"]'
                click(edit)
                page.fill('#ruleVersion', '2.1')
                page.fill('#ruleEffectiveDate', '2026-10-01')
                original_content = page.input_value('#ruleContent')
                page.fill('#ruleContent', original_content + '\n版本说明：沿用用途填写要求，保留更新记录。')
                hold('rule_edit', seconds=4.5)
                click('#ruleForm button[type="submit"]')
                page.wait_for_function("!document.querySelector('#ruleModal').open")
                page.wait_for_selector('[data-rule-edit="R002"][data-rule-version="2.1"]')
                hold('rule_updated')
                toggle = '[data-rule-toggle="R002"][data-rule-version="2.1"]'
                start = at()
                page.once('dialog', lambda dialog: dialog.accept())
                click(toggle)
                page.wait_for_selector(toggle + '[data-rule-enabled="false"]')
                page.wait_for_timeout(2500)
                page.once('dialog', lambda dialog: dialog.accept())
                click(toggle)
                page.wait_for_selector(toggle + '[data-rule-enabled="true"]')
                page.wait_for_timeout(2000)
                report['shots']['rule_toggle'] = {'start': start, 'end': at()}
                page.select_option('#companySelect', 'C002')
                page.wait_for_function("document.querySelector('#rulesGrid').innerText.includes('乙企业发票用途规则')")
                hold('company_rule')
                page.select_option('#companySelect', 'C001')
                page.wait_for_timeout(700)
                report['assertions']['ruleVersionAndToggle'] = True

                nav('memories')
                page.wait_for_selector('[data-edit-memory]')
                hold('memory')
                page.locator('[data-edit-memory]').first.click()
                page.fill('#memoryContent', '查询结果先给凭证编号，再给金额、结论与依据。')
                hold('memory_edit')
                click('#saveMemoryBtn')
                page.wait_for_function("!document.querySelector('#addMemoryModal').open")
                page.wait_for_function("document.querySelector('#memoriesList').innerText.includes('先给凭证编号')")
                hold('memory_saved')
                report['assertions']['memoryCorrection'] = True

                nav('logs')
                page.wait_for_selector('.trace-card')
                cards = page.locator('.trace-card')
                exact_tool = page.locator('.trace-event-head strong').filter(has_text=re.compile(r'^analyze_finance$'))
                target = next(cards.nth(i) for i in range(cards.count()) if cards.nth(i).locator('.trace-tool').filter(has=exact_tool).count())
                target.locator('summary').first.click()
                hold('trace_stages', lambda: target.locator('.trace-stages').scroll_into_view_if_needed(), seconds=4.5)
                first_input = target.locator('.input-snapshot').first
                first_input.locator('summary').click()
                hold('trace_inputs', lambda: first_input.scroll_into_view_if_needed(), seconds=4.5)
                first_input.locator('summary').click()
                tool = target.locator('.trace-tool').filter(has=exact_tool).first
                hold('trace_parameters', lambda: tool.evaluate("el=>el.scrollIntoView({block:'start'})"), seconds=4.5)
                hold('trace_result', lambda: source_rows(tool.locator('pre').nth(1)), seconds=4.5)
                report['assertions']['fullEvidenceVisible'] = True
                report['assertions']['toolParametersAndSourceRowVisible'] = True

                assert not errors, errors
                report.update(passed=True, javascriptErrors=errors, rawSeconds=at())
                video = page.video
                context.close()
                video.save_as(str(WORK / 'browser.webm'))
                browser.close()
        finally:
            http.shutdown()
    report['rawVideo'] = probe(WORK / 'browser.webm')['format']['duration']
    # Playwright may start its first frame slightly after new_page returns.
    report['timeOffset'] = max(0, report['rawSeconds'] - float(report['rawVideo']))
    write(WORK / 'recording.json', report)
    print(f'Real API recording passed: {len(report["turns"])} turns', flush=True)


def evidence_pickup():
    """An optional genuine API pickup for closer tool evidence, without rerunning all scenes."""
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server, WSGIRequestHandler
    from src.config.settings import get_config
    import server

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args):
            pass

    report = read(WORK / 'recording.json')
    cfg = get_config()
    with TemporaryDirectory(prefix='ledgerflow-evidence-') as folder:
        cfg.database.path = str(Path(folder) / 'evidence.db')
        http = make_server('127.0.0.1', 5004, server.create_app(cfg), threaded=True, request_handler=Quiet)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                context = browser.new_context(viewport={'width':1600,'height':780},
                    record_video_dir=str(WORK/'pickup-raw'), record_video_size={'width':1600,'height':780}, reduced_motion='reduce')
                page = context.new_page()
                began = time.monotonic()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto('http://127.0.0.1:5004/', wait_until='networkidle')
                page.evaluate("""() => {
                    window.demoEvents=[];const consume=LedgerSSE.consume;
                    LedgerSSE.consume=(reader,handle)=>consume(reader,e=>{demoEvents.push(e);handle(e)});
                }""")
                page.click('[data-tab="chat"]')
                request = '2026年9月哪笔银行支出最大？给出编号、金额和依据。'
                page.fill('#chatInput', request)
                page.click('#sendChatBtn')
                page.wait_for_function('!chatState.busy', timeout=240000)
                done = page.evaluate("demoEvents.find(e=>e.type==='done')")
                assert done and done['success'] and 'T008' in done['reply']
                record_data = page.request.get('http://127.0.0.1:5004/api/records/' + done['recordId'] + '?user_id=U001&company_id=C001').json()
                report['turns'] = [t for t in report['turns'] if not t.get('evidencePickup')]
                report['turns'].append({'request':request,'response':done,'record':record_data,'evidencePickup':True})
                page.click('[data-tab="logs"]')
                page.wait_for_selector('.trace-card')
                card = page.locator('.trace-card').first
                card.locator('summary').first.click()

                def shot(name, action, seconds=4):
                    action()
                    page.wait_for_timeout(400)
                    start = time.monotonic()-began
                    page.wait_for_timeout(seconds*1000)
                    report['shots'][name]={'start':start,'end':time.monotonic()-began,'source':'evidence.webm'}
                    page.screenshot(path=str(WORK/f'{name}.png'))
                    print('PICKUP '+name,flush=True)

                shot('trace_stages', lambda: card.locator('.trace-stages').evaluate("el=>el.scrollIntoView({block:'center'})"))
                model_input=card.locator('.input-snapshot').first
                model_input.locator('summary').click()
                shot('trace_inputs', lambda: model_input.evaluate("el=>el.scrollIntoView({block:'center'})"))
                model_input.locator('summary').click()
                exact = page.locator('.trace-event-head strong').filter(has_text=re.compile(r'^analyze_finance$'))
                tool = card.locator('.trace-tool').filter(has=exact)
                assert tool.count()==1
                shot('trace_parameters', lambda: tool.evaluate("el=>el.scrollIntoView({block:'start'})"), seconds=4.5)
                results = tool.locator('pre').nth(1)
                assert '2680.50' in results.inner_text() and 'T008' in results.inner_text()
                shot('trace_result', lambda: source_rows(results), seconds=4.5)
                report['assertions']['toolParametersAndSourceRowVisible']=True
                assert not errors
                video=page.video
                context.close()
                video.save_as(str(WORK/'evidence.webm'))
                browser.close()
        finally:
            http.shutdown()
    write(WORK/'recording.json', report)


def timestamp(seconds, ass=False):
    units = round(seconds * (100 if ass else 1000))
    factor = 100 if ass else 1000
    hours, units = divmod(units, 3600 * factor)
    minutes, units = divmod(units, 60 * factor)
    sec, sub = divmod(units, factor)
    if ass:
        return f'{hours}:{minutes:02d}:{sec:02d}.{sub:02d}'
    return f'{hours:02d}:{minutes:02d}:{sec:02d},{sub:03d}'


def wrap_text(text, max_chars=34):
    if len(text) <= max_chars:
        return text
    middle = len(text) / 2
    choices = [i + 1 for i, char in enumerate(text) if char in '，、；：' and 8 <= i < len(text) - 8]
    index = min(choices, key=lambda i: abs(i - middle)) if choices else math.ceil(middle)
    return text[:index] + '\n' + text[index:]


def subtitles(story):
    events = []
    offset = 0
    for scene in story['scenes']:
        at = offset + 0.65
        for sentence in scene['sentences']:
            events.append({'start': at, 'end': at + sentence['duration'], 'text': wrap_text(sentence['text'])})
            at += sentence['duration'] + 0.28
        scene['start'] = offset
        offset += scene['duration']
    srt = '\n\n'.join(f'{i+1}\n{timestamp(e["start"])} --> {timestamp(e["end"])}\n{e["text"]}' for i, e in enumerate(events)) + '\n'
    (OUT / 'LedgerFlow-demo.srt').write_text(srt, encoding='utf-8-sig')
    header = '''[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,34,&H00252B27,&H000000FF,&H00F6F5F1,&H00F6F5F1,0,0,0,0,100,100,0,0,1,0,0,2,90,90,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    body = []
    for event in events:
        text = event['text'].replace('\n', r'\N')
        body.append(f'Dialogue: 0,{timestamp(event["start"],True)},{timestamp(event["end"],True)},Default,,0,0,0,,{text}')
    (WORK / 'captions.ass').write_text(header + '\n'.join(body) + '\n', encoding='utf-8-sig')
    write(WORK / 'subtitles.json', events)


def cards(story):
    from PIL import Image, ImageDraw, ImageFont
    regular = 'C:/Windows/Fonts/msyh.ttc'
    bold = 'C:/Windows/Fonts/msyhbd.ttc'
    latin = 'C:/Windows/Fonts/segoeuib.ttf'
    def font(size, strong=False):
        return ImageFont.truetype(bold if strong else regular, size)
    for index, scene in enumerate(story['scenes']):
        canvas = Image.new('RGB', (WIDTH, HEIGHT), '#f6f5f1')
        draw = ImageDraw.Draw(canvas)
        draw.line((48, 69, 1872, 69), fill='#d8dcd5', width=1)
        draw.text((48, 16), '账脉', font=font(30, True), fill='#252b27')
        draw.text((132, 20), 'LedgerFlow', font=ImageFont.truetype(latin, 26), fill='#59635c')
        draw.text((1838, 22), f'{index:02d}', font=ImageFont.truetype(latin, 23), fill='#a25c42')
        if 'kind' not in scene:
            draw.text((390, 22), scene['title'], font=font(25), fill='#3a453d')
            draw.rounded_rectangle((43, 77, 1877, 976), radius=12, fill='#e0e3dd')
        elif scene['kind'] == 'intro':
            draw.text((128, 190), '财税 Agent Harness', font=font(30), fill='#a25c42')
            draw.text((122, 258), '让财税任务', font=font(94, True), fill='#252b27')
            draw.text((122, 386), '有始有终。', font=font(94, True), fill='#252b27')
            draw.text((128, 550), '查询明细 / 补充资料 / 确认保存 / 回读核验', font=font(32), fill='#59635c')
            draw.line((128, 650, 1792, 650), fill='#d8dcd5', width=2)
            for i, (number, title) in enumerate([('01', '真实模型接口'), ('02', '独立临时账套'), ('03', '完整执行凭据')]):
                x = 128 + i * 555
                draw.text((x, 705), number, font=ImageFont.truetype(latin, 30), fill='#a25c42')
                draw.text((x, 760), title, font=font(32, True), fill='#3a453d')
        else:
            draw.text((128, 176), '每一步都有状态', font=font(72, True), fill='#252b27')
            draw.text((128, 280), '每一次完成都有凭据', font=font(72, True), fill='#252b27')
            features = [('统一任务流程', '规划 → 执行 → 核验'), ('分层上下文', '进度 / 偏好 / 规则 / 企业'), ('可核对的保存', '预览 / 确认 / 事务 / 回读')]
            for i, (title, description) in enumerate(features):
                y = 460 + i * 113
                draw.line((128, y, 1792, y), fill='#d8dcd5', width=1)
                draw.text((128, y + 25), title, font=font(30, True), fill='#3a453d')
                draw.text((640, y + 28), description, font=font(28), fill='#59635c')
            draw.text((128, 846), '账脉 LedgerFlow · 赛题二演示', font=font(25), fill='#a25c42')
        canvas.save(WORK / f'{scene["id"]}-frame.png')


def render():
    story = read(WORK / 'voice-timing.json')
    recording = read(WORK / 'recording.json')
    assert recording['passed']
    subtitles(story)
    cards(story)
    clips = WORK / 'clips'
    clips.mkdir(exist_ok=True)
    for scene in story['scenes']:
        dest = clips / f'{scene["id"]}.mp4'
        inputs = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y']
        filters = []
        length = scene['duration']
        if 'kind' in scene:
            inputs += ['-loop', '1', '-framerate', str(FPS), '-i', str(WORK / f'{scene["id"]}-frame.png')]
            filters.append('[0:v]format=yuv420p[v]')
            next_input = 1
        else:
            shots = scene['shots']
            frames = round(length * FPS)
            if scene.get('shotLineGroups'):
                weights = [sum(scene['sentences'][i]['duration'] + 0.28 for i in group) for group in scene['shotLineGroups']]
                weights[0] += 0.65
                weights[-1] += 0.4
            else:
                weights = scene.get('shotWeights', [1] * len(shots))
            assert len(weights) == len(shots) and all(w > 0 for w in weights)
            allocations = [int(frames * w / sum(weights)) for w in weights]
            allocations[-1] += frames - sum(allocations)
            for index, (name, frame_count) in enumerate(zip(shots, allocations)):
                shot = recording['shots'][name]
                start = max(0, shot['start'] - (0 if shot.get('source') else recording.get('timeOffset', 0)))
                raw_length = shot['end'] - shot['start']
                allotted = frame_count / FPS
                speed = max(1, raw_length / allotted)
                inputs += ['-ss', f'{start:.3f}', '-t', f'{raw_length:.3f}', '-i', str(WORK / shot.get('source', 'browser.webm'))]
                filters.append(f'[{index}:v]setpts=(PTS-STARTPTS)/{speed:.6f},fps={FPS},tpad=stop_mode=clone:stop_duration={allotted:.3f},trim=duration={allotted:.3f},setpts=PTS-STARTPTS[s{index}]')
            labels = ''.join(f'[s{i}]' for i in range(len(shots)))
            filters.append(f'{labels}concat=n={len(shots)}:v=1:a=0,scale=1824:890:flags=lanczos[screen]')
            frame_index = len(shots)
            inputs += ['-loop', '1', '-framerate', str(FPS), '-i', str(WORK / f'{scene["id"]}-frame.png')]
            filters.append(f'[{frame_index}:v][screen]overlay=48:82:shortest=1,format=yuv420p[v]')
            next_input = frame_index + 1
        delay = 0.65
        for i, sentence in enumerate(scene['sentences']):
            inputs += ['-i', str(ROOT / sentence['file'])]
            ms = round(delay * 1000)
            filters.append(f'[{next_input+i}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[a{i}]')
            delay += sentence['duration'] + 0.28
        audio_labels = ''.join(f'[a{i}]' for i in range(len(scene['sentences'])))
        filters.append(f'{audio_labels}amix=inputs={len(scene["sentences"])}:normalize=0,apad,atrim=duration={length:.3f}[a]')
        filter_file = WORK / 'current-filter.txt'
        filter_file.write_text(';\n'.join(filters), encoding='utf-8')
        run(inputs + ['-/filter_complex', filter_file, '-map', '[v]', '-map', '[a]',
            '-t', f'{length:.3f}', '-r', str(FPS), '-c:v', 'libx264', '-crf', '19',
            '-preset', 'fast', '-threads', '4', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', dest])
        print(f'RENDER {scene["id"]}: {length:.2f}s', flush=True)
    concat_file = clips / 'concat.txt'
    concat_file.write_text('\n'.join("file '" + scene['id'] + ".mp4'" for scene in story['scenes']), encoding='utf-8')
    run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', concat_file,
         '-c', 'copy', '-movflags', '+faststart', WORK / 'assembled.mp4'])
    # Chapter metadata is useful in desktop players; subtitles are burned in and
    # also included as a selectable Chinese track for accessible playback.
    metadata = [';FFMETADATA1', 'title=账脉 LedgerFlow · 财税任务闭环演示', 'artist=LedgerFlow',
                'comment=Real browser and LLM API recording; idle time removed; synthesized Chinese narration.']
    for scene in story['scenes']:
        metadata += ['[CHAPTER]', 'TIMEBASE=1/1000', f'START={round(scene["start"]*1000)}',
                     f'END={round((scene["start"]+scene["duration"])*1000)}', f'title={scene["title"]}']
    (WORK / 'chapters.txt').write_text('\n'.join(metadata) + '\n', encoding='utf-8')
    # A second audio pass normalizes speech to a consistent perceived loudness.
    stats = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(WORK / 'assembled.mp4'),
                            '-af', 'loudnorm=I=-16:TP=-1.5:LRA=7:print_format=json',
                            '-f', 'null', '-'], capture_output=True, text=True, encoding='utf-8', errors='replace', check=True).stderr
    measured = json.loads(stats[stats.rfind('{'):stats.rfind('}')+1])
    loudness = ('loudnorm=I=-16:TP=-1.5:LRA=7:linear=true:'
                f'measured_I={measured["input_i"]}:measured_TP={measured["input_tp"]}:'
                f'measured_LRA={measured["input_lra"]}:measured_thresh={measured["input_thresh"]}:'
                f'offset={measured["target_offset"]}')
    run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', 'assembled.mp4',
         '-i', '../../..' + '/deliverables/LedgerFlow-demo.srt', '-i', 'chapters.txt',
         '-map', '0:v:0', '-map', '0:a:0', '-map', '1:0', '-map_metadata', '2', '-map_chapters', '2',
         '-vf', 'ass=captions.ass', '-af', loudness, '-c:v', 'libx264', '-preset', 'fast',
         '-crf', '19', '-threads', '4', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
         '-ar', '48000', '-c:s', 'mov_text', '-metadata:s:s:0', 'language=zho',
         '-metadata:s:s:0', 'title=中文解说字幕', '-metadata:s:a:0', 'language=zho',
         '-disposition:s:0', '0',
         '-movflags', '+faststart', str(OUT / 'LedgerFlow-demo.mp4')], cwd=WORK)
    write(WORK / 'edit-timeline.json', story)
    print('MP4 export complete', flush=True)


def browser_playback(file, story):
    from flask import Flask, send_file
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server, WSGIRequestHandler

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args):
            pass

    app = Flask('ledgerflow-video-check')
    app.add_url_rule('/demo.mp4', endpoint='media', view_func=lambda: send_file(file, conditional=True))
    app.add_url_rule('/', endpoint='player', view_func=lambda: '<video id="demo" controls preload="auto" src="/demo.mp4" style="width:100%"></video>')
    http = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
            page = browser.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'http://127.0.0.1:{http.server_port}/')
            page.wait_for_function('document.querySelector("video").readyState>=3')
            for scene in story['scenes']:
                page.evaluate('''async at => {
                    const v=document.querySelector('video');
                    await new Promise((resolve,reject)=>{
                      const timer=setTimeout(()=>reject(Error('Seek timed out')),15000);
                      v.addEventListener('seeked',()=>{clearTimeout(timer);resolve()}, {once:true});
                      v.currentTime=at;
                    });
                    if(v.error)throw Error(v.error.message);
                }''', scene['start']+2)
            audio_rms = page.evaluate('''async () => {
                const video=document.querySelector('video');video.currentTime=2;
                const ctx=new AudioContext();
                const source=ctx.createMediaElementSource(video),analyser=ctx.createAnalyser();
                source.connect(analyser);analyser.connect(ctx.destination);
                await ctx.resume();await video.play();
                const data=new Float32Array(analyser.fftSize);let peakRms=0;
                for(let i=0;i<20;i++){
                  await new Promise(resolve=>setTimeout(resolve,50));
                  analyser.getFloatTimeDomainData(data);
                  peakRms=Math.max(peakRms,Math.sqrt(data.reduce((s,v)=>s+v*v,0)/data.length));
                }
                video.pause();await ctx.close();return peakRms;
            }''')
            assert audio_rms > 0.005 and not errors
            browser.close()
    finally:
        http.shutdown()
    return {'passed':True,'chapterSeeks':len(story['scenes']),'decodedAudioRms':round(audio_rms,4),'javascriptErrors':errors}


def verify():
    file = OUT / 'LedgerFlow-demo.mp4'
    info = probe(file)
    story = read(WORK / 'edit-timeline.json')
    recording = read(WORK / 'recording.json')
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    audio = next(s for s in info['streams'] if s['codec_type'] == 'audio')
    subtitle = next(s for s in info['streams'] if s['codec_type'] == 'subtitle')
    assert video['codec_name'] == 'h264' and video['width'] == WIDTH and video['height'] == HEIGHT
    assert audio['codec_name'] == 'aac' and subtitle['codec_name'] == 'mov_text'
    seconds = float(info['format']['duration'])
    assert 120 < seconds < 300 and abs(seconds - story['duration']) < 1
    assert abs(float(video['duration']) - float(audio['duration'])) < 0.3
    assert len(info['chapters']) == len(story['scenes'])
    cues = read(WORK / 'subtitles.json')
    assert len(cues) == sum(len(s['lines']) for s in story['scenes'])
    assert all(0 <= cue['start'] < cue['end'] <= seconds for cue in cues)
    assert all(left['end'] <= right['start'] for left, right in zip(cues, cues[1:]))
    # Decode all frames/samples; detect accidentally silent output independently.
    run(['ffmpeg', '-v', 'error', '-i', file, '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'])
    volume = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(file), '-af', 'volumedetect',
                             '-vn', '-sn', '-f', 'null', '-'], capture_output=True, text=True, encoding='utf-8', errors='replace', check=True).stderr
    mean = float(re.search(r'mean_volume: ([-\d.]+) dB', volume).group(1))
    peak = float(re.search(r'max_volume: ([-\d.]+) dB', volume).group(1))
    assert -35 < mean < -10 and -7 < peak < 0
    raw = file.read_bytes()
    assert raw.find(b'moov') < raw.find(b'mdat'), 'Fast-start metadata missing'
    from src.config.settings import get_config
    secret = get_config().model.api_key
    assert not secret or secret.encode() not in raw
    playback = browser_playback(file, story)
    # One preview frame per chapter for human visual inspection.
    from PIL import Image, ImageDraw, ImageFont
    tiles = []
    for index, scene in enumerate(story['scenes']):
        frame = WORK / f'final-{scene["id"]}.jpg'
        at = scene['start'] + min(4, scene['duration'] / 2)
        run(['ffmpeg', '-v', 'error', '-y', '-ss', str(at), '-i', file,
             '-frames:v', '1', '-q:v', '2', frame])
        image = Image.open(frame).convert('RGB')
        image.thumbnail((640, 360))
        tile = Image.new('RGB', (640, 390), '#f6f5f1')
        tile.paste(image, (0, 30))
        ImageDraw.Draw(tile).text((12, 3), f'{index:02d} / {scene["id"]} / {at:.1f}s',
                                  font=ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf', 18), fill='#252b27')
        tiles.append(tile)
    for page in range(math.ceil(len(tiles) / 6)):
        sheet = Image.new('RGB', (1920, 780), 'white')
        for index, tile in enumerate(tiles[page*6:(page+1)*6]):
            sheet.paste(tile, ((index % 3)*640, (index // 3)*390))
        sheet.save(WORK / f'final-contact-{page+1}.jpg')
    report = {'passed': True, 'file': file.name, 'seconds': seconds, 'bytes': file.stat().st_size,
              'sha256': hashlib.sha256(raw).hexdigest(), 'resolution': '1920x1080', 'fps': FPS,
              'videoCodec': video['codec_name'], 'audioCodec': audio['codec_name'],
              'narration': 'zh-CN-YunxiNeural (synthetic)', 'subtitles': 'burned-in + Chinese selectable track + SRT',
              'chapters': len(story['scenes']), 'meanVolumeDb': mean, 'peakVolumeDb': peak,
              'fullDecode': 'passed', 'credentialScan': 'passed',
              'browserPlayback': playback,
              'realModel': recording['realModel'], 'isolatedDatabase': recording['isolatedDatabase'],
              'realApiTurns': len(recording['turns']), 'businessAssertions': recording['assertions'],
              'javascriptErrors': recording['javascriptErrors']}
    write(OUT / 'video-verification.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    OUT.mkdir(exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['voice', 'record', 'evidence', 'render', 'verify', 'all'])
    stage = parser.parse_args().stage
    if stage in ['voice', 'all']:
        asyncio.run(voices())
    if stage in ['record', 'all']:
        record()
    if stage == 'evidence':
        evidence_pickup()
    if stage in ['render', 'all']:
        render()
    if stage in ['verify', 'all']:
        verify()


if __name__ == '__main__':
    main()
