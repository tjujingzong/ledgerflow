"""Bounded numerical grounding for document aggregation narration.

This verifies amount membership and required aggregates, not arbitrary prose,
legal conclusions, or correspondence between every named entity and amount.
The original narration is retained in the execution audit when replaced.
"""
from decimal import Decimal, InvalidOperation
import re


NUMBERS = re.compile(r'(?<![A-Za-z0-9_.])[-−]?\d[\d,，]*(?:\.\d+)?(?![A-Za-z0-9_.])')
DECIMALS = re.compile(r'(?<![A-Za-z0-9_.])[-−]?\d[\d,，]*\.\d{1,6}(?![A-Za-z0-9_.])')
CURRENCY = re.compile(r'(?<![A-Za-z0-9_.])[-−]?\d[\d,，]*(?:\.\d+)?(?=\s*元)')


def decimal_value(value):
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(',', '').replace('，', '').replace('−', '-'))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def calculations(actions):
    return [action['data'] for action in actions
            if action.get('name') == 'analyze_document' and not action.get('error')
            and isinstance(action.get('data'), dict)
            and action['data'].get('operation') in {'sum', 'average', 'min', 'max', 'group'}
            and isinstance(action['data'].get('summary'), dict)]


def calculation_digest(actions):
    """Small authoritative results remain visible after verbose schema results."""
    return [{key: value[key] for key in ['source', 'operation', 'valueColumn', 'filters', 'summary', 'sourceRows']
             if key in value} for value in calculations(actions)]


def verify_document_answer(answer, actions):
    values = calculations(actions)
    if not values:
        return answer, None
    allowed = set()
    def collect(item):
        if isinstance(item, dict):
            for key, value in item.items():
                if key not in {'count', 'sourceRows', 'row'}:
                    collect(value)
        elif isinstance(item, list):
            for value in item:
                collect(value)
        else:
            value = decimal_value(item)
            if value is not None:
                allowed.add(value)
    required = []
    for value in values:
        collect(value['summary'])
        collect(value.get('rows', []))
        target = value['summary'].get('sum' if value['operation'] == 'group' else value['operation'])
        if target is not None:
            required.append(decimal_value(target))
    claims = {decimal_value(match.group()) for match in NUMBERS.finditer(answer)}
    currency_claims = {decimal_value(match.group()) for pattern in [DECIMALS, CURRENCY]
                       for match in pattern.finditer(answer)}
    unsupported = currency_claims - allowed
    missing = [value for value in required if value not in claims]
    empty_extremum = any(value['operation'] in {'average', 'min', 'max'} and
                         value['summary'].get(value['operation']) is None for value in values)
    if not unsupported and not missing and not (empty_extremum and currency_claims):
        return answer, {'passed': True, 'scope': 'document_aggregate_amounts'}
    paragraphs = []
    captions = {'sum': '合计', 'average': '平均值', 'min': '最小值', 'max': '最大值', 'group': '分组总额'}
    for value in values:
        source = value['source']
        prefix = f"依据《{source['document']}》v{source['version']}，{source['table']}"
        if source.get('page'):
            prefix += f"，第{source['page']}页"
        operators = {'eq': '等于', 'ne': '不等于', 'contains': '包含', 'gt': '大于', 'gte': '不早于或不小于',
                     'lt': '小于', 'lte': '不晚于或不大于', 'empty': '为空', 'not_empty': '非空'}
        scope = '、'.join(f"{f['field']}{operators[f['op']]}{f.get('value', '')}" for f in value.get('filters', []))
        text = f"{prefix}，{value['matchedRows']}条匹配明细。"
        if scope:
            text += f"筛选口径：{scope}。"
        target = value['summary'].get('sum' if value['operation'] == 'group' else value['operation'])
        text += (f"\n\n{value['valueColumn']}的{captions[value['operation']]}为 **{target} 元**。" if target is not None
                 else '\n\n没有匹配明细，无法给出最大值、最小值或平均值。')
        for row in value.get('rows', [])[:20]:
            if value['operation'] == 'group':
                labels = ' / '.join(str(v) for k, v in row.items()
                                    if k not in {'sum', 'average', 'min', 'max', 'count', 'sourceRows'})
                text += f"\n- {labels}：{row['sum']} 元（{row['count']}条）。"
            else:
                text += f"\n- 第{row['row']}行：" + '；'.join(f'{k}：{v}' for k, v in row['values'].items())
        rows = value.get('sourceRows', [])
        if rows:
            text += '\n\n原文行号：' + '、'.join(map(str, rows[:20])) + ('等，完整行号见执行记录。' if len(rows) > 20 else '。')
        if value.get('truncated'):
            text += '结果较多，仅展示部分明细；总额已覆盖全部匹配记录。'
        paragraphs.append(text)
    return '\n\n'.join(paragraphs), {
        'passed': False, 'corrected': True, 'scope': 'document_aggregate_amounts',
        'reason': '回答中的金额缺少计算依据或遗漏实际汇总值，已采用确定性结果。',
        'unsupportedAmounts': sorted(map(str, unsupported)), 'missingAggregates': list(map(str, missing)),
        'originalAnswer': answer,
    }
