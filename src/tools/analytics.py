"""A small finance semantic query layer: validated plans, Decimal math, scoped data.

The model supplies a query plan, never SQL or executable Python. Existing
database accessors bind the company before filtering, ranking and grouping.
"""
import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


FIELDS = {
    'bank': {'id', 'date', 'month', 'amount', 'counterparty', 'direction', 'remark'},
    'invoices': {'id', 'date', 'month', 'amount', 'counterparty', 'project', 'purpose', 'remark'},
}
OPERATORS = {'eq', 'ne', 'contains', 'gt', 'gte', 'lt', 'lte', 'empty', 'not_empty'}
METRICS = {'count', 'total', 'average', 'min', 'max'}


def decimal_value(value):
    if isinstance(value, bool):
        raise ValueError('金额必须是有限数字。')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('金额必须是有限数字。')
    if not number.is_finite():
        raise ValueError('金额必须是有限数字。')
    return number


def money(value):
    return format(value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP), '.2f')


def summarize(rows):
    amounts = [row['amount'] for row in rows]
    total = sum(amounts, Decimal(0))
    return {'count': len(rows), 'total': total,
            'average': total / len(rows) if rows else Decimal(0),
            'min': min(amounts) if rows else None, 'max': max(amounts) if rows else None}


def public(value):
    if isinstance(value, Decimal):
        return money(value)
    if isinstance(value, list):
        return [public(item) for item in value]
    if isinstance(value, dict):
        return {key: public(item) for key, item in value.items()}
    return value


def query_finance(db, user, company_id, *, dataset, month=9, year=2026,
                  date_from=None, date_to=None, filters=None, group_by=None,
                  operation='rows', sort_by=None, order='desc', limit=10, include_ties=True,bank_direction=None):
    if not user.can_read(company_id):
        raise PermissionError(f'用户 {user.user_id} 无权限访问 {company_id} 的数据。')
    if dataset not in FIELDS or operation not in {'rows', 'summary', 'group'}:
        raise ValueError('请选择 bank/invoices 数据源与 rows/summary/group 查询方式。')
    if (date_from is None) != (date_to is None):
        raise ValueError('跨期查询请同时填写 date_from 和 date_to。')
    try:
        if date_from is not None:
            start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
        else:
            if type(month) is not int or type(year) is not int:
                raise ValueError()
            start = date(year, month, 1)
            end = date(year, month, calendar.monthrange(year, month)[1])
        if end < start or (end.year - start.year) * 12 + end.month - start.month > 23:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('日期范围应有效且不超过 24 个月。')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('返回条数 limit 必须在 1–100 之间。')
    if type(include_ties) is not bool or order not in {'asc', 'desc'}:
        raise ValueError('请使用有效的排序方向和并列值设置。')
    group_by = group_by if group_by is not None else []
    if (not isinstance(group_by, list) or len(group_by) > 3 or
            any(not isinstance(field, str) or field not in FIELDS[dataset] - {'amount', 'id'} for field in group_by)):
        raise ValueError('分组字段不适用于当前数据源，最多支持三个字段。')
    if operation == 'group' and not group_by:
        raise ValueError('分组查询请填写 group_by。')
    if operation != 'group' and group_by:
        raise ValueError('填写 group_by 时应使用 group 查询方式。')
    filters = filters if filters is not None else []
    if bank_direction is not None:
        if bank_direction not in {'expense','income','all'}:
            raise ValueError('银行收支方向必须为 expense、income 或 all。')
        if dataset=='bank' and bank_direction!='all':
            filters=list(filters)+[{'field':'direction','op':'eq','value':bank_direction}]
    if not isinstance(filters, list) or len(filters) > 12:
        raise ValueError('最多支持 12 个筛选条件。')
    compiled = []
    for item in filters:
        if not isinstance(item, dict) or set(item) - {'field', 'op', 'value'}:
            raise ValueError('筛选条件只能包含 field、op 和 value。')
        field, op, value = item.get('field'), item.get('op'), item.get('value')
        if not isinstance(field, str) or field not in FIELDS[dataset] or not isinstance(op, str) or op not in OPERATORS:
            raise ValueError('筛选字段或操作不受支持。')
        if field == 'amount':
            if op not in {'eq', 'ne', 'gt', 'gte', 'lt', 'lte'}:
                raise ValueError('金额只支持数值比较。')
            value = decimal_value(value)
        elif op not in {'empty', 'not_empty'}:
            if not isinstance(value, str) or len(value) > 300:
                raise ValueError('文本筛选值应为 300 字符以内的字符串。')
            if field == 'direction' and value not in {'income', 'expense'}:
                raise ValueError('direction 应使用 income 或 expense。')
        compiled.append((field, op, value))

    def matches(row):
        for field, op, value in compiled:
            actual = row[field]
            if op == 'empty': passed = not str(actual).strip()
            elif op == 'not_empty': passed = bool(str(actual).strip())
            elif op == 'contains': passed = value.casefold() in actual.casefold()
            elif op == 'eq': passed = actual == value
            elif op == 'ne': passed = actual != value
            elif op == 'gt': passed = actual > value
            elif op == 'gte': passed = actual >= value
            elif op == 'lt': passed = actual < value
            else: passed = actual <= value
            if not passed:
                return False
        return True

    rows = []
    cursor = start.replace(day=1)
    while cursor <= end:
        records = (db.get_bank_transactions(company_id, cursor.month, cursor.year) if dataset == 'bank'
                   else db.get_invoices(company_id, cursor.month, cursor.year))
        for record in records:
            day = record.transaction_date if dataset == 'bank' else record.invoice_date
            if not start <= day <= end:
                continue
            row = {'id': record.transaction_id if dataset == 'bank' else record.invoice_id,
                   'date': day.isoformat(), 'month': day.strftime('%Y-%m'), 'amount': record.amount,
                   'counterparty': record.counterparty if dataset == 'bank' else record.seller_name,
                   'remark': record.remark or ''}
            if dataset == 'bank':
                row['direction'] = 'expense' if record.direction.value == '支出' else 'income'
            else:
                row.update(project=record.project_name, purpose=record.purpose or '')
            if matches(row):
                rows.append(row)
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)

    summary = summarize(rows)
    if operation == 'group':
        groups = defaultdict(list)
        for row in rows:
            groups[tuple(row[field] for field in group_by)].append(row)
        output = [dict(zip(group_by, key), **summarize(items), recordIds=[row['id'] for row in items][:100])
                  for key, items in groups.items()]
    elif operation == 'summary':
        output = [summary]
    else:
        output = rows
    sort_by = sort_by or ('amount' if operation == 'rows' else 'total')
    allowed_sort = FIELDS[dataset] if operation == 'rows' else METRICS | set(group_by)
    if sort_by not in allowed_sort:
        raise ValueError('排序字段不适用于当前查询方式。')
    output.sort(key=lambda item: (item.get(sort_by) is not None, item.get(sort_by)), reverse=order == 'desc')
    selected = output[:limit]
    if include_ties and selected and len(output) > limit:
        cutoff = selected[-1].get(sort_by)
        selected += [row for row in output[limit:] if row.get(sort_by) == cutoff]
    truncated = len(selected) > 100 or len(selected) < len(output)
    selected = selected[:100]
    return public({'companyId': company_id, 'dataset': dataset, 'period': {'from': start.isoformat(), 'to': end.isoformat()},
                   'operation': operation, 'filters': filters, 'groupBy': group_by,
                   'sort': {'field': sort_by, 'order': order, 'includeTies': include_ties},
                   'matchedCount': len(rows), 'summary': summary, 'rows': selected,
                   'returnedCount': len(selected), 'truncated': truncated,
                   'amountUnit': '人民币元', 'source': '银行流水' if dataset == 'bank' else '发票台账',
                   'note': '汇总基于所有匹配记录；rows 为排序后的返回结果，金额均为十进制计算。'})


