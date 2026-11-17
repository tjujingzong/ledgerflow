"""Business assertions against the synthetic Excel, Word and PDF case pack."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import xml.etree.ElementTree as ET

import pytest

from src.config.settings import Config
from src.core.errors import TaskError
from src.data.database import Database
from src.platform.documents import Documents, parse
import server

CASES = Path(__file__).resolve().parents[1] / 'assets' / 'complex_cases'
EXPECTED = json.loads((CASES / 'expected.json').read_text(encoding='utf-8'))
PAYROLL = '01_九月工资及费用.xlsx'
BANK = '06_银行代发回单.pdf'
QUALITY = '03_数据质量边界.xlsx'
CTX = {'user_id': 'U001', 'company_id': 'C001', 'year': 2026, 'month': 9}


@pytest.fixture
def case_env(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'cases.db')
    app = server.create_app(cfg)
    with closing(Database(cfg)) as db:
        yield app.test_client(), Documents(db), db


def upload(docs, filename, **kwargs):
    return docs.upload('U001', 'C001', filename, (CASES / filename).read_bytes(), **kwargs)


def test_multisheet_titles_totals_and_approved_expenses(case_env):
    _, docs, _ = case_env
    meta = upload(docs, PAYROLL)
    assert len(meta['tables']) == 2
    payroll = docs.analyze('U001', 'C001', meta['id'], '工资明细', 'sum', '实发金额')
    assert payroll['value'] == EXPECTED['payroll']['total']
    assert payroll['sourceRows'] == EXPECTED['payroll']['sourceRows']
    assert payroll['excludedSummaryRows'] == EXPECTED['payroll']['summaryRows']
    grouped = docs.analyze('U001', 'C001', meta['id'], '工资明细', 'group', '实发金额', group_by=['部门'])
    assert {r['部门']: r['sum'] for r in grouped['rows']} == EXPECTED['payroll']['departmentTotals']
    expenses = docs.analyze('U001', 'C001', meta['id'], '费用明细', 'group', '报销金额',
                            group_by=['部门'], filters=[{'field': '状态', 'op': 'eq', 'value': '已审批'}])
    assert {r['部门']: r['sum'] for r in expenses['rows']} == EXPECTED['approvedExpenses']['departmentTotals']
    assert expenses['summary']['sum'] == EXPECTED['approvedExpenses']['total']
    page = docs.analyze('U001', 'C001', meta['id'], '费用明细', 'group', '报销金额',
                        group_by=['部门'], filters=[{'field': '状态', 'op': 'eq', 'value': '已审批'}], limit=1)
    assert len(page['rows']) == 1 and page['truncated']
    assert page['summary']['sum'] == EXPECTED['approvedExpenses']['total']
    total = docs.analyze('U001', 'C001', meta['id'], '费用明细', 'sum', '报销金额',
                         filters=[{'field': '状态', 'op': 'eq', 'value': '已审批'}])
    assert total['value'] == EXPECTED['approvedExpenses']['total']
    assert total['matchedRows'] == 6


def test_maximum_ties_and_real_zero_are_preserved(case_env):
    _, docs, _ = case_env
    meta = upload(docs, PAYROLL)
    result = docs.analyze('U001', 'C001', meta['id'], '工资明细', 'max', '实发金额')
    assert result['value'] == EXPECTED['payroll']['maximum']
    assert [r['values']['员工编号'] for r in result['rows']] == EXPECTED['payroll']['maximumEmployees']
    zero = docs.analyze('U001', 'C001', meta['id'], '费用明细', 'sum', '报销金额',
                       filters=[{'field': '项目编号', 'op': 'eq', 'value': 'X005'}])
    assert zero['value'] == '0.00' and zero['matchedRows'] == 1
    with pytest.raises(TaskError, match='明确table_id'):
        docs.analyze('U001', 'C001', meta['id'], operation='sum', value_column='实发金额')


def test_pdf_grid_decimal_total_and_page_source(case_env):
    _, docs, _ = case_env
    bank = upload(docs, BANK)
    result = docs.analyze('U001', 'C001', bank['id'], operation='sum', value_column='实发金额')
    assert result['value'] == EXPECTED['bankPdf']['total']
    assert result['matchedRows'] == 6 and result['source']['page'] == 1
    assert result['excludedSummaryRows']


@pytest.mark.parametrize('tolerance,expected_key', [('0.00', 'counts'), ('0.01', 'tolerance01Counts')])
def test_excel_pdf_reconciliation_excludes_summary_rows(case_env, tolerance, expected_key):
    _, docs, _ = case_env
    payroll, bank = upload(docs, PAYROLL), upload(docs, BANK)
    result = docs.compare('U001', 'C001', payroll['id'], bank['id'], ['员工编号'], '实发金额',
                          left_table='工资明细', tolerance=tolerance)
    assert result['counts'] == EXPECTED['bankPdf'][expected_key]
    assert result['excludedSummaryRows'] == {'left': [10], 'right': [8]}
    assert result['rightSource']['locator']['page'] == 1
    assert {d['key']['员工编号'] for d in result['differences']} == (
        {'E002', 'E004', 'E006', 'E007'} if tolerance == '0.00' else {'E002', 'E004', 'E007'})
    assert all(d['key']['员工编号'] != '合计' for d in result['differences'])
    if tolerance == '0.00':
        assert {r['key']['员工编号']: r['delta'] for r in result['differences'] if r['status'] == 'different'} == EXPECTED['bankPdf']['differences']


def test_composite_join_key_resolves_repeat_payments(case_env):
    _, docs, _ = case_env
    meta = upload(docs, QUALITY)
    args = dict(left_table='应付明细', right_table='回单明细')
    with pytest.raises(TaskError, match='关联键重复'):
        docs.compare('U001', 'C001', meta['id'], meta['id'], ['员工编号'], '实发金额', **args)
    result = docs.compare('U001', 'C001', meta['id'], meta['id'], ['员工编号', '批次'], '实发金额', **args)
    assert result['counts'] == EXPECTED['quality']['counts']
    assert result['differences'][0]['delta'] == '-1.00'


def test_missing_join_key_and_uncached_formula_fail_explicitly(case_env):
    _, docs, _ = case_env
    meta = upload(docs, QUALITY)
    with pytest.raises(TaskError, match='关联键存在空值'):
        docs.compare('U001', 'C001', meta['id'], meta['id'], ['员工编号', '批次'], '实发金额',
                     left_table='应付明细', right_table='空关联键')
    assert any('D4' in row.get('formulaCells', []) for row in meta['warnings'])
    with pytest.raises(TaskError, match='空值|非数字'):
        docs.analyze('U001', 'C001', meta['id'], '未缓存公式', 'sum', '实发金额')


def test_pdf_prose_requires_source_page_and_no_invented_table(case_env):
    _, docs, _ = case_env
    meta = upload(docs, '07_合同验收说明.pdf')
    assert not meta['tables']
    hits = docs.search('U001', 'C001', '付款申请最晚提交日', [meta['id']])['results']
    assert any(r['locator']['page'] == 2 and '2026年10月8日' in r['text'] for r in hits)
    with pytest.raises(TaskError, match='没有结构化表格'):
        docs.analyze('U001', 'C001', meta['id'], operation='sum', value_column='金额')


def test_word_version_update_disable_and_private_scope(case_env):
    _, docs, _ = case_env
    name = '04_费用报销办法_v1.docx'
    meta = upload(docs, name)
    assert any('2026年9月20日' in hit['text'] for hit in docs.search('U001', 'C001', '报销申请最晚', [meta['id']])['results'])
    updated = docs.upload('U001', 'C001', name, (CASES / '04_费用报销办法_v2.docx').read_bytes(),
                          document_id=meta['id'], expected=1)
    assert updated['version'] == 2
    hits = docs.search('U001', 'C001', '报销申请最晚', [meta['id']])['results']
    assert any('2026年9月25日' in row['text'] for row in hits)
    assert all(row['version'] == 2 and '2026年9月20日' not in row['text'] for row in hits)
    with pytest.raises(TaskError):
        docs.read('U002', 'C001', meta['id'])
    docs.toggle('U001', 'C001', meta['id'], False, 2)
    assert not docs.search('U001', 'C001', '报销截止')['results']


def test_file_update_is_visible_to_calculation(case_env):
    _, docs, _ = case_env
    meta = upload(docs, PAYROLL)
    docs.upload('U001', 'C001', PAYROLL, (CASES / '02_九月工资及费用_更新版.xlsx').read_bytes(),
                 document_id=meta['id'], expected=1)
    result = docs.analyze('U001', 'C001', meta['id'], '工资明细', 'sum', '实发金额')
    assert result['value'] == EXPECTED['updatedPayroll']['total'] and result['source']['version'] == 2


def test_every_fixture_upload_download_and_private_acl(case_env):
    client, _, db = case_env
    original = db.get_invoice('C001', 'F002').purpose
    for file in sorted(CASES.iterdir()):
        if file.suffix not in {'.xlsx', '.pdf', '.docx'}:
            continue
        response = client.post('/api/documents/upload', data={**CTX, 'file': (BytesIO(file.read_bytes()), file.name)})
        assert response.status_code == 201, response.json
        identifier = response.json['document']['id']
        download = client.get(f'/api/documents/{identifier}/download', query_string=CTX)
        assert download.status_code == 200 and download.data == file.read_bytes()
        denied = client.get(f'/api/documents/{identifier}', query_string={**CTX, 'user_id': 'U002'})
        assert denied.status_code in {403, 404}
    assert db.get_invoice('C001', 'F002').purpose == original


@pytest.mark.parametrize('oversize', [False, True])
def test_incorrect_dimension_neither_truncates_data_nor_bypasses_limits(oversize):
    source = (CASES / PAYROLL).read_bytes()
    with ZipFile(BytesIO(source)) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    tree = ET.fromstring(parts['xl/worksheets/sheet1.xml'])
    existing = tree.find('{'+ns+'}dimension')
    if existing is not None:
        tree.remove(existing)
    tree.insert(0, ET.Element('{'+ns+'}dimension', ref='A1:A1'))
    if oversize:
        # A forged small dimension must not conceal an actual row beyond limit.
        sheet_data = tree.find('{'+ns+'}sheetData')
        row = ET.SubElement(sheet_data, '{'+ns+'}row', r='30001')
        cell = ET.SubElement(row, '{'+ns+'}c', r='A30001', t='n')
        ET.SubElement(cell, '{'+ns+'}v').text = '1'
    parts['xl/worksheets/sheet1.xml'] = ET.tostring(tree, encoding='utf-8')
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    if oversize:
        with pytest.raises(TaskError, match='30000行'):
            parse(buffer.getvalue(), 'xlsx')
    else:
        tables = parse(buffer.getvalue(), 'xlsx')['tables']
        assert tables[0]['headers'] == ['员工编号', '部门', '应发金额', '实发金额', '账期']
        assert len(tables[0]['rows']) == 7 and tables[0]['rows'][-1]['row'] == 10
