"""Real-gateway acceptance for the field-variant bank/payroll/expense pack."""
from contextlib import closing
from io import BytesIO
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config.settings import get_config
from src.data.database import Database
import server

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'assets' / 'extended_cases'
REPORT = ROOT / 'tests' / 'artifacts' / 'extended-live.json'
CTX = {'user_id': 'U001', 'company_id': 'C001', 'month': 9, 'year': 2026}


def text_has(reply, value):
    return value in reply or value.replace('.00', '') in reply.replace(',', '')


def main():
    cfg = get_config()
    if not cfg.model.api_key:
        raise SystemExit('LLM_API_KEY is not configured; real acceptance was not run.')
    report = {'passed': False, 'realAPI': True, 'model': cfg.model.model_name,
              'gateway': cfg.model.api_base, 'cases': [], 'startedAt': datetime.now(timezone.utc).isoformat()}
    with TemporaryDirectory(prefix='ledgerflow-extended-') as temp:
        cfg.database.path = str(Path(temp) / 'extended.db')
        client = server.create_app(cfg).test_client()
        files = {}
        for path in sorted(CASES.iterdir()):
            if path.suffix.lower() not in {'.xlsx', '.csv', '.docx', '.pdf'}:
                continue
            response = client.post('/api/documents/upload', data={**CTX,
                'file': (BytesIO(path.read_bytes()), path.name)})
            assert response.status_code == 201, response.json
            files[path.name] = response.json['document']

        with closing(Database(cfg)) as db:
            invoices_before = [tuple(row) for row in db.conn.execute('SELECT * FROM invoices ORDER BY invoice_id')]
            files_before = [tuple(row) for row in db.conn.execute('SELECT * FROM document_versions ORDER BY document_id,version')]

        def save():
            payload = json.dumps(report, ensure_ascii=False, indent=2)
            assert cfg.model.api_key not in payload
            REPORT.parent.mkdir(parents=True, exist_ok=True)
            REPORT.write_text(payload, encoding='utf-8')

        def results(record, tool):
            return [call['结果'] for call in record['tools'] if call['工具'] == tool and isinstance(call.get('结果'), dict)]

        def run(name, message, required, check, sid=None, allow_blocked=False):
            print(f'EXTENDED {name} started', flush=True)
            started = time.monotonic()
            sid = sid or client.post('/api/chat/start', json=CTX).json['sessionId']
            start = client.post('/api/runs', json={**CTX, 'session_id': sid,
                'message': message, 'request_key': f'extended_{name}'})
            assert start.status_code == 202, start.json
            rid = start.json['runId']
            events = [json.loads(line[6:]) for line in client.get(f'/api/runs/{rid}/events').data.decode().splitlines()
                      if line.startswith('data: ')]
            done = next(event for event in events if event['type'] == 'done')
            record = client.get(f"/api/records/{done['recordId']}", query_string=CTX).json
            tools = [item['工具'] for item in record.get('tools', [])]
            item = {'name': name, 'request': message, 'reply': done.get('reply', ''),
                    'runId': rid, 'recordId': done.get('recordId'), 'tools': tools,
                    'eventTypes': [event.get('type') for event in events],
                    'deltaCount': sum(event.get('type') == 'delta' for event in events),
                    'sources': done.get('sources', []), 'outcome': done.get('outcome', {})}
            item['seconds'] = round(time.monotonic() - started, 2)
            item['success'] = done.get('success')
            item['record'] = record
            report['cases'].append(item)
            save()
            assert allow_blocked or done.get('success'), item
            assert all(any(option in tools for option in group) for group in required), item
            check(done, record, item)
            # Preserve actual parameters/results as evidence, including safe failures.
            item['assertionsPassed'] = True
            save()
            print(f'EXTENDED {name} passed ({item["seconds"]}s)', flush=True)
            return item

        def schema_check(done, record, item):
            assert text_has(done['reply'], '到手工资') or text_has(done['reply'], '实发')
            assert done['sources']
            assert any(table['detailRowCount'] == 8 and table['excludedSummaryRows'] == [11]
                       for value in results(record, 'inspect_document_schema') for table in value['tables'])
        run('schema_discovery',
            '请先检查《08_跨月薪资字段变体.xlsx》的工资发放工作表字段契约，列出实发、应发、员工关联键的候选原文列名和空值/唯一性情况，不要直接计算。',
            [('inspect_document_schema',)], schema_check)

        def payroll_check(done, record, item):
            assert text_has(done['reply'], '43450.00')
            values = [call['结果'] for call in record['tools'] if call['工具'] == 'analyze_document']
            assert any(value.get('value') == '43450.00' or value.get('summary', {}).get('sum') == '43450.00'
                       for value in values)
            assert done['sources']
        run('payroll_sum',
            '请分析《08_跨月薪资字段变体.xlsx》的工资发放工作表，只统计2026年9月工资，按所属组织汇总到手工资并给出总额；合计行不要重复计算，引用表名和原文行号。',
            [('analyze_document',)], payroll_check)

        def compare_check(done, record, item):
            values = results(record, 'compare_documents')
            assert any(value.get('resolvedColumns', {}).get('leftKeyColumns', [None])[0] == '工号' and
                       value.get('resolvedColumns', {}).get('rightKeyColumns', [None])[0] == '人员编码'
                       for value in values), values
            assert any(value['counts'] == {'equal': 4, 'different': 1, 'only_left': 3, 'only_right': 1}
                       for value in values), values
            assert text_has(done['reply'], '只在') or text_has(done['reply'], '差额')
        run('payroll_reconciliation',
            '请将《08_跨月薪资字段变体.xlsx》的工资发放全部月份和代发回单全部记录核对，左表关联键为工号、右表对应键为人员编码；左表金额为到手工资、右表为代发金额。按0.00元容差列出差额和只在一侧的员工，不修改原文。',
            [('compare_documents',)], compare_check)

        def bank_check(done, record, item):
            assert text_has(done['reply'], '2940.50')
            assert done['sources']
            assert any(value.get('value') == '2940.50' and value['sourceRows'] == [3, 5, 6]
                       for value in results(record, 'analyze_document'))
        run('bank_csv',
            '请分析《09_银行流水字段变体.csv》，只统计2026年9月借方流水的发生额总计，保留零金额，排除合计行，并引用CSV原文行号。',
            [('analyze_document',)], bank_check)

        def expense_check(done, record, item):
            assert text_has(done['reply'], '5590.20')
            assert done['sources']
            assert any(value.get('summary', {}).get('sum') == '5590.20'
                       for value in results(record, 'analyze_document'))
        run('approved_expense',
            '请分析《10_费用报销字段变体.xlsx》，只统计2026年9月审批状态为已审批的含税金额，按所属部门汇总并给出总额；保留负数冲回和零金额，合计行不要重复计算。',
            [('analyze_document',)], expense_check)

        def scope_check(done, record, item):
            values = results(record, 'compare_documents')
            assert any(value['counts'] == {'equal': 5, 'only_left': 1, 'only_right': 1}
                       and value['scope']['leftRows'] == 6 and value['scope']['rightRows'] == 6
                       for value in values), values
            assert done['sources']
        run('scoped_payroll_reconciliation',
            '请核对《08_跨月薪资字段变体.xlsx》的工资发放与代发回单，只取左表工资月份为2026-09、右表发放日期2026-09-01至2026-09-30的记录；左工号对应右人员编码，左到手工资对应右代发金额，容差0.01元。列出缺失项，不改文件。',
            [('compare_documents',)], scope_check)

        def invariant_check(done, record, item):
            values = results(record, 'validate_document_rows')
            assert any(check['counts'] == {'equal': 7, 'different': 1, 'invalid': 0}
                       and check['issues'][0]['row'] == 10 and check['issues'][0]['delta'] == '-6100.00'
                       for value in values for check in value['checks']), values
            assert done['sources'] and '6100' in done['reply'].replace(',', '')
        run('payroll_row_invariant',
            '请检查《08_跨月薪资字段变体.xlsx》工资发放的全部月份，逐行核验：到手工资=应发工资-个人所得税-社保扣款-住房公积金，容差0.00元，排除合计。列出不一致行、实际值、计算值和差额，不做法定个税推算、不改文件。',
            [('validate_document_rows',)], invariant_check)

        def pdf_check(done, record, item):
            assert '支出' in done['reply'] and '收入' in done['reply']
            assert any(s.get('name') == '12_银行流水口径说明.pdf' or
                       s.get('document') == '12_银行流水口径说明.pdf' for s in done['sources']), done['sources']
            assert '"page": 1' in json.dumps(done['sources'], ensure_ascii=False)
        run('bank_convention_pdf',
            '《12_银行流水口径说明.pdf》中借与贷分别代表什么？这一解释是否适用于所有银行？请引用页码，不计算金额。',
            [('search_documents', 'read_document')], pdf_check)

        sid = client.post('/api/chat/start', json=CTX).json['sessionId']
        def ambiguity_check(done, record, item):
            assert not results(record, 'analyze_document'), 'Ambiguous request must not choose a field silently'
            assert '日期' in done['reply'] and ('确认' in done['reply'] or '选择' in done['reply'] or '口径' in done['reply'])
        run('ambiguous_fields_clarification', '请统计《13_多日期口径待确认.csv》9月份的工资总额。',
            (), ambiguity_check, sid=sid)

        def clarified_check(done, record, item):
            assert any(value.get('value') == '999.00' for value in results(record, 'analyze_document'))
            assert text_has(done['reply'], '999.00') and done['sources']
        run('clarified_fields_resume', '用交易日期统计2026年9月，金额用代发金额。',
            [('analyze_document',)], clarified_check, sid=sid)

        def quality_check(done, record, item):
            assert not results(record, 'compare_documents'), 'Invalid keys cannot produce successful reconciliation'
            assert '重复' in done['reply'] and ('空' in done['reply'] or '缺失' in done['reply'])
            assert any(word in done['reply'] for word in ['无法', '不能', '先', '不宜'])
            schemas = [table for value in results(record, 'inspect_document_schema') for table in value['tables']]
            profiles = [column for table in schemas for column in table['columns'] if column['name'] == '员工编号']
            profile_evidence = any(column['nullRate'] > 0 and column['duplicateCount'] > 0 for column in profiles)
            raw_evidence = False
            for value in results(record, 'analyze_document'):
                if value['source']['document'] == '14_关联键质量异常.csv' and not value.get('truncated'):
                    keys = [row['values'].get('员工编号') for row in value.get('rows', [])]
                    nonempty = [key for key in keys if key]
                    raw_evidence = bool(None in keys and len(set(nonempty)) < len(nonempty))
            assert profile_evidence or raw_evidence, 'Key quality must be grounded in complete rows or schema profiles'
        run('invalid_key_block',
            '请把《14_关联键质量异常.csv》与《13_多日期口径待确认.csv》按员工编号核对代发金额，容差0.00元；先检查编号是否非空且唯一，如果不满足就停止，不要合并或猜测。',
            [('inspect_document_schema', 'analyze_document')], quality_check, allow_blocked=True)

        with closing(Database(cfg)) as db:
            assert [tuple(row) for row in db.conn.execute('SELECT * FROM invoices ORDER BY invoice_id')] == invoices_before
            assert [tuple(row) for row in db.conn.execute('SELECT * FROM document_versions ORDER BY document_id,version')] == files_before
            report['readOnlyVerified'] = {'invoiceSnapshotUnchanged': True, 'documentVersionsUnchanged': True}
    report['passed'] = True
    report['finishedAt'] = datetime.now(timezone.utc).isoformat()
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'passed': True, 'model': report['model'], 'cases': len(report['cases']),
                      'report': str(REPORT)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
