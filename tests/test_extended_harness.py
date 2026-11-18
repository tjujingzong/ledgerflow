"""Deterministic checks for schema discovery and new export formats."""
from contextlib import closing
from pathlib import Path
from io import BytesIO
import csv
import io
import random
from decimal import Decimal
import pytest

from src.config.settings import Config
from src.data.database import Database
from src.platform.documents import Documents, parse, resolve_column, canonical_candidates
from src.core.errors import TaskError
from src.platform.registry import Registry, dumps
import server
from src.core.answer_verification import verify_document_answer
from src.memory.memory_manager import MemoryManager
from src.orchestration.conversation import ConversationWorkflow


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'assets' / 'extended_cases'


def test_schema_contract_exposes_types_aliases_and_quality_signals(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'schema.db')
    server.create_app(cfg)
    with closing(Database(cfg)) as db:
        docs = Documents(db)
        meta = docs.upload('U001', 'C001', '08_跨月薪资字段变体.xlsx',
                           (CASES / '08_跨月薪资字段变体.xlsx').read_bytes())
        schema = docs.schema('U001', 'C001', meta['id'])
        payroll = next(table for table in schema['tables'] if table['name'] == '工资发放')
        by_name = {column['name']: column for column in payroll['columns']}
        assert by_name['到手工资']['inferredType'] == 'number'
        assert 'net_pay' in by_name['到手工资']['canonicalCandidates']
        assert by_name['工号']['uniqueRate'] > 0.8
        assert schema['contract']['net_pay']['meaning']
        assert schema['policy'].startswith('候选字段只作发现提示')
        assert payroll['detailRowCount'] == 8
        assert payroll['excludedSummaryRows'] == [11]
        assert by_name['工号']['nonEmpty'] == 8


def test_csv_title_row_and_alias_analysis(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'csv.db')
    server.create_app(cfg)
    with closing(Database(cfg)) as db:
        docs = Documents(db)
        meta = docs.upload('U001', 'C001', '09_银行流水字段变体.csv',
                           (CASES / '09_银行流水字段变体.csv').read_bytes())
        result = docs.analyze('U001', 'C001', meta['id'], operation='sum', value_column='amount',
                              filters=[{'field': 'direction', 'op': 'eq', 'value': '借'}])
        # The canonical request resolves to “发生额”; the explicit direction
        # value remains an ordinary source value and is not translated silently.
        assert result['value'] == '12041.25'
        assert result['resolvedColumns']['valueColumn'] == '发生额'
        assert result['source']['table'] == 'CSV数据'
        assert result['excludedSummaryRows'] == []


def test_cross_file_aliases_reconcile_different_headers(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'alias-compare.db')
    server.create_app(cfg)
    with closing(Database(cfg)) as db:
        docs = Documents(db)
        meta = docs.upload('U001', 'C001', '08_跨月薪资字段变体.xlsx',
                           (CASES / '08_跨月薪资字段变体.xlsx').read_bytes())
        result = docs.compare('U001', 'C001', meta['id'], meta['id'], ['employee_id'], 'net_pay',
                              left_table='工资发放', right_table='代发回单', tolerance='0.00')
        assert result['resolvedColumns'] == {
            'leftKeyColumns': ['工号'], 'rightKeyColumns': ['人员编码'],
            'leftValueColumn': '到手工资', 'rightValueColumn': '代发金额'}
        assert result['counts']['equal'] == 4
        assert result['counts']['different'] == 1
        assert result['counts']['only_right'] == 1
        assert result['counts']['only_left'] == 3


@pytest.fixture
def extended_env(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'extended.db')
    server.create_app(cfg)
    with closing(Database(cfg)) as db:
        yield Documents(db), db


