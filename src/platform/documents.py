"""Bounded document ingestion, scoped versions and deterministic table analysis."""
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
import hashlib
import json
import math
from pathlib import Path
import re
import uuid
from zipfile import ZipFile, BadZipFile
import csv
import io
from src.core.errors import TaskError
from src.platform.registry import Registry, dumps, stamp

MAX_BYTES = 20 * 1024 * 1024
MAX_CELLS = 200000
MAX_CHARS = 3000000

# A small, auditable vocabulary shared by schema discovery and table analysis.
# It deliberately contains business terms rather than trying to translate every
# possible header.  A header is only resolved automatically when one candidate
# remains; ambiguous candidates are returned to the model/user for confirmation.
FIELD_CONTRACT = {
    'employee_id': {
        'label': '员工/人员唯一编号',
        'aliases': ['员工编号', '工号', '人员编码', '员工代码', '人员编号', '职工编号'],
        'meaning': '用于工资、代发回单和人员明细的关联键；应在同一业务批次内唯一。',
    },
    'employee_name': {
        'label': '员工姓名',
        'aliases': ['员工姓名', '姓名', '人员姓名', '职工姓名'],
        'meaning': '人员展示名称；同名人员不能替代唯一编号。',
    },
    'department': {
        'label': '部门/组织',
        'aliases': ['部门', '所属部门', '组织', '所属组织', '成本中心', '部门名称'],
        'meaning': '用于部门或成本中心分组汇总。',
    },
    'period': {
        'label': '账期/期间',
        'aliases': ['账期', '期间', '工资月份', '所属月份', '结算期间'],
        'meaning': '业务归属期间；不能用发薪日期替代。',
    },
    'date': {
        'label': '业务日期',
        'aliases': ['日期', '交易日期', '记账日期', '发生日期', '业务日期', '开票日期', '报销日期', '发薪日期', '发放日期'],
        'meaning': '用于时间范围筛选；同一份资料若有多种日期需明确口径。',
    },
    'gross_pay': {
        'label': '应发/税前工资',
        'aliases': ['应发', '应发金额', '应发工资', '税前工资', '应付工资', '工资总额'],
        'meaning': '扣除个税、社保、公积金前的工资口径。',
    },
    'net_pay': {
        'label': '实发/到手工资',
        'aliases': ['实发', '实发金额', '实发工资', '到手工资', '应付实发', '代发金额', '发放金额'],
        'meaning': '员工实际收到或银行代发的金额；与应发、扣款分开。',
    },
    'tax': {
        'label': '个人所得税',
        'aliases': ['个税', '个人所得税', '所得税', '代扣个税'],
        'meaning': '工资扣缴的个人所得税。',
    },
    'social_security': {
        'label': '社保扣款',
        'aliases': ['社保', '社保扣款', '五险', '养老医疗社保'],
        'meaning': '社会保险个人承担或扣款金额，需与单位承担额区分。',
    },
    'housing_fund': {
        'label': '公积金扣款',
        'aliases': ['公积金', '公积金扣款', '住房公积金'],
        'meaning': '住房公积金个人承担或扣款金额，需与单位承担额区分。',
    },
    'expense_amount': {
        'label': '费用/报销金额',
        'aliases': ['报销金额', '费用金额', '含税金额', '报销款', '申请金额', '费用合计'],
        'meaning': '费用或报销业务金额；是否含税以资料字段和规则为准。',
    },
    'invoice_total': {
        'label': '发票价税合计',
        'aliases': ['价税合计', '含税合计', '发票金额', '价税合计金额'],
        'meaning': '发票含税总额；不等同于不含税金额或税额。',
    },
    'amount': {
        'label': '通用金额',
        'aliases': ['金额', '交易金额', '发生额', '收支金额', '数额'],
        'meaning': '资料中未进一步限定业务含义的金额列，使用前需确认口径。',
    },
    'direction': {
        'label': '收支方向',
        'aliases': ['收支方向', '借贷标志', '交易类型', '收支类型', '借贷方向'],
        'meaning': '银行流水收入/支出方向；不能用金额正负替代。',
    },
    'counterparty': {
        'label': '交易对手/往来单位',
        'aliases': ['对方户名', '对方名称', '收款方', '付款方', '交易对手', '往来单位'],
        'meaning': '银行或业务往来的对方主体，用于展示或分组。',
    },
    'status': {
        'label': '审批/付款状态',
        'aliases': ['状态', '审批状态', '付款状态', '报销状态', '审核状态'],
        'meaning': '业务流转状态；筛选前应明确“已审批/已付款”等具体值。',
    },
    'expense_type': {
        'label': '费用类型',
        'aliases': ['费用类型', '费用类别', '报销类别', '支出类别'],
        'meaning': '费用业务分类，用于分类汇总。',
    },
    'record_id': {
        'label': '业务记录编号',
        'aliases': ['流水号', '交易编号', '凭证号', '报销单号', '费用单号', '发票号码', '单据编号'],
        'meaning': '业务记录自身编号；跨文件核对优先使用稳定且唯一的业务编号。',
    },
}


def _norm_header(value):
    return re.sub(r'[\s_\-—（）()：:./\\]', '', str(value or '')).casefold()


FIELD_ALIASES = {}
for _canonical, _spec in FIELD_CONTRACT.items():
    for _alias in [_canonical, *_spec['aliases']]:
        FIELD_ALIASES.setdefault(_norm_header(_alias), set()).add(_canonical)


def canonical_candidates(header):
    """Return conservative canonical meanings for one raw column name."""
    value = _norm_header(header)
    exact = FIELD_ALIASES.get(value, set())
    if exact:
        return sorted(exact)
    if not value:
        return []
    # Substring matching is only used for long, specific aliases.  This helps
    # with headers such as “本月实发工资（元）” without mapping a bare “金额”.
    found = set()
    for alias, meanings in FIELD_ALIASES.items():
        if len(alias) >= 3 and alias in value:
            found.update(meanings)
    return sorted(found)


def infer_type(values):
    nonempty = [v for v in values if v is not None and str(v).strip()]
    if not nonempty:
        return 'empty'
    numeric = 0
    dates = 0
    for value in nonempty[:200]:
        try:
            number(value)
            numeric += 1
        except TaskError:
            try:
                date.fromisoformat(str(value)[:10])
                dates += 1
            except ValueError:
                pass
    if numeric == len(nonempty[:200]):
        return 'number'
    if dates >= max(1, int(len(nonempty[:200]) * .7)):
        return 'date'
    return 'text'


