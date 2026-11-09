"""Optional UI acceptance for truthful dashboard data and workspace navigation."""
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright


def main():
    artifacts = Path(__file__).parent / 'artifacts'
    report = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto('http://127.0.0.1:5002/', wait_until='networkidle')

        def ready():
            page.wait_for_load_state('networkidle')
            page.wait_for_function("!document.querySelector('.page.active').innerText.includes('正在读取')")

        def capture(name, full=True):
            page.screenshot(path=str(artifacts / f'unslop-after-{name}.png'), full_page=full)

        def dashboard(company, month):
            data = page.request.get(f'http://127.0.0.1:5002/api/invoices?company_id={company}&user_id=U001&month={month}&year=2026').json()
            assert page.locator('#heroTotal').inner_text() == str(data['count'])
            assert page.locator('#heroProgress').inner_text() == str(data['count'] - data['missingPurpose'])
            assert page.locator('#missingCount').inner_text() == str(data['missingPurpose'])
            return {'total': data['count'], 'missing': data['missingPurpose'],
                    'progress': page.locator('#purposeMeter').get_attribute('aria-valuenow'),
                    'nextAction': page.locator('#nextActionTitle').inner_text()}

        report['C001-09'] = dashboard('C001', 9)
        assert page.locator('#complianceMeta').inner_text() != '正在读取'
        assert '自动对比' not in page.locator('#page-dashboard').inner_text()
        assert page.request.get('http://127.0.0.1:5002/static/icons.svg').status == 200
        report['type'] = page.evaluate("""() => ({
          font:getComputedStyle(document.body).fontFamily,
          bodySize:getComputedStyle(document.body).fontSize,
          navHeight:document.querySelector('.nav-item').getBoundingClientRect().height,
          smallText:[...document.querySelectorAll('#page-dashboard *')].filter(e=>e.children.length===0&&e.textContent.trim()&&e.getBoundingClientRect().width&&parseFloat(getComputedStyle(e).fontSize)<12).map(e=>e.textContent)
        })""")
        assert report['type']['navHeight'] == 36 and not report['type']['smallText']
        capture('dashboard')
        page.fill('#monthPicker', '2026-07'); ready()
        report['C001-07'] = dashboard('C001', 7)
        assert page.locator('#nextActionTitle').inner_text() == '本期暂无发票'
        page.fill('#monthPicker', '2026-09'); page.select_option('#companySelect', 'C002'); ready()
        report['C002-09'] = dashboard('C002', 9)
        assert '甲企业发票用途规则' not in page.locator('#nextActionRule').inner_text()
        page.click('[data-tab="rules"]'); ready()
        rules = page.request.get('http://127.0.0.1:5002/api/rules?company_id=C002&user_id=U001').json()
        assert page.locator('.rule-card').count() == len(rules)
        page.select_option('#companySelect', 'C001'); ready()
        rules = page.request.get('http://127.0.0.1:5002/api/rules?company_id=C001&user_id=U001').json()
        assert page.locator('.rule-card').count() == len(rules)
        capture('rules')
        page.locator('[data-rule-edit]').first.click()
        assert page.locator('#ruleModal').is_visible()
        assert page.locator('#ruleVersion').input_value()
        capture('rule-editor')
        page.click('#closeRuleModal')

        page.keyboard.press('Alt+3'); ready()
        assert page.locator('#page-invoicing').is_visible()
        page.uncheck('#onlyMissingPurpose'); ready()
        count = int(report['C001-09']['total'])
        assert page.locator('#invoiceTable tbody tr').count() == count
        assert page.locator('#invoiceTable td.align-right').first.evaluate("el=>getComputedStyle(el).textAlign") == 'right'
        capture('invoices')
        with page.expect_download() as download:
            page.click('#exportInvoiceBtn')
        assert download.value.suggested_filename.startswith('invoices_C001_2026-09')
        page.click('[data-tab="transactions"]'); ready()
        page.select_option('#transactionFilter', 'expense'); ready()
        assert page.locator('#transactionTable tbody tr').count() == 8
        capture('bank')
        page.click('[data-tab="memories"]'); ready(); capture('memories')
        page.click('[data-tab="logs"]'); ready()
        if page.locator('.trace-card').count():
            page.locator('.trace-card summary').first.click()
            assert page.locator('.trace-card[open] .trace-timeline').is_visible()
        capture('trace', False)
        page.click('[data-tab="chat"]'); ready()
        page.locator('.suggestion').first.click()
        assert page.locator('#chatInput').input_value() == '本期哪笔银行支出最大'
        capture('chat')
        page.click('#settingsBtn'); ready()
        page.wait_for_function("document.getElementById('settingsApiBase').value.length > 0")
        assert page.locator('#settingsApiKey').input_value() == ''
        assert page.locator('#settingsApiBase').input_value().startswith('https://')
        capture('settings'); page.click('#closeSettingsBtn')

        page.set_viewport_size({'width': 390, 'height': 844})
        for tab in ['dashboard', 'chat', 'invoicing', 'rules']:
            page.click('#mobileMenuBtn')
            assert page.locator('#mainContent').evaluate('el=>el.inert')
            page.click(f'[data-tab="{tab}"]'); ready()
            assert not page.locator('#mainContent').evaluate('el=>el.inert')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), tab
            capture(f'mobile-{tab}')
        assert not errors, errors
        report['pageErrors'] = errors
        report['checks'] = ['workspace and period data', 'rule scoping', 'table filtering', 'CSV export',
                            'rule editor', 'model settings', 'trace expansion', 'keyboard shortcuts',
                            'mobile navigation', 'no horizontal page overflow']
        browser.close()
    (artifacts / 'unslop-ui-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