def test_date_ranges_numeric_filter_and_explicit_reconciliation_scope(extended_env):
    docs, _ = extended_env
    bank = docs.upload('U001', 'C001', 'bank.csv', (CASES / '09_银行流水字段变体.csv').read_bytes())
    result = docs.analyze('U001', 'C001', bank['id'], operation='sum', value_column='amount', filters=[
        {'field': 'date', 'op': 'gte', 'value': '2026-09-01'},
        {'field': 'date', 'op': 'lte', 'value': '2026-09-30'},
        {'field': 'direction', 'op': 'eq', 'value': '借'}])
    assert result['value'] == '2940.50' and result['sourceRows'] == [3, 5, 6]
    zero = docs.analyze('U001', 'C001', bank['id'], operation='count',
                        filters=[{'field': 'amount', 'op': 'eq', 'value': 0}])
    assert zero['value'] == 1
    with pytest.raises(TaskError, match='日期筛选值无效'):
        docs.analyze('U001', 'C001', bank['id'], filters=[{'field': 'date', 'op': 'gte', 'value': '2026-02-30'}])
    payroll = docs.upload('U001', 'C001', 'wage.xlsx', (CASES / '08_跨月薪资字段变体.xlsx').read_bytes())
    compare = docs.compare('U001', 'C001', payroll['id'], payroll['id'], ['工号'], '到手工资',
        left_table='工资发放', right_table='代发回单', right_key_columns=['人员编码'], right_value_column='代发金额',
        left_filters=[{'field': '工资月份', 'op': 'eq', 'value': '2026-09'}], tolerance='0.01')
    assert compare['counts'] == {'equal': 5, 'only_left': 1, 'only_right': 1}
    assert compare['scope']['leftRows'] == 6
    with pytest.raises(TaskError, match='同一列'):
        docs.compare('U001', 'C001', payroll['id'], payroll['id'], ['工号', '人员编码'], 'net_pay',
                     left_table='工资发放', right_table='代发回单')


def test_payroll_invariant_is_bounded_and_reports_real_sources(extended_env):
    docs, db = extended_env
    meta = docs.upload('U001', 'C001', 'pay.xlsx', (CASES / '08_跨月薪资字段变体.xlsx').read_bytes())
    before = [tuple(row) for row in db.conn.execute('SELECT * FROM invoices')]
    checks = [{'name': '应发扣除核验', 'target_column': 'net_pay', 'terms': [
        {'column': 'gross_pay', 'sign': 1}, {'column': 'tax', 'sign': -1},
        {'column': 'social_security', 'sign': -1}, {'column': 'housing_fund', 'sign': -1}]}]
    result = docs.validate_rows('U001', 'C001', meta['id'], checks, '工资发放')
    assert result['checks'][0]['counts'] == {'equal': 7, 'different': 1, 'invalid': 0}
    assert result['checks'][0]['issues'] == [
        {'row': 10, 'status': 'different', 'actual': '-100.00', 'expected': '6000.00', 'delta': '-6100.00'}]
    assert result['source']['version'] == 1 and result['readOnly']
    assert [tuple(row) for row in db.conn.execute('SELECT * FROM invoices')] == before
    for bad in [True, 0, 2, '__import__("os")']:
        with pytest.raises(TaskError, match='sign'):
            docs.validate_rows('U001', 'C001', meta['id'], [
                {'target_column': 'net_pay', 'terms': [{'column': 'gross_pay', 'sign': bad}]}], '工资发放')


def test_ambiguous_fields_and_csv_structural_errors_are_explicit():
    with pytest.raises(TaskError, match='多个候选'):
        resolve_column(['交易日期', '记账日期'], 'date')
    with pytest.raises(TaskError, match='多个候选'):
        resolve_column(['实发工资', '代发金额'], 'net_pay')
    assert resolve_column(['实发工资', '代发金额'], '代发金额') == '代发金额'
    assert not canonical_candidates('')
    with pytest.raises(TaskError, match='列数超过表头'):
        parse('工号,金额\nA,1,2\n'.encode(), 'csv')
    with pytest.raises(TaskError, match='CSV格式损坏'):
        parse('工号,金额\nA,"bad\n'.encode(), 'csv')
    text = '工号,金额\n0001,1.25\n'.encode('gb18030')
    assert parse(text, 'csv')['tables'][0]['rows'][0]['values']['工号'] == '0001'
    multiline = parse('工号,金额,备注\n0001,1,"两行\n备注"\n0002,2,正常\n'.encode(), 'csv')
    assert [row['row'] for row in multiline['tables'][0]['rows']] == [2, 4]


def test_unseen_custom_headers_and_seeded_values_do_not_depend_on_samples(extended_env):
    docs, _ = extended_env
    rng = random.Random(92816)
    left, right = io.StringIO(), io.StringIO()
    a, b = csv.writer(left), csv.writer(right)
    a.writerow(['source_person_key', 'source_payable'])
    b.writerow(['recipient_ref', 'settled_value'])
    expected_total = Decimal(0)
    for index in range(73):
        value = Decimal(rng.randrange(-50000, 900000)) / 100
        expected_total += value
        a.writerow([f'{index:05d}', str(value)])
        b.writerow([f'{index:05d}', str(value + (Decimal('2.35') if index == 39 else 0))])
    l = docs.upload('U001', 'C001', 'unseen-left.csv', left.getvalue().encode())
    r = docs.upload('U001', 'C001', 'unseen-right.csv', right.getvalue().encode())
    result = docs.analyze('U001', 'C001', l['id'], operation='sum', value_column='source_payable')
    assert Decimal(result['value']) == expected_total
    compare = docs.compare('U001', 'C001', l['id'], r['id'], ['source_person_key'], 'source_payable',
                           right_key_columns=['recipient_ref'], right_value_column='settled_value')
    assert compare['counts'] == {'equal': 72, 'different': 1}
    assert compare['differences'][0]['delta'] == '2.35'
    assert compare['differences'][0]['leftRow'] == 41