def query_tool_definition():
    return {'type': 'function', 'function': {
        'name': 'analyze_finance',
        'description': '通用只读财务分析。通过筛选、排序、分组计算明细、最大/最小、Top N、供应商汇总、均值、跨月对比。开销/花费默认指银行支出：dataset=bank，filters=[{field:direction,op:eq,value:expense}]。查最大一笔：operation=rows,sort_by=amount,order=desc,limit=1（自动保留并列）。供应商排行：operation=group,group_by=[counterparty],sort_by=total。跨月：date_from/date_to,group_by=[month]。无需为每个问题新增工具。银行支出和发票不得重复相加或推断逐笔付款关系。',
        'parameters': {'type': 'object', 'additionalProperties': False,
            'properties': {
                'dataset': {'type': 'string', 'enum': ['bank', 'invoices']},
                'bank_direction': {'type':'string','enum':['expense','income','all'],
                    'description':'必须明确查询口径：开销/支出/花费选 expense；收入选 income；全部流水选 all。发票查询填 all。'},
                'operation': {'type': 'string', 'enum': ['rows', 'summary', 'group']},
                'month': {'type': 'integer', 'minimum': 1, 'maximum': 12},
                'year': {'type': 'integer', 'minimum': 2000, 'maximum': 2100},
                'date_from': {'type': 'string', 'description': '可选，跨月查询起日 YYYY-MM-DD，与 date_to 同时提供'},
                'date_to': {'type': 'string', 'description': '可选，跨月查询止日 YYYY-MM-DD，包含当天'},
                'filters': {'type': 'array', 'maxItems': 12, 'items': {'type': 'object', 'additionalProperties': False,
                    'properties': {'field': {'type': 'string', 'enum': sorted(set.union(*FIELDS.values()))},
                                   'op': {'type': 'string', 'enum': sorted(OPERATORS)},
                                   'value': {'type': ['string', 'number']}}, 'required': ['field', 'op']}},
                'group_by': {'type': 'array', 'maxItems': 3, 'items': {'type': 'string', 'enum': ['month', 'date', 'counterparty', 'direction', 'project', 'purpose', 'remark']}},
                'sort_by': {'type': 'string', 'description': '明细可用 amount/date/id 等原始字段；分组可用 total/count/average/min/max 或分组字段'},
                'order': {'type': 'string', 'enum': ['desc', 'asc']},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
                'include_ties': {'type': 'boolean', 'description': '默认 true，包含排序边界的并列记录，最多返回100条'}},
            'required': ['dataset', 'operation','bank_direction']}}}
