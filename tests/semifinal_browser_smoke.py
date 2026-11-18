"""Exercise the original UI: files, configuration, sessions and narrow screens."""
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server,WSGIRequestHandler
from src.config.settings import get_config
import server
ROOT=Path(__file__).resolve().parents[1]


class Quiet(WSGIRequestHandler):
    def log_request(self,*a):pass


def main():
    output=ROOT/'tests/artifacts/semifinal-ui';output.mkdir(exist_ok=True)
    cfg=get_config();report={'passed':False,'errors':[],'checks':[]}
    with TemporaryDirectory(prefix='ledgerflow-semifinal-ui-') as tmp:
        cfg.database.path=str(Path(tmp)/'ui.db');app=server.create_app(cfg)
        http=make_server('127.0.0.1',5004,app,threaded=True,request_handler=Quiet)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch();ctx=browser.new_context(viewport={'width':1440,'height':1000},reduced_motion='reduce')
                page=ctx.new_page();page.on('pageerror',lambda e:report['errors'].append(str(e)))
                page.goto('http://127.0.0.1:5004/',wait_until='networkidle')
                page.click('[data-tab=platform]');page.wait_for_selector('#createAgentBtn')
                page.screenshot(path=str(output/'agents-desktop.png'),full_page=True)
                page.click('#createSkillBtn');dialog=page.locator('dialog[open]')
                dialog.locator('[name=id]').fill('salary_audit');dialog.locator('[name=name]').fill('薪资与回单核对')
                dialog.locator('[name=description]').fill('以员工编号对齐工资与回单，保留差额来源')
                dialog.locator('[name=instructions]').fill('先核对文件与金额列，不猜测银行付款关系。')
                dialog.locator('[name=tools][value=analyze_document]').check();dialog.locator('[name=tools][value=compare_documents]').check()
                dialog.locator('[type=submit]').click();page.wait_for_selector('dialog[open]',state='detached')
                page.get_by_text('薪资与回单核对',exact=True).first.wait_for();report['checks'].append('Skill组合及发布')
                page.click('#createAgentBtn');dialog=page.locator('dialog[open]')
                dialog.locator('[name=id]').fill('salary_agent');dialog.locator('[name=name]').fill('薪资复核专员')
                dialog.locator('[name=prompt]').fill('只读核对工资和回单，以证据解释差额。')
                dialog.locator('[name=capabilities][value=salary_audit]').check();dialog.locator('[type=submit]').click()
                page.wait_for_selector('dialog[open]',state='detached');page.get_by_text('薪资复核专员',exact=True).first.wait_for()
                report['checks'].append('Agent动态创建')
                page.locator('[data-config-edit=agent][data-id=salary_agent]').click();dialog=page.locator('dialog[open]')
                dialog.locator('[name=prompt]').fill('只读核对工资和回单；必须列出原文行号。');dialog.locator('[type=submit]').click()
                page.wait_for_selector('dialog[open]',state='detached');page.locator('[data-config-history=agent][data-id=salary_agent]').click()
                page.get_by_text('v2 · 当前版本',exact=True).wait_for();page.screenshot(path=str(output/'configuration-history.png'))
                page.locator('dialog[open] .close-btn').click();report['checks'].append('版本更新与历史回溯')
                page.click('[data-tab=documents]')
                w=Workbook();w.active.append(['员工编号','实发金额']);w.active.append(['E01','1000.10']);b=BytesIO();w.save(b)
                file=Path(tmp)/'工资复核.xlsx';file.write_bytes(b.getvalue())
                page.set_input_files('#documentFile',str(file));page.click('#documentUploadForm [type=submit]')
                page.locator('[data-doc-read]').first.wait_for();page.screenshot(path=str(output/'documents-desktop.png'),full_page=True)
                page.get_by_role('button',name='字段与质量',exact=True).first.click()
                dialog=page.locator('dialog[open]')
                dialog.get_by_text('员工编号',exact=True).wait_for()
                assert '唯一率' in dialog.inner_text() and '实发金额' in dialog.inner_text()
                page.screenshot(path=str(output/'document-schema.png'))
                dialog.locator('.close-btn').click();report['checks'].append('字段类型、空值率和唯一率检查入口')
                page.locator('[data-doc-read]').first.click();page.locator('.source-chunk').first.wait_for();page.screenshot(path=str(output/'document-source.png'))
                page.locator('dialog[open] .close-btn').click();report['checks'].append('Excel上传、字段与原文位置')
                page.locator('[data-doc-update]').first.click();dialog=page.locator('dialog[open]')
                w.active.append(['E02','2000.20']);b=BytesIO();w.save(b);file.write_bytes(b.getvalue())
                dialog.locator('input[type=file]').set_input_files(str(file));dialog.locator('[type=submit]').click()
                page.wait_for_selector('dialog[open]',state='detached');page.locator('.document-card-title small').filter(has_text='v2').wait_for()
                report['checks'].append('同一文件显式版本更新')
                page.locator('[data-doc-chat]').first.click();page.wait_for_function("document.querySelector('#page-chat').classList.contains('active')")
                page.wait_for_timeout(250);page.select_option('#chatAgent','salary_agent');page.wait_for_timeout(250)
                assert page.locator('#chatAgent').input_value()=='salary_agent';report['checks'].append('原对话入口选择新Agent与关联资料')
                page.screenshot(path=str(output/'chat-desktop.png'),full_page=True)
                # Historical sessions remain selectable from the same entry.
                page.click('#clearChatBtn');page.wait_for_timeout(500)
                assert page.locator('#chatSessionPicker option').count()>=2;report['checks'].append('会话新建与切换入口')
                for tab in ['platform','documents','chat']:
                    page.set_viewport_size({'width':390,'height':844});page.click('#mobileMenuBtn');page.click(f'[data-tab={tab}]');page.wait_for_timeout(250)
                    assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1'),tab
                    page.screenshot(path=str(output/f'{tab}-mobile.png'),full_page=True)
                report['checks'].append('390px移动端无横向溢出')
                assert not report['errors'],report['errors'];report['passed']=True
                ctx.close();browser.close()
        finally:http.shutdown()
    (ROOT/'tests/artifacts/semifinal-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