def test_default_upgrade_preserves_custom_versions_and_disable_switch(extended_env):
    _, db = extended_env
    registry = Registry(db)
    row = db.conn.execute("SELECT document FROM platform_versions WHERE company_id='C001' AND kind='agent' AND object_id='ledger' AND revision=1").fetchone()
    doc = __import__('json').loads(row[0])
    doc['capabilities'] = [c for c in doc['capabilities'] if c not in {'inspect_document_schema', 'validate_document_rows'}]
    db.conn.execute("UPDATE platform_versions SET document=? WHERE company_id='C001' AND kind='agent' AND object_id='ledger' AND revision=1", (dumps(doc),))
    db.conn.execute("UPDATE platform_heads SET enabled=0 WHERE company_id='C001' AND kind='agent' AND object_id='ledger'")
    db.conn.commit()
    registry.bootstrap()
    upgraded = registry.get('C001', 'agent', 'ledger')
    assert upgraded['revision'] == 2 and not upgraded['enabled']
    assert 'validate_document_rows' in upgraded['capabilities']
    customized = registry.get('C001', 'capability', 'document_review')
    document = {k: v for k, v in customized.items() if k not in {'revision', 'enabled', 'currentRevision', 'createdAt'}}
    document['tools'] = ['read_document']
    saved = registry.save('U001', 'C001', 'capability', document, customized['revision'])
    registry.bootstrap()
    assert registry.get('C001', 'capability', 'document_review')['tools'] == ['read_document']
    assert registry.get('C001', 'capability', 'document_review')['revision'] == saved['revision']
    assert registry.get('C001', 'agent', 'ledger')['revision'] == 2


def test_schema_http_obeys_private_company_and_enabled_boundaries(tmp_path):
    cfg = Config()
    cfg.database.path = str(tmp_path / 'schema-http.db')
    client = server.create_app(cfg).test_client()
    ctx = {'user_id': 'U001', 'company_id': 'C001', 'year': 2026, 'month': 9}
    response = client.post('/api/documents/upload', data={**ctx, 'file': (BytesIO(b'employee_id,amount\n0001,1\n'), 'private.csv')})
    assert response.status_code == 201
    identifier = response.json['document']['id']
    url = f'/api/documents/{identifier}/schema'
    assert client.get(url, query_string=ctx).json['tables'][0]['columns'][0]['inferredType'] == 'text'
    assert client.get(url, query_string={**ctx, 'user_id': 'U002'}).status_code == 404
    assert client.get(url, query_string={**ctx, 'company_id': 'C002'}).status_code in {403, 404}
    assert client.patch(f'/api/documents/{identifier}', json={**ctx, 'enabled': False, 'expected_version': 1}).status_code == 200
    assert client.get(url, query_string=ctx).status_code == 409


def test_unmatched_invalid_amount_and_duplicate_or_missing_keys_are_blocked(extended_env):
    docs, _ = extended_env
    left = docs.upload('U001', 'C001', 'left.csv', b'employee_id,amount\n0001,100\n')
    for index, (text, error) in enumerate([
        (b'employee_id,amount\n0002,N/A\n', '数字'),
        (b'employee_id,amount\n0001,1\n0001,2\n', '重复'),
        (b'employee_id,amount\n,1\n', '空值'),
    ]):
        right = docs.upload('U001', 'C001', f'right{index}.csv', text)
        with pytest.raises(TaskError, match=error):
            docs.compare('U001', 'C001', left['id'], right['id'], ['employee_id'], 'amount')