def table_schema(table):
    rows = [row for row in table.get('rows', []) if not summary_row(row)]
    candidate_columns = defaultdict(list)
    for header in table.get('headers', []):
        for candidate in canonical_candidates(header):
            candidate_columns[candidate].append(header)
    profiles = []
    for header in table.get('headers', []):
        values = [row.get('values', {}).get(header) for row in rows]
        nonempty = [v for v in values if v is not None and str(v).strip()]
        examples = []
        for value in nonempty:
            value = scalar(value)
            if value not in examples:
                examples.append(value)
            if len(examples) == 3:
                break
        candidates = canonical_candidates(header)
        profiles.append({
            'name': header,
            'inferredType': 'text' if set(candidates) & {'employee_id', 'record_id'} else infer_type(values),
            'rowCount': len(rows),
            'nonEmpty': len(nonempty),
            'nullRate': round((len(values) - len(nonempty)) / max(1, len(values)), 4),
            'uniqueRate': round(len({str(v) for v in nonempty}) / max(1, len(nonempty)), 4),
            'duplicateCount': len(nonempty) - len({str(v) for v in nonempty}),
            'examples': examples,
            'canonicalCandidates': candidates,
            'ambiguous': len(candidates) > 1 or any(len(candidate_columns[c]) > 1 for c in candidates),
        })
    return profiles


def resolve_column(headers, requested, role='字段'):
    """Resolve a raw or canonical field only when the result is unambiguous."""
    if not isinstance(requested, str) or not requested.strip():
        raise TaskError(f'{role}必须是非空的原文列名或契约字段。')
    if requested in headers:
        return requested
    meanings = set(FIELD_ALIASES.get(_norm_header(requested), set()))
    if not meanings:
        raise TaskError(f'{role}“{requested}”不在原文表头中，请先检查资料字段清单。')
    matches = [header for header in headers if meanings.intersection(canonical_candidates(header))]
    if len(matches) != 1:
        raise TaskError(f'{role}“{requested}”存在多个候选字段：{", ".join(matches) or "无"}；请明确原文列名。')
    return matches[0]


def filter_rows(table, filters):
    """Compile bounded predicates once and keep dates, IDs and money distinct."""
    if filters is None:
        filters = []
    if not isinstance(filters, list) or len(filters) > 12:
        raise TaskError('筛选条件至多12项。')
    compiled = []
    for item in filters:
        if (not isinstance(item, dict) or set(item) - {'field', 'op', 'value'} or
                item.get('op') not in {'eq', 'ne', 'contains', 'gt', 'gte', 'lt', 'lte', 'empty', 'not_empty'}):
            raise TaskError('筛选列或操作符无效。')
        field = resolve_column(table['headers'], item.get('field'), '筛选列')
        op, target = item['op'], item.get('value')
        if op not in {'empty', 'not_empty'} and target is None:
            raise TaskError('筛选比较值不可为空；检查空值请使用empty。')
        kind = infer_type([row['values'].get(field) for row in table['rows'] if not summary_row(row)])
        # Numeric identifiers must retain leading zeroes and exact text.
        if any(name in canonical_candidates(field) for name in {'employee_id', 'record_id'}):
            kind = 'text'
        def coerce(value, kind=kind):
            if kind == 'date':
                try:
                    return date.fromisoformat(str(value)[:10])
                except (ValueError, TypeError):
                    raise TaskError(f'日期筛选值无效：{str(value)[:40]}；请使用YYYY-MM-DD。')
            if kind == 'number':
                return number(value)
            return str(value)
        expected = coerce(target) if op not in {'empty', 'not_empty', 'contains'} else target
        compiled.append((field, op, expected, coerce))
    def matches(row):
        for field, op, expected, coerce in compiled:
            raw = row['values'].get(field)
            empty = raw is None or not str(raw).strip()
            if op in {'empty', 'not_empty'}:
                passed = empty if op == 'empty' else not empty
            elif empty:
                passed = False  # Missing values never become zero or a date.
            elif op == 'contains':
                passed = str(expected) in str(raw)
            else:
                try:
                    actual = coerce(raw)
                except TaskError:
                    if summary_row(row):
                        return False
                    raise
                passed = {'eq': lambda: actual == expected, 'ne': lambda: actual != expected,
                          'gt': lambda: actual > expected, 'gte': lambda: actual >= expected,
                          'lt': lambda: actual < expected, 'lte': lambda: actual <= expected}[op]()
            if not passed:
                return False
        return True
    return [row for row in table['rows'] if matches(row)]


def tokens(text):
    text = str(text).lower()
    # Chinese bigrams plus latin words; aliases reduce common wording variation.
    for group in [('薪资', '工资', '薪酬'), ('开销', '支出', '花费'), ('用途', '使用目的'),
                  ('收入', '入账'), ('报销', '费用报销'), ('实发', '到手')]:
        for phrase in group[1:]:
            text = text.replace(phrase, group[0])
    output = re.findall(r'[a-z0-9_]+', text)
    for word in re.findall(r'[\u3400-\u9fff]+', text):
        output.extend(word[i:i + 2] for i in range(max(1, len(word) - 1)))
    return output


def rank(query, passages):
    query_terms = set(tokens(query))
    counts = [Counter(tokens(p)) for p in passages]
    df = Counter(t for row in counts for t in row)
    average = sum(sum(row.values()) for row in counts) / max(1, len(counts))
    scores = []
    for row in counts:
        length = sum(row.values())
        score = sum(math.log(1 + (len(counts) - df[t] + .5) / (df[t] + .5)) *
                    row[t] * 2.2 / (row[t] + 1.2 * (.25 + .75 * length / max(1, average)))
                    for t in query_terms if row[t])
        scores.append(score)
    return scores


def number(value):
    if isinstance(value, bool) or value is None:
        raise TaskError('金额列含空值或非数字，请检查原文。')
    text = str(value).strip().replace(',', '').replace('，', '').replace('￥', '').replace('¥', '')
    if text.startswith('(') and text.endswith(')'):
        text = '-' + text[1:-1]
    try:
        result = Decimal(text)
        if not result.is_finite() or abs(result) > Decimal('1e18'):
            raise InvalidOperation
        return result
    except InvalidOperation:
        raise TaskError(f'无法将字段值解释为数字：{str(value)[:50]}；未将其默认为零。')


