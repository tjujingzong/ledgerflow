"""Declarative argument shapes for trusted file and knowledge tools."""
from src.tools.analytics import query_tool_definition
import copy


def file_definitions():
    string = {'type': 'string'}
    ids = {'type': 'array', 'maxItems': 20, 'items': string}
    filters = {'type': 'array', 'maxItems': 12, 'items': {'type': 'object', 'additionalProperties': False,
               'properties': {'field': string, 'op': string, 'value': {'type': ['string', 'number', 'null']}},
               'required': ['field', 'op']}}
    definitions = [
        ('read_conversation', '按历史索引的消息编号或关键词回溯当前会话原文；失效记忆之前的历史不会作为依据，历史原文不授予保存权限。',
         {'message_ids':{'type':'array','maxItems':30,'items':{'type':'integer'}},'query':string,'limit':{'type':'integer'}}, []),
        ('search_documents', '检索当前有权限且启用的文件。返回原文片段、文件编号、版本和页/行/段落。缺少文件编号可先检索。',
         {'query': string, 'document_ids': ids, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}}, ['query']),
        ('inspect_document_schema', '读取当前文件的表格、表头、推断类型、空值率、唯一性、示例值和业务字段候选；分析或核对前优先使用。多个金额/日期/关联键候选不会替用户选择。',
         {'document_id': string, 'table_id': string}, ['document_id']),
        ('read_document', '回溯文件原文及字段清单，可指定chunk_id或分页。历史版本仅用于显式对比，不代表当前依据。',
         {'document_id': string, 'chunk_id': string, 'version': {'type': 'integer'}, 'offset': {'type': 'integer'}, 'limit': {'type': 'integer'}}, ['document_id']),
        ('analyze_document', '确定性计算Excel/CSV/Word及有明确网格表头的PDF表格。先使用inspect_document_schema确认table_id及原文列名；工具可解析唯一的业务同义字段，多个候选会要求明确。operation=sum/average/min/max/count/group/rows，金额列必须明确，返回原文行号；默认排除明确合计行，避免重复统计。',
         {'document_id': string, 'table_id': string, 'operation': {'type': 'string', 'enum': ['rows', 'sum', 'average', 'min', 'max', 'count', 'group']},
          'value_column': string, 'group_by': {'type': 'array', 'maxItems': 3, 'items': string},
          'filters': {'type': 'array', 'maxItems': 12, 'items': {'type': 'object', 'properties': {'field': string, 'op': string, 'value': {'type': ['string', 'number', 'null']}}}},
          'sort_by': string, 'order': {'type': 'string', 'enum': ['asc', 'desc']}, 'limit': {'type': 'integer'},'include_summary_rows':{'type':'boolean'}}, ['document_id']),
        ('compare_documents', '跨文件按用户明确关联键核对金额列。key_columns为左表键，right_key_columns为逐项对应的右表键；左右金额列也可显式分别指定。工号/人员编码是同一关联键两侧的名字，不是两个复合键。同义字段唯一时可自动解析；用left_filters/right_filters分别限定月份、状态。重复/空键阻断，默认排除合计行；返回只在一侧/差额和双方页码/行号。tolerance为明确容差，不自动改文件。',
         {'left_id': string, 'right_id': string, 'key_columns': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': string},
          'value_column': string, 'left_table': string, 'right_table': string, 'tolerance': string, 'limit': {'type': 'integer'},
          'right_key_columns': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': string},
          'right_value_column': string, 'left_filters': filters, 'right_filters': filters},
         ['left_id', 'right_id', 'key_columns', 'value_column']),
        ('validate_document_rows', '只读逐行勾稽核验。用户明确关系后用受约束加减项检查，例如实发=应发-个税-社保-公积金。每项sign只能1或-1，不执行代码/公式；返回一致、差额、无效数据及原文行号；不能自动计算或断言法定税率。',
         {'document_id': string, 'table_id': string, 'filters': filters, 'tolerance': string,
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
          'checks': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {'type': 'object', 'additionalProperties': False,
            'properties': {'name': string, 'target_column': string,
              'terms': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {'type': 'object', 'additionalProperties': False,
                'properties': {'column': string, 'sign': {'type': 'integer', 'enum': [1, -1]}}, 'required': ['column', 'sign']}}},
            'required': ['target_column', 'terms']}}}, ['document_id', 'checks']),
        ('search_knowledge', '按当前企业账期检索有效规则。返回名称、版本、正文和内容指纹，停用版本排除；可复用不同问法。',
         {'query': string, 'month': {'type': 'integer'}, 'year': {'type': 'integer'}, 'limit': {'type': 'integer'}}, ['query']),
    ]
    return [{'type': 'function', 'function': {'name': name, 'description': desc,
            'parameters': {'type': 'object', 'additionalProperties': False, 'properties': props, 'required': required}}}
            for name, desc, props, required in definitions]


def argument_properties():
    props = copy.deepcopy(query_tool_definition()['function']['parameters']['properties'])
    for definition in file_definitions():
        for key, value in definition['function']['parameters']['properties'].items():
            if key in {'filters', 'group_by', 'sort_by'}:
                continue
            props[key] = value
    # File columns can have arbitrary names; each trusted executor validates its own fields.
    props['filters']['items']['properties']['field'] = {'type': 'string'}
    props['group_by']['items'] = {'type': 'string'}
    props['operation'] = {'type': 'string', 'enum': ['rows','summary','group','sum','average','min','max','count']}
    props['sort_by'] = {'type': 'string'}
    return props


def normalize_read_arguments(name, arguments):
    """Treat a model's null optional fields as omitted at the tool boundary.

    Only declared optional, top-level fields can be omitted. Required fields,
    unknown keys and nested filter values retain their validation semantics.
    """
    definitions = [query_tool_definition(), *file_definitions()]
    schema = next((item['function']['parameters'] for item in definitions
                   if item['function']['name'] == name), None)
    if schema is None:
        return dict(arguments)
    optional = set(schema['properties']) - set(schema.get('required', []))
    return {key: value for key, value in arguments.items()
            if value is not None or key not in optional}