def test_narration_amounts_are_checked_against_computed_totals(extended_env):
    docs, _ = extended_env
    meta = docs.upload('U001', 'C001', 'bank.csv', (CASES / '09_银行流水字段变体.csv').read_bytes())
    result = docs.analyze('U001', 'C001', meta['id'], operation='sum', value_column='amount', filters=[
        {'field': 'date', 'op': 'contains', 'value': '2026-09'}, {'field': 'direction', 'op': 'eq', 'value': '借'}])
    actions = [{'name': 'analyze_document', 'data': result, 'error': None}]
    correct = '银行借方总额 2,940.50 元，依据原文第3、5、6行。'
    assert verify_document_answer(correct, actions)[0] == correct
    compact = '总额2940.50元，含零金额0.00元。'
    assert verify_document_answer(compact, actions)[1]['passed']
    for wrong in ['借方总额 20380.50 元。', '总额2,940.50元，其中一笔为18000.00元。', '总额20380元。']:
        answer, check = verify_document_answer(wrong, actions)
        assert '2940.50' in answer and '20380' not in answer and '18000' not in answer
        assert check['corrected'] and check['originalAnswer'] == wrong
    assert verify_document_answer('请明确统计口径。', [])[1] is None
    empty = docs.analyze('U001', 'C001', meta['id'], operation='max', value_column='amount',
                         filters=[{'field': 'date', 'op': 'contains', 'value': '2099'}])
    answer, check = verify_document_answer('最大金额0.00元。', [{'name': 'analyze_document', 'data': empty}])
    assert check['corrected'] and '没有匹配明细' in answer and 'None' not in answer


def test_model_chosen_raw_fields_do_not_bypass_user_disambiguation(extended_env):
    docs, db = extended_env
    meta = docs.upload('U001', 'C001', 'ambiguous.csv', (CASES / '13_多日期口径待确认.csv').read_bytes())
    workflow = ConversationWorkflow(db, MemoryManager(db), 'U001', 'C001', 'selection-session', 'selection-run', 9, 2026)
    args = {'document_id': meta['id'], 'operation': 'sum', 'value_column': '实发工资',
            'filters': [{'field': '交易日期', 'op': 'contains', 'value': '2026-09'}]}
    workflow.input_message = '统计九月份工资总额'
    with pytest.raises(TaskError, match='多个候选'):
        workflow.check_document_selections('analyze_document', args)
    workflow.input_message = '按交易日期统计，金额使用实发工资'
    workflow.check_document_selections('analyze_document', args)
    workflow.input_message = '按刚才口径继续'
    workflow.check_document_selections('analyze_document', args)
    updated = docs.upload('U001', 'C001', 'ambiguous.csv', b'employee_id,date\n0001,2026-09-01\n', document_id=meta['id'], expected=1)
    # Scope binding changes with version/content; old choices cannot authorize a different table.
    assert not any(updated['sha256'] in key for key in workflow.progress['documentFields'])


def test_clarification_binds_pending_file_and_unique_month_column(extended_env):
    docs, db = extended_env
    ambiguous = docs.upload('U001', 'C001', 'ambiguous.csv',
                            (CASES / '13_多日期口径待确认.csv').read_bytes())
    workflow = ConversationWorkflow(db, MemoryManager(db), 'U001', 'C001',
                                    'binding-session', 'binding-run', 9, 2026)
    workflow.input_message = '请统计九月份工资总额'
    args = {'document_id': ambiguous['id'], 'operation': 'sum',
            'value_column': 'net_pay', 'filters': []}
    with pytest.raises(TaskError, match='多个候选'):
        workflow.check_document_selections('analyze_document', args)
    assert workflow.progress['pendingDocument']['document_id'] == ambiguous['id']
    workflow._remember_pending_schema(docs.schema('U001', 'C001', ambiguous['id']))

    # The continuation omits the file name and the model supplies a stale or
    # unrelated document id.  The explicit raw choices restore the pending
    # binding before the tool is executed.
    workflow.input_message = '用交易日期统计，金额使用代发金额'
    continuation = {'document_id': 'doc_stale', 'table_id': 'table_1',
                    'operation': 'sum', 'value_column': 'net_pay',
                    'filters': [{'field': 'date', 'op': 'contains', 'value': '2026-09'}]}
    workflow._apply_pending_document_binding('analyze_document', continuation)
    assert continuation['document_id'] == ambiguous['id']
    assert continuation['value_column'] == '代发金额'
    assert continuation['filters'][0]['field'] == '交易日期'

    expense = docs.upload('U001', 'C001', 'expense.xlsx',
                          (CASES / '10_费用报销字段变体.xlsx').read_bytes())
    workflow.input_message = '只统计2026年9月已审批的含税金额'
    month_args = {'document_id': expense['id'], 'operation': 'sum',
                  'value_column': 'expense_amount',
                  'filters': [{'field': 'status', 'op': 'eq', 'value': '已审批'}]}
    workflow._ensure_explicit_document_period(month_args)
    assert {'field': '报销日期', 'op': 'contains', 'value': '2026-09'} in month_args['filters']