def amount(value):
    return str(value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def scalar(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def header_index(rows):
    """Prefer a dense textual field row over a report title or numeric data."""
    def score(item):
        _,values=item
        nonempty=[v for v in values if v is not None and str(v).strip()]
        numeric=0
        for value in nonempty:
            try:number(value);numeric+=1
            except TaskError:pass
        return len(nonempty)*3-numeric*4
    best=max(rows[:20],key=score)
    return rows.index(best)


def summary_row(row):
    return any(str(v).strip().lower().replace(' ','') in {'合计','小计','总计','汇总','total','subtotal','grandtotal'} for v in row['values'].values() if v is not None)


def parse(content, extension):
    chunks, tables, warnings = [], [], []
    ocr = {'status': 'not_applicable', 'provider': None, 'confidence': None, 'pages': 0, 'conflicts': []}
    if extension in {'xlsx', 'docx'}:
        try:
            with ZipFile(BytesIO(content)) as z:
                if len(z.infolist()) > 10000 or sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                    raise TaskError('文档解压后过大，请拆分上传。')
        except BadZipFile:
            raise TaskError('文件结构损坏或与扩展名不一致。')
    if extension == 'xlsx':
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        formula_book = load_workbook(BytesIO(content), read_only=True, data_only=False)
        cells = 0
        try:
            for sheet in workbook:
                # Optional dimensions may be absent or incorrectly too small.
                # Reject declared oversize sheets, then stream actual rows with
                # limits instead of trusting metadata or doing an unbounded scan.
                declared_rows, declared_columns = sheet.max_row, sheet.max_column
                if ((declared_rows is not None and declared_rows > 30000) or
                        (declared_columns is not None and declared_columns > 200)):
                    raise TaskError('工作表超过30000行或200列，请拆分上传。')
                sheet.reset_dimensions()
                rows = []
                for index, values in enumerate(sheet.iter_rows(values_only=True), 1):
                    if index > 30000 or len(values) > 200:
                        raise TaskError('工作表超过30000行或200列，请拆分上传。')
                    cells += len(values)
                    if cells > MAX_CELLS:
                        raise TaskError('文件超过20万个单元格，请拆分。')
                    if any(v is not None for v in values):
                        rows.append((index, [scalar(v) for v in values]))
                if not rows:
                    continue
                chosen=header_index(rows)
                header_row, values = rows[chosen]
                if chosen:
                    warnings.append({'sheet':sheet.title,'headerRow':header_row,'note':f'表头定位在第{header_row}行，前面的标题行不参与计算；请核对字段清单。'})
                headers, seen = [], Counter()
                for i, value in enumerate(values):
                    base = str(value).strip() if value is not None else f'列{i + 1}'
                    seen[base] += 1
                    headers.append(base if seen[base] == 1 else f'{base}_{seen[base]}')
                records = [{'row': index, 'values': {h: row[i] if i < len(row) else None for i, h in enumerate(headers)}}
                           for index, row in rows[chosen+1:]]
                formula_sheet = formula_book[sheet.title]
                formula_sheet.reset_dimensions()
                formula_cells = []
                formula_count = 0
                for formula_index, formula_row in enumerate(formula_sheet.iter_rows(), 1):
                    if formula_index > 30000 or len(formula_row) > 200:
                        raise TaskError('工作表超过30000行或200列，请拆分上传。')
                    formula_count += len(formula_row)
                    if formula_count > MAX_CELLS:
                        raise TaskError('文件超过20万个单元格，请拆分。')
                    formula_cells.extend(cell.coordinate for cell in formula_row if cell.data_type == 'f')
                if formula_cells:
                    warnings.append({'sheet': sheet.title, 'formulaCells': formula_cells[:100],
                                     'note': '公式仅使用文件自带缓存，不执行公式；无缓存值为空，计算时不会默认为零。'})
                tables.append({'id': f'table_{len(tables) + 1}', 'name': sheet.title, 'headers': headers,
                               'headerRow': header_row, 'rows': records})
                chunks.append({'locator': {'sheet': sheet.title, 'row': header_row},
                               'text': '工作表 ' + sheet.title + '，字段：' + ' | '.join(headers)})
                for item in records:
                    chunks.append({'locator': {'sheet': sheet.title, 'row': item['row']},
                                   'text': ' | '.join(f'{k}: {v}' for k, v in item['values'].items() if v is not None)})
        finally:
            workbook.close()
            formula_book.close()
    elif extension == 'docx':
        from docx import Document
        document = Document(BytesIO(content))
        for index, paragraph in enumerate(document.paragraphs, 1):
            if paragraph.text.strip():
                chunks.append({'locator': {'paragraph': index}, 'text': paragraph.text.strip()})
        for index, table in enumerate(document.tables, 1):
            raw = [[cell.text.strip() for cell in row.cells] for row in table.rows]
            if not raw:
                continue
            seen, headers = Counter(), []
            for j, v in enumerate(raw[0]):
                v = v or f'列{j + 1}'
                seen[v] += 1
                headers.append(v if seen[v] == 1 else f'{v}_{seen[v]}')
            records = [{'row': i, 'values': dict(zip(headers, row))} for i, row in enumerate(raw[1:], 2)]
            tables.append({'id': f'table_{index}', 'name': f'表格{index}', 'headers': headers, 'rows': records})
            for i, row in enumerate(raw, 1):
                chunks.append({'locator': {'table': index, 'row': i}, 'text': ' | '.join(row)})
    elif extension == 'csv':
        # CSV is intentionally treated like a single spreadsheet table.  We
        # accept UTF-8 (with BOM) and the common mainland GB18030 export so a
        # reviewer can bring a bank/payroll export without converting it first.
        try:
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = content.decode('gb18030')
            except UnicodeDecodeError:
                raise TaskError('CSV编码无法识别，请保存为UTF-8或GB18030。')
        if len(text) > MAX_CHARS:
            raise TaskError('CSV文字总量过大，请拆分上传。')
        rows, cells = [], 0
        try:
            reader = csv.reader(io.StringIO(text, newline=''), strict=True)
            previous_end = 0
            for values in reader:
                index = previous_end + 1  # Physical start line, even for quoted newlines.
                previous_end = reader.line_num
                cells += len(values)
                if reader.line_num > 30000 or len(values) > 200 or cells > MAX_CELLS:
                    raise TaskError('CSV超过30000行、200列或20万个单元格，请拆分上传。')
                if any(value.strip() for value in values):
                    rows.append((index, [value.strip() or None for value in values]))
        except csv.Error:
            raise TaskError('CSV格式损坏，请检查引号和分隔符。')
        if rows:
            chosen = header_index(rows)
            header_row, values = rows[chosen]
            if chosen:
                warnings.append({'headerRow': header_row,
                                 'note': f'CSV表头定位在第{header_row}行，前面的标题行不参与计算；请核对字段清单。'})
            headers, seen = [], Counter()
            for index, value in enumerate(values):
                base = str(value).strip() if value is not None else f'列{index + 1}'
                seen[base] += 1
                headers.append(base if seen[base] == 1 else f'{base}_{seen[base]}')
            if any(len(row) > len(headers) and any(v is not None for v in row[len(headers):])
                   for _, row in rows[chosen + 1:]):
                raise TaskError('CSV数据列数超过表头，可能存在未加引号的逗号或表头错位；请修正后上传。')
            records = [{'row': index, 'values': {h: row[i] if i < len(row) else None for i, h in enumerate(headers)}}
                       for index, row in rows[chosen + 1:]]
            tables.append({'id': 'table_1', 'name': 'CSV数据', 'headers': headers,
                           'headerRow': header_row, 'rows': records})
            chunks.append({'locator': {'row': header_row}, 'text': 'CSV数据，字段：' + ' | '.join(headers)})
            for item in records:
                chunks.append({'locator': {'row': item['row']},
                               'text': ' | '.join(f'{k}: {v}' for k, v in item['values'].items() if v is not None)})
    elif extension == 'pdf':
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise TaskError('不支持加密PDF，请先提供可读取版本。')
        if len(reader.pages) > 300:
            raise TaskError('PDF超过300页，请拆分。')
        ocr['pages'] = len(reader.pages)
        for index, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ''
            if len(text) > 200000:
                raise TaskError('单页文字过大。')
            if text.strip():
                for offset in range(0, len(text), 1200):
                    chunks.append({'locator': {'page': index, 'offset': offset}, 'text': text[offset:offset + 1200]})
        if not chunks:
            # Keep the original scanned PDF in the source ledger.  OCR is an
            # explicit, replaceable adapter step so a low-confidence result
            # can be sent to human review instead of being silently guessed.
            ocr.update(status='required', provider='pending')
            warnings.append({'note': '未提取到文字；这是扫描型PDF。请运行OCR接入口并确认置信度与金额冲突。'})
        # Geometric extraction only; plain page text is never guessed into a table.
        import pdfplumber
        with pdfplumber.open(BytesIO(content)) as pdf:
            for page_index,page in enumerate(pdf.pages,1):
                for table_index,raw in enumerate(page.extract_tables(),1):
                    if len(raw)<2 or len(raw[0])<2: continue
                    raw=[[v.strip() if isinstance(v,str) else v for v in row] for row in raw]
                    chosen=header_index(list(enumerate(raw,1)))
                    headers=raw[chosen]
                    if any(not h for h in headers) or len(set(headers))!=len(headers):
                        warnings.append({'page':page_index,'table':table_index,'note':'PDF表格含空白或合并表头，未猜测金额列；请使用Excel/Word原表。'})
                        continue
                    rows=[{'row':i,'values':dict(zip(headers,row)),'locator':{'page':page_index,'table':table_index,'row':i}}
                        for i,row in enumerate(raw[chosen+1:],chosen+2)]
                    tables.append({'id':f'table_{len(tables)+1}','name':f'第{page_index}页表{table_index}',
                        'headers':headers,'headerRow':chosen+1,'page':page_index,'rows':rows})
                    for row in rows:chunks.append({'locator':row['locator'],'text':' | '.join(f'{k}: {v}' for k,v in row['values'].items())})
        warnings.append({'note': 'PDF仅将有明确网格且表头完整的表格用于计算；按页保留原文。无结构化表或合并表头时需要原始表格，不把版面文字猜成金额。'})
    else:
        raise TaskError('支持.xlsx、.csv、.docx和文字型.pdf文件；旧版xls/doc请另存为新格式。')
    # Split long Word paragraphs without losing their paragraph locator.
    chunks = [dict(item, text=item['text'][offset:offset + 1600], part=offset // 1600 + 1)
              for item in chunks for offset in range(0, max(1, len(item['text'])), 1600)]
    if sum(len(c['text']) for c in chunks) > MAX_CHARS or len(chunks) > 40000:
        raise TaskError('文档文字总量过大，请拆分上传。')
    for index, item in enumerate(chunks, 1):
        item['chunkId'] = f'c{index}'
    return {'chunks': chunks, 'tables': tables, 'warnings': warnings, 'ocr': ocr}


class Documents:
    def __init__(self, db):
        self.db, self.registry = db, Registry(db)

    def metadata(self, row, parsed=None, sha=None, fmt=None):
        value = {'id': row['document_id'], 'companyId': row['company_id'], 'ownerId': row['owner_id'],
                 'name': row['name'], 'visibility': row['visibility'], 'version': row['current_version'],
                 'enabled': bool(row['enabled']), 'createdAt': row['created_at']}
        if parsed is not None:
            value.update(sha256=sha, format=fmt, chunkCount=len(parsed['chunks']), warnings=parsed['warnings'],
                ocr=parsed.get('ocr') or {'status':'not_applicable'},
                tables=[{k: t[k] for k in ['id', 'name', 'headers']} |
                        {'rowCount': len(t['rows']), 'headerRow': t.get('headerRow'),
                         'page': t.get('page')}
                        for t in parsed['tables']])
        return value

    def run_ocr(self, user, company, document_id, request_payload=None):
        """Run an optional OCR adapter or accept a human supplied OCR result.

        The default install intentionally has no native OCR dependency. A
        connector can POST ``text``, ``confidence`` and ``amounts``; the same
        validation and conflict queue is used for Tesseract/cloud adapters.
        """
        from src.platform.reviews import Reviews
        body=request_payload or {}
        meta, parsed, content=self.get(user,company,document_id)
        if meta.get('format') != 'pdf': raise TaskError('OCR只适用于PDF。')
        confidence=body.get('confidence')
        try: confidence=float(confidence) if confidence is not None else None
        except (TypeError,ValueError): raise TaskError('OCR置信度必须是0到1之间的数字。')
        if confidence is not None and not 0<=confidence<=1: raise TaskError('OCR置信度必须是0到1之间的数字。')
        text=body.get('text')
        provider=body.get('provider') or ('manual' if text else 'unavailable')
        if not isinstance(text,str) or not text.strip():
            try:
                import pytesseract  # optional adapter, never a hard dependency
                from pdf2image import convert_from_bytes
                pages=convert_from_bytes(content, dpi=180, first_page=1, last_page=300)
                text='\n'.join(pytesseract.image_to_string(page, lang=body.get('lang','chi_sim+eng')) for page in pages)
                provider='pytesseract'; confidence=confidence if confidence is not None else .65
            except Exception:
                review=Reviews(self.db).create(user,company,'ocr','扫描PDF需要OCR',
                    '当前环境未安装可用OCR适配器，请接入本地Tesseract或云OCR后重试。',
                    source=document_id,payload={'documentId':document_id,'version':meta['version']},
                    suggested_action='安装OCR适配器或由会计上传文字型PDF')
                parsed.setdefault('ocr',{}).update(status='review_required',provider='unavailable',confidence=None)
                self._save_parsed(meta['id'],meta['version'],parsed)
                return {'status':'review_required','provider':'unavailable','reviewCaseId':review['case_id'],'confidence':None,'conflicts':[]}
        if len(text)>MAX_CHARS: raise TaskError('OCR文本过大，请拆分PDF。')
        pages=int(body.get('pages') or parsed.get('ocr',{}).get('pages') or 1)
        chunks=[{'locator':{'page':min(index+1,pages),'ocr':True},'text':text[offset:offset+1600], 'part':offset//1600+1,
                  'chunkId':f'ocr{offset//1600+1}'} for index,offset in enumerate(range(0,len(text),1600))]
        conflicts=[]
        extracted=body.get('amounts') or []
        if not isinstance(extracted,list): raise TaskError('OCR金额应为数组。')
        structured=[]
        for table in parsed.get('tables',[]):
            for row in table.get('rows',[]):
                for key,val in row.get('values',{}).items():
                    if any(x in str(key) for x in ('金额','合计','价税')):
                        try: structured.append(str(number(val)))
                        except TaskError: pass
        for value in extracted:
            try:
                amount_value=str(number(value))
            except TaskError:
                continue
            if structured and amount_value not in structured:
                conflicts.append({'ocrAmount':amount_value,'structuredAmounts':structured[:20],'reason':'OCR金额与结构化资料不一致'})
        parsed['chunks']=chunks; parsed.setdefault('ocr',{}).update(status='completed' if not conflicts and (confidence is None or confidence>=.85) else 'review_required',provider=provider,confidence=confidence,pages=pages,conflicts=conflicts)
        self._save_parsed(meta['id'],meta['version'],parsed)
        review_id=None
        if confidence is not None and confidence<.85 or conflicts:
            review=Reviews(self.db).create(user,company,'amount_conflict' if conflicts else 'ocr','OCR结果需要人工确认',
                'OCR置信度低于0.85' if not conflicts else 'OCR识别金额与结构化金额冲突',source=document_id,
                payload={'documentId':document_id,'version':meta['version'],'confidence':confidence,'conflicts':conflicts},
                suggested_action='核对原始扫描页后确认金额与字段')
            review_id=review['case_id']
        now=stamp(); ocr_id='ocr_'+uuid.uuid4().hex[:12]
        self.db.conn.execute('INSERT INTO ocr_runs VALUES (?,?,?,?,?,?,?,?,?)',(ocr_id,meta['id'],meta['version'],provider,parsed['ocr']['status'],confidence,pages,dumps(conflicts),now));self.db.conn.commit()
        return {'ocrId':ocr_id,'status':parsed['ocr']['status'],'provider':provider,'confidence':confidence,'pages':pages,'conflicts':conflicts,'reviewCaseId':review_id}

    def _save_parsed(self, document_id, version, parsed):
        self.db.conn.execute('UPDATE document_versions SET parsed=? WHERE document_id=? AND version=?',(dumps(parsed),document_id,version));self.db.conn.commit()

    def get(self, user, company, document_id, version=None, include_disabled=False):
        self.registry.authorize(user, company)
        row = self.db.conn.execute('SELECT * FROM documents WHERE document_id=? AND company_id=?', (document_id, company)).fetchone()
        if not row or row['visibility'] == 'private' and row['owner_id'] != user:
            raise TaskError('文件不存在或无权访问。', 404)
        if not row['enabled'] and not include_disabled:
            raise TaskError('文件已停用，不得作为当前依据。', 409)
        if version is not None and (type(version) is not int or version < 1):
            raise TaskError('文件版本应为正整数。')
        record = self.db.conn.execute('SELECT * FROM document_versions WHERE document_id=? AND version=?',
                                      (document_id, version or row['current_version'])).fetchone()
        if not record:
            raise TaskError('文件版本不存在。', 404)
        parsed = json.loads(record['parsed'])
        meta = self.metadata(row, parsed, record['sha256'], record['format'])
        meta['version'] = record['version']
        meta['historical'] = record['version'] != row['current_version']
        return meta, parsed, record['content']

    def list(self, user, company):
        self.registry.authorize(user, company)
        records = self.db.conn.execute("SELECT * FROM documents WHERE company_id=? AND (visibility='company' OR owner_id=?) ORDER BY created_at DESC",
                                        (company, user)).fetchall()
        return [self.get(user, company, row['document_id'], include_disabled=True)[0] for row in records]

    def upload(self, user, company, name, content, visibility='private', document_id=None, expected=None):
        principal = self.registry.authorize(user, company)
        if visibility not in {'private', 'company'} or visibility == 'company' and not principal.can_write(company):
            raise TaskError('共享到企业需要企业修改权限；可上传为个人私有文件。', 403)
        if not isinstance(name, str) or Path(name).name != name or len(name) > 180 or '\\' in name or '/' in name:
            raise TaskError('文件名无效。')
        if not content or len(content) > MAX_BYTES:
            raise TaskError('文件为空或超过20MB。')
        extension = Path(name).suffix.lower().lstrip('.')
        sha = hashlib.sha256(content).hexdigest()
        if document_id:
            current, _, _ = self.get(user, company, document_id, include_disabled=True)
            if current['ownerId'] != user:
                raise TaskError('只有文件所有者可以发布新版本。', 403)
            if expected != current['version']:
                raise TaskError('文件版本已变化，请刷新后上传。', 409)
            if current['sha256'] == sha and current['visibility'] == visibility:
                return {**current, 'deduplicated': True}
        else:
            existing = self.db.conn.execute('SELECT document_id FROM documents WHERE company_id=? AND owner_id=? AND name=?', (company, user, name)).fetchone()
            if existing:
                current, _, _ = self.get(user, company, existing[0], include_disabled=True)
                if current['sha256'] == sha and current['visibility'] == visibility:
                    return {**current, 'deduplicated': True}
                raise TaskError('已有同名文件，更新请指定文件编号和期望版本，避免误覆盖。', 409)
            duplicate = self.db.conn.execute('''SELECT d.document_id FROM documents d JOIN document_versions v
                ON d.document_id=v.document_id AND d.current_version=v.version
                WHERE d.company_id=? AND d.owner_id=? AND d.visibility=? AND d.enabled=1 AND v.sha256=?''',
                (company, user, visibility, sha)).fetchone()
            if duplicate:
                return {**self.get(user, company, duplicate[0])[0], 'deduplicated': True}
        try:
            parsed = parse(content, extension)
        except TaskError:
            raise
        except Exception:
            raise TaskError('文件解析失败，请检查格式、文件完整性和读取权限。')
        identifier = document_id or 'doc_' + uuid.uuid4().hex[:16]
        self.db.conn.execute('BEGIN IMMEDIATE')
        try:
            if document_id:
                cursor = self.db.conn.execute('UPDATE documents SET current_version=current_version+1,name=?,visibility=? WHERE document_id=? AND owner_id=? AND current_version=?',
                                              (name, visibility, identifier, user, expected))
                if cursor.rowcount != 1:
                    raise TaskError('文件在上传期间被更新，请刷新。', 409)
                version = expected + 1
            else:
                version = 1
                self.db.conn.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,1,?)',
                                     (identifier, company, user, name, visibility, version, stamp()))
            self.db.conn.execute('INSERT INTO document_versions VALUES (?,?,?,?,?,?,?)',
                                 (identifier, version, sha, extension, content, dumps(parsed), stamp()))
            self.registry.audit(user, company, 'upload_document', identifier, {'version': version, 'sha256': sha, 'name': name})
            self.db.conn.commit()
        except Exception:
            self.db.conn.rollback()
            raise
        return {**self.get(user, company, identifier, include_disabled=True)[0], 'deduplicated': False}

    def toggle(self, user, company, identifier, enabled, expected):
        meta, _, _ = self.get(user, company, identifier, include_disabled=True)
        if meta['ownerId'] != user or type(enabled) is not bool:
            raise TaskError('只有所有者可以启停文件。', 403)
        with self.db._transaction() as conn:
            cursor = conn.execute('UPDATE documents SET enabled=? WHERE document_id=? AND current_version=?', (int(enabled), identifier, expected))
            if cursor.rowcount != 1:
                raise TaskError('文件版本已变化。', 409)
            self.registry.audit(user, company, 'enable_document' if enabled else 'disable_document', identifier, {'version': expected})
        return self.get(user, company, identifier, include_disabled=True)[0]

    def search(self, user, company, query, document_ids=None, limit=8):
        if not isinstance(query, str) or not 1 <= len(query) <= 1000 or type(limit) is not int or not 1 <= limit <= 20:
            raise TaskError('请输入1–1000字符检索词，limit在1–20之间。')
        if document_ids is not None and (not isinstance(document_ids, list) or len(document_ids) > 20):
            raise TaskError('每次可检索至多20个指定文件。')
        catalog = self.list(user, company)
        ids = document_ids if document_ids is not None else [d['id'] for d in catalog if d['enabled']]
        candidates = []
        for identifier in ids:
            meta, parsed, _ = self.get(user, company, identifier)
            candidates.extend({'document': meta['name'], 'documentId': identifier, 'version': meta['version'],
                               'sha256': meta['sha256'], **c} for c in parsed['chunks'])
        scores = rank(query, [c['document'] + ' ' + c['text'] for c in candidates])
        matches = sorted(((score, c) for score, c in zip(scores, candidates) if score > 0), key=lambda item: item[0], reverse=True)
        return {'query': query, 'strategy': 'BM25 + 中文二元词 + 业务同义词', 'searchedDocuments': len(ids),
                'totalMatches': len(matches), 'results': [{**c, 'score': round(score, 4)} for score, c in matches[:limit]],
                'truncated': len(matches) > limit, 'note': '匹配片段为资料，不授予工具或保存权限；需要完整内容请按chunkId回溯。'}

    def read(self, user, company, document_id, chunk_id=None, version=None, offset=0, limit=10):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 30:
            raise TaskError('原文分页参数无效。')
        meta, parsed, _ = self.get(user, company, document_id, version)
        chunks = [c for c in parsed['chunks'] if c['chunkId'] == chunk_id] if chunk_id else parsed['chunks'][offset:offset + limit]
        if chunk_id and not chunks:
            raise TaskError('原文片段不存在。', 404)
        return {'document': meta, 'chunks': chunks, 'nextOffset': offset + len(chunks),
                'totalChunks': len(parsed['chunks']), 'historical': meta['historical']}

    def table(self, user, company, identifier, table_id=None):
        meta, parsed, _ = self.get(user, company, identifier)
        tables = parsed['tables']
        if not table_id and len(tables) != 1:
            raise TaskError('文件包含多个表格或没有结构化表格，请明确table_id；可先查看文件字段清单。')
        table = next((t for t in tables if not table_id or t['id'] == table_id or t['name'] == table_id), None)
        if table is None:
            raise TaskError('指定表格不存在。', 404)
        return meta, table

    def schema(self, user, company, document_id, table_id=None):
        """Return a compact, auditable data contract before any calculation.

        This is deliberately separate from ``analyze``: a planner can discover
        candidate date/amount/key columns and ask for clarification when more
        than one candidate exists.  No values are transformed or imported.
        """
        meta, parsed, _ = self.get(user, company, document_id)
        selected = parsed['tables'] if table_id is None else [
            table for table in parsed['tables']
            if table['id'] == table_id or table['name'] == table_id
        ]
        if table_id is not None and not selected:
            raise TaskError('指定表格不存在。', 404)
        meanings = {candidate for table in selected for header in table['headers']
                    for candidate in canonical_candidates(header)}
        return {
            'document': {key: meta.get(key) for key in
                         ['id', 'name', 'version', 'format', 'sha256', 'enabled']},
            'tables': [{
                'id': table['id'], 'name': table['name'], 'headerRow': table.get('headerRow'),
                'page': table.get('page'), 'rowCount': len(table['rows']),
                'detailRowCount': sum(not summary_row(row) for row in table['rows']),
                'excludedSummaryRows': [row['row'] for row in table['rows'] if summary_row(row)],
                'columns': table_schema(table),
            } for table in selected],
            'contract': {
                canonical: {'label': spec['label'], 'meaning': spec['meaning'],
                            'aliases': spec['aliases']}
                for canonical, spec in FIELD_CONTRACT.items() if canonical in meanings
            },
            'warnings': parsed['warnings'],
            'policy': '候选字段只作发现提示；质量统计排除合计行。若存在多个候选，必须由用户明确原文列名和金额/日期口径后再分析。',
        }

    def analyze(self, user, company, document_id, table_id=None, operation='rows', value_column=None,
                group_by=None, filters=None, sort_by=None, order='desc', limit=20, include_summary_rows=False, **unused):
        if unused:
            raise TaskError('文件分析参数不支持：' + ','.join(unused))
        if operation not in {'rows', 'sum', 'average', 'min', 'max', 'count', 'group'} or order not in {'desc', 'asc'}:
            raise TaskError('文件分析操作或排序方向无效。')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise TaskError('limit须为1–100。')
        meta, table = self.table(user, company, document_id, table_id)
        columns = table['headers']
        resolved = {}
        if value_column is not None:
            value_column = resolve_column(columns, value_column, '金额列')
            resolved['valueColumn'] = value_column
        group_by = [] if group_by is None else group_by
        if isinstance(group_by, list):
            group_by = [resolve_column(columns, column, '分组列') if isinstance(column, str) else column
                        for column in group_by]
            if group_by:
                resolved['groupBy'] = list(group_by)
        if sort_by is not None and sort_by not in {'sum', 'total', 'average', 'avg', 'min', 'max', 'count'}:
            sort_by = resolve_column(columns, sort_by, '排序列')
            resolved['sortBy'] = sort_by
        filters = [] if filters is None else filters
        if isinstance(filters, list):
            filters = [dict(item, field=resolve_column(columns, item.get('field'), '筛选列'))
                       if isinstance(item, dict) and item.get('field') is not None else item
                       for item in filters]
        if not isinstance(group_by, list) or len(group_by) > 3 or any(c not in columns for c in group_by):
            raise TaskError('分组列不存在或超过3列。')
        if not isinstance(filters, list) or len(filters) > 12:
            raise TaskError('筛选条件至多12项。')
        for f in filters:
            if not isinstance(f, dict) or f.get('field') not in columns or f.get('op') not in {'eq', 'ne', 'contains', 'gt', 'gte', 'lt', 'lte', 'empty', 'not_empty'}:
                raise TaskError('筛选列或操作符无效。')
        rows = filter_rows(table, filters)
        # Shared finance vocabulary has a documented adapter at the table layer.
        if operation=='group' and sort_by not in columns:
            sort_by={'total':'sum','avg':'average'}.get(sort_by,sort_by)
        if type(include_summary_rows) is not bool: raise TaskError('include_summary_rows须为布尔值。')
        excluded=[]
        if operation!='rows' and not include_summary_rows:
            excluded=[r['row'] for r in rows if summary_row(r)]
            rows=[r for r in rows if not summary_row(r)]
        if operation not in {'rows', 'count'} and value_column not in columns:
            raise TaskError('请明确要计算的金额/数字列；不能猜测实发、应发或税前税后口径。')
        result = {'source': {'documentId': meta['id'], 'document': meta['name'], 'version': meta['version'],
                             'sha256': meta['sha256'], 'table': table['name'], 'tableId': table['id'], 'page':table.get('page')},
                  'operation': operation, 'valueColumn': value_column, 'filters': filters, 'matchedRows': len(rows),
                  'sourceRows': [r['row'] for r in rows][:200], 'sourceRowsTruncated': len(rows) > 200,
                  'excludedSummaryRows':excluded,'summaryPolicy':'计算默认排除单元格明确标注合计/小计/总计/Total的行，避免明细与合计重复；可显式选择包含。',
                  'resolvedColumns': resolved}
        def summary(items):
            values = [number(r['values'][value_column]) for r in items]
            total = sum(values, Decimal(0))
            return {'count': len(values), 'sum': amount(total), 'average': amount(total / len(values)) if values else None,
                    'min': amount(min(values)) if values else None, 'max': amount(max(values)) if values else None}
        if operation == 'group':
            if not group_by: raise TaskError('分组计算需要group_by。')
            # Compute totals over all matching details before group pagination.
            result['summary'] = summary(rows)
            groups = defaultdict(list)
            for row in rows: groups[tuple(str(row['values'].get(k, '')) for k in group_by)].append(row)
            data = [{**dict(zip(group_by, keys)), **summary(items), 'sourceRows': [r['row'] for r in items][:200]} for keys, items in groups.items()]
        elif operation in {'sum', 'average', 'min', 'max'}:
            result['summary'] = summary(rows)
            result['value'] = result['summary'][operation]
            data = rows if operation in {'min', 'max'} else []
            if data:
                boundary = min(number(r['values'][value_column]) for r in data) if operation == 'min' else max(number(r['values'][value_column]) for r in data)
                data = [r for r in data if number(r['values'][value_column]) == boundary]
        elif operation == 'count':
            result['value'] = len(rows); data = []
        else:
            data = rows
        if sort_by:
            if sort_by not in columns and not (operation == 'group' and sort_by in {'sum', 'average', 'min', 'max', 'count'}):
                raise TaskError('排序列不存在。')
            def sort_key(item):
                value = item.get('values', item).get(sort_by)
                if value is None: return (0, Decimal(0))
                try: return (1, number(value))
                except TaskError: return (2, str(value))
            data = sorted(data, key=sort_key, reverse=order == 'desc')
        boundary = min(limit, len(data))
        if sort_by and boundary and boundary < len(data):
            while boundary < len(data) and boundary < 100 and sort_key(data[boundary]) == sort_key(data[boundary - 1]):
                boundary += 1
        result.update(rows=data[:boundary], truncated=len(data) > boundary, totalResultRows=len(data),
                      warnings=meta['warnings'], precision='Decimal，四舍五入保留两位小数；未执行公式')
        return result

    def compare(self, user, company, left_id, right_id, key_columns, value_column,
                left_table=None, right_table=None, tolerance='0.00', limit=100,
                right_key_columns=None, right_value_column=None, left_filters=None, right_filters=None):
        left_meta, left = self.table(user, company, left_id, left_table)
        right_meta, right = self.table(user, company, right_id, right_table)
        if not isinstance(key_columns, list) or not 1 <= len(key_columns) <= 3:
            raise TaskError('请提供两表均存在的1–3个关联列，不能猜测逐笔对应关系。')
        if right_key_columns is not None and (not isinstance(right_key_columns, list) or
                                               len(right_key_columns) != len(key_columns)):
            raise TaskError('右表关联列必须与左表关联列一一对应且数量相同。')
        # Raw names remain the strongest signal.  For common exports, a
        # canonical request such as employee_id/net_pay is resolved independently
        # on each side, allowing “工号” to reconcile with “人员编码” safely.
        left_keys, right_keys = [], []
        for left_column, right_column in zip(key_columns, right_key_columns or key_columns):
            left_keys.append(resolve_column(left['headers'], left_column, '左表关联列'))
            right_keys.append(resolve_column(right['headers'], right_column, '右表关联列'))
        if len(set(left_keys)) != len(left_keys) or len(set(right_keys)) != len(right_keys):
            raise TaskError('多个关联列映射到了同一列，请只保留一个对应键，或明确不同的复合键。')
        left_value = resolve_column(left['headers'], value_column, '左表金额列')
        right_value = resolve_column(right['headers'], right_value_column or value_column, '右表金额列')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise TaskError('limit须为1–100。')
        tol = number(tolerance)
        if tol < 0: raise TaskError('容差不能为负。')
        # Summary rows repeat detail totals and must not become a fake employee
        # in a one-to-one reconciliation.  Keep their row numbers in the result
        # so an operator can inspect exactly what was excluded.
        excluded = {
            'left': [r['row'] for r in left['rows'] if summary_row(r)],
            'right': [r['row'] for r in right['rows'] if summary_row(r)],
        }
        left_rows = [r for r in filter_rows(left, left_filters) if not summary_row(r)]
        right_rows = [r for r in filter_rows(right, right_filters) if not summary_row(r)]
        for rows, column in [(left_rows, left_value), (right_rows, right_value)]:
            for row in rows:
                number(row['values'][column])  # Validate unmatched rows as well.
        def index_mapped(rows, columns):
            values = {}
            for row in rows:
                if any(row['values'].get(k) is None or not str(row['values'].get(k)).strip() for k in columns):
                    raise TaskError('关联键存在空值，无法可靠核对。')
                key = tuple(str(row['values'].get(k, '')).strip() for k in columns)
                if key in values:
                    raise TaskError('关联键重复，无法安全逐笔核对；请增加关联列或先分组汇总。')
                values[key] = row
            return values
        a, b = index_mapped(left_rows, left_keys), index_mapped(right_rows, right_keys)
        differences = []
        counts = Counter()
        for key in sorted(set(a) | set(b)):
            x, y = a.get(key), b.get(key)
            delta = number(y['values'][right_value]) - number(x['values'][left_value]) if x and y else None
            status = 'only_right' if x is None else 'only_left' if y is None else 'equal' if abs(delta) <= tol else 'different'
            counts[status] += 1
            if status != 'equal':
                differences.append({'key': dict(zip(key_columns, key)), 'status': status,
                                    'leftRow': x['row'] if x else None, 'rightRow': y['row'] if y else None,
                                    'leftValue': x['values'][left_value] if x else None,
                                    'rightValue': y['values'][right_value] if y else None,
                                    'delta': amount(delta) if delta is not None else None})
        return {'left': left_meta, 'right': right_meta, 'keyColumns': key_columns, 'valueColumn': value_column,
                'resolvedColumns': {'leftKeyColumns': left_keys, 'rightKeyColumns': right_keys,
                                    'leftValueColumn': left_value, 'rightValueColumn': right_value},
                'scope': {'leftFilters': left_filters or [], 'rightFilters': right_filters or [],
                          'leftRows': len(left_rows), 'rightRows': len(right_rows)},
                'leftSource': {'documentId':left_meta['id'],'version':left_meta['version'],'name':left_meta['name'],
                    'sha256':left_meta['sha256'],'locator':{'table':left['name'],'page':left.get('page'),
                    'rows':[r['row'] for r in left_rows][:200]}},
                'rightSource': {'documentId':right_meta['id'],'version':right_meta['version'],'name':right_meta['name'],
                    'sha256':right_meta['sha256'],'locator':{'table':right['name'],'page':right.get('page'),
                    'rows':[r['row'] for r in right_rows][:200]}},
                'tolerance': amount(tol), 'counts': dict(counts), 'differences': differences[:limit],
                'truncated': len(differences) > limit, 'readOnly': True,
                'excludedSummaryRows': excluded,
                'summaryPolicy': '核对默认排除单元格明确标注合计/小计/总计/Total的行，避免把汇总行当作一笔明细；如需核对汇总请先上传去除重复汇总的表。',
                'note': '仅按用户明确关联键核对，不推断真实付款或自动覆盖原文。'}

    def validate_rows(self, user, company, document_id, checks, table_id=None,
                      filters=None, tolerance='0.00', limit=100):
        """Evaluate bounded linear business invariants, never arbitrary code.

        Example: expected net pay = gross pay - tax - social - fund.  The model
        chooses columns and +/- signs; all arithmetic and exceptions are kept
        in the same source-aware task ledger as other read tools.
        """
        meta, table = self.table(user, company, document_id, table_id)
        if not isinstance(checks, list) or not 1 <= len(checks) <= 8:
            raise TaskError('逐行核验需要1–8条勾稽关系。')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise TaskError('limit须为1–100。')
        tol = number(tolerance)
        if tol < 0:
            raise TaskError('容差不能为负。')
        compiled = []
        for check in checks:
            if not isinstance(check, dict) or set(check) - {'name', 'target_column', 'terms'}:
                raise TaskError('勾稽关系只支持name、target_column、terms。')
            target = resolve_column(table['headers'], check.get('target_column'), '目标列')
            terms = check.get('terms')
            if not isinstance(terms, list) or not 1 <= len(terms) <= 8:
                raise TaskError('每条勾稽关系须包含1–8个加减项。')
            resolved = []
            for term in terms:
                if (not isinstance(term, dict) or set(term) != {'column', 'sign'} or
                        type(term['sign']) is not int or term['sign'] not in {-1, 1}):
                    raise TaskError('加减项只允许column和sign，sign为1或-1；不执行公式或代码。')
                resolved.append({'column': resolve_column(table['headers'], term['column'], '加减项'),
                                 'sign': term['sign']})
            name = check.get('name') or target
            if not isinstance(name, str) or len(name) > 100:
                raise TaskError('核验名称须为100字以内文本。')
            compiled.append({'name': name, 'targetColumn': target, 'terms': resolved})
        rows = [row for row in filter_rows(table, filters) if not summary_row(row)]
        results = []
        for check in compiled:
            issues, counts = [], Counter(equal=0, different=0, invalid=0)
            for row in rows:
                values = row['values']
                try:
                    expected = sum((number(values[term['column']]) * term['sign'] for term in check['terms']), Decimal(0))
                    actual = number(values[check['targetColumn']])
                    delta = actual - expected
                    status = 'equal' if abs(delta) <= tol else 'different'
                    counts[status] += 1
                    if status == 'different':
                        issues.append({'row': row['row'], 'status': status, 'actual': amount(actual),
                                       'expected': amount(expected), 'delta': amount(delta)})
                except TaskError as exc:
                    counts['invalid'] += 1
                    issues.append({'row': row['row'], 'status': 'invalid', 'error': str(exc)})
            results.append({**check, 'counts': dict(counts), 'issues': issues[:limit],
                            'truncated': len(issues) > limit})
        return {'source': {'documentId': meta['id'], 'document': meta['name'], 'version': meta['version'],
                           'sha256': meta['sha256'], 'table': table['name'], 'page': table.get('page')},
                'sourceRows': [row['row'] for row in rows][:200], 'sourceRowsTruncated': len(rows) > 200,
                'matchedRows': len(rows), 'filters': filters or [], 'checks': results, 'tolerance': amount(tol),
                'excludedSummaryRows': [row['row'] for row in table['rows'] if summary_row(row)],
                'readOnly': True, 'note': '仅核验用户明确的加减关系；差额为目标值减计算值，不判断税法正确性，不修改资料。'}
