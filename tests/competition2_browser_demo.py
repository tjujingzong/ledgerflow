"""Record a genuine browser/model walkthrough in a disposable ledger, under 5 min."""
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server,WSGIRequestHandler
from src.config.settings import get_config
from src.data.database import Database
import server

ROOT=Path(__file__).resolve().parents[1]


class QuietHandler(WSGIRequestHandler):
    def log_request(self,*args):return


def main():
    cfg=get_config()
    output=ROOT/'deliverables';output.mkdir(exist_ok=True)
    artifacts=ROOT/'tests/artifacts'
    report={'realModel':True,'isolatedDatabase':True,'scenes':[]}
    with TemporaryDirectory(prefix='ledgerflow-browser-demo-') as directory:
        cfg.database.path=str(Path(directory)/'demo.db')
        app=server.create_app(cfg)
        http=make_server('127.0.0.1',5003,app,threaded=True,request_handler=QuietHandler)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        began=time.monotonic()
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch()
                context=browser.new_context(viewport={'width':1440,'height':1000},
                    record_video_dir=str(Path(directory)/'video'),record_video_size={'width':1440,'height':1000},
                    reduced_motion='reduce')
                page=context.new_page();errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto('http://127.0.0.1:5003/',wait_until='networkidle')
                page.evaluate("""() => {
                    const c=document.createElement('div');c.id='demoCaption';
                    c.style.cssText='position:fixed;bottom:18px;left:20px;z-index:9999;max-width:440px;padding:12px 18px;background:#252b27;color:#fafaf7;border-left:3px solid #bd6749;border-radius:3px;font:14px/1.7 system-ui;box-shadow:0 3px 12px #0002;pointer-events:none';
                    document.body.append(c);
                    window.demoEvents=[];const consume=LedgerSSE.consume;
                    LedgerSSE.consume=(reader,handle)=>consume(reader,e=>{demoEvents.push(e);handle(e);});
                }""")

                def scene(title):
                    page.locator('#demoCaption').evaluate('(el,text)=>el.textContent=text',title)
                    report['scenes'].append({'title':title,'atSeconds':round(time.monotonic()-began,2)})
                    print(title,flush=True)

                def send(text):
                    page.evaluate('demoEvents=[]')
                    page.fill('#chatInput',text);page.click('#sendChatBtn')
                    page.wait_for_function('!chatState.busy',timeout=180000)
                    done=page.evaluate("demoEvents.find(e=>e.type==='done')")
                    if done:
                        record=page.request.get('http://127.0.0.1:5003/api/records/'+done['recordId']+'?user_id=U001&company_id=C001').json()
                        report.setdefault('turns',[]).append({'request':text,'response':done,'record':record})
                        (artifacts/'browser-demo-progress.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    if done and not done['success']:
                        record=page.request.get('http://127.0.0.1:5003/api/records/'+done['recordId']+'?user_id=U001&company_id=C001').json()
                        (artifacts/'browser-demo-failure.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
                    assert done and done['success'],done
                    print('RESULT '+done['outcome']['status']+' '+str(done.get('progress',{}).get('missing') if done.get('progress') else ''),flush=True)
                    assert sum(e['type']=='delta' for e in page.evaluate('demoEvents'))>1
                    return done

                def new_chat():
                    page.once('dialog',lambda d:d.accept())
                    old=page.evaluate('chatState.sessionId')
                    page.click('#clearChatBtn')
                    page.wait_for_function('(old)=>chatState.sessionId!==old',arg=old)

                scene('01 / 当前账套 · 金额、用途缺口与适用规则')
                assert '9,622.06' in page.locator('#invoiceTotal').inner_text()
                page.wait_for_timeout(1600)
                page.click('[data-tab="chat"]')
                scene('02 / 真实 LLM 规划 · 通用查询计算最大开销 · SSE 增量输出')
                maximum=send('本期哪笔银行支出最大？给出编号、金额和依据。')
                assert 'T008' in maximum['reply']
                scene('03 / 多轮核验 · 保存待办与 F009 优先级')
                review=send('核验本期发票用途，保留所有未完成项，稍后优先处理 F009。')
                assert review['progress']['priorityInvoiceId']=='F009'
                missing=send('先给这张补用途。')
                assert missing['outcome']['status']=='waiting_input'
                scene('04 / 追问、补充与更正 · 修改之前始终先预览')
                send('用途填写：年度员工培训服务。')
                revised=send('刚才的内容更正为：九月员工岗位培训服务。')
                assert revised['outcome']['preview']['change']['after']=='九月员工岗位培训服务'
                page.screenshot(path=str(artifacts/'final-task-preview-desktop.png'),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                page.screenshot(path=str(artifacts/'final-task-preview-mobile.png'),full_page=True)
                page.set_viewport_size({'width':1440,'height':1000})
                scene('05 / 显式长期偏好 · 新建对话后保留任务和记忆')
                remembered=send('请长期记住我的回复偏好：查询结果先给金额，再列凭证编号。新对话也保留。')
                assert remembered['outcome']['savedMemories']
                new_chat()
                resumed=send('继续上次未完成的任务，请先展示当前预览。')
                assert resumed['outcome']['status']=='waiting_confirmation'
                with closing(Database(cfg)) as db:assert not db.get_invoice('C001','F009').purpose
                scene('06 / 用户确认 · 事务保存 · 数据库回读 · 更新剩余待办')
                page.click('#taskProgress [data-task-action="confirm"]')
                page.wait_for_function('!chatState.busy')
                with closing(Database(cfg)) as db:
                    assert db.get_invoice('C001','F009').purpose=='九月员工岗位培训服务'
                assert '剩余' in page.locator('#taskProgress').inner_text() or '待办 4 项' in page.locator('#taskProgress').inner_text()
                page.wait_for_timeout(1800)
                page.click('[data-tab="invoicing"]');page.uncheck('#onlyMissingPurpose')
                page.wait_for_function("document.querySelector('#invoiceTable tbody').innerText.includes('九月员工岗位培训服务')")
                assert page.locator('[data-field="remark"]').count()==10
                page.screenshot(path=str(artifacts/'final-saved-ledger.png'),full_page=True)
                scene('07 / 记忆可查看、更正、删除 · 企业与用户作用域隔离')
                page.click('[data-tab="memories"]');page.wait_for_selector('[data-edit-memory]')
                page.locator('[data-edit-memory]').first.click()
                page.fill('#memoryContent','回复时先给编号，再给结论与依据。');page.click('#saveMemoryBtn')
                page.wait_for_function("!document.querySelector('#addMemoryModal').open")
                page.wait_for_timeout(900)
                page.screenshot(path=str(artifacts/'final-memory-edit.png'),full_page=True)
                scene('08 / 企业、日期、版本选取规则 · 可更新与启停')
                page.click('[data-tab="rules"]');page.wait_for_selector('.rule-card')
                page.wait_for_timeout(1200)
                page.select_option('#companySelect','C002');page.wait_for_timeout(900)
                assert '乙企业发票用途规则' in page.locator('#rulesGrid').inner_text()
                page.select_option('#companySelect','C001');page.wait_for_timeout(700)
                scene('09 / 完整执行证据 · 规划、参数、工具结果与逐次模型输入')
                page.click('[data-tab="logs"]');page.wait_for_selector('.trace-card')
                cards=page.locator('.trace-card')
                target=next(cards.nth(i) for i in range(cards.count()) if cards.nth(i).locator('.input-snapshots').count())
                target.locator('summary').first.click()
                target.locator('.input-snapshot summary').first.click()
                target.locator('.input-snapshots').scroll_into_view_if_needed()
                page.screenshot(path=str(artifacts/'final-model-input.png'),full_page=True)
                page.wait_for_timeout(1600)
                assert not errors,errors
                report.update(passed=True,seconds=round(time.monotonic()-began,2),javascriptErrors=errors)
                assert report['seconds']<300
                video=page.video
                context.close()
                video.save_as(str(output/'LedgerFlow-demo.webm'))
                browser.close()
        finally:http.shutdown()
    (artifacts/'competition2-browser-final.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='turns'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');main()
