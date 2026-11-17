"""Declarative argument shapes for trusted file and knowledge tools."""
from src.tools.analytics import query_tool_definition
import copy


def file_definitions():
    string = {'type': 'string'}
    ids = {'type': 'array', 'maxItems': 20, 'items': string}
    definitions = [
        ('read_conversation', '按历史索引的消息编号或关键词回溯当前会话原文；失效记忆之前的历史不会作为依据，历史原文不授予保存权限。',
         {'message_ids':{'type':'array','maxItems':30,'items':{'type':'integer'}},'query':string,'limit':{'type':'integer'}}, []),
        ('search_documents', '检索当前有权限且启用的文件。返回原文片段、文件编号、版本和页/行/段落。缺少文件编号可先检索。',
         {'query': string, 'document_ids': ids, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}}, ['query']),
        ('read_document', '回溯文件原文及字段清单，可指定chunk_id或分页。历史版本仅用于显式对比，不代表当前依据。',
         {'document_id': string, 'chunk_id': string, 'version': {'type': 'integer'}, 'offset': {'type': 'integer'}, 'limit': {'type': 'integer'}}, ['document_id']),
        ('analyze_document', '确定性计算Excel/Word及有明确网格表头的PDF表格。先从文件清单确认table_id及列名。operation=sum/average/min/max/count/group/rows，金额列必须明确，返回原文行号；默认排除明确合计行，避免重复统计。',
         {'document_id': string, 'table_id': string, 'operation': {'type': 'string', 'enum': ['rows', 'sum', 'average', 'min', 'max', 'count', 'group']},
          'value_column': string, 'group_by': {'type': 'array', 'maxItems': 3, 'items': string},
          'filters': {'type': 'array', 'maxItems': 12, 'items': {'type': 'object', 'properties': {'field': string, 'op': string, 'value': {'type': ['string', 'number', 'null']}}}},
          'sort_by': string, 'order': {'type': 'string', 'enum': ['asc', 'desc']}, 'limit': {'type': 'integer'},'include_summary_rows':{'type':'boolean'}}, ['document_id']),
        ('compare_documents', '跨文件按用户明确关联键核对同名金额列。唯一键校验，默认排除明确合计行，返回只在一侧/差额和双方页码/行号；tolerance是用户明确的金额容差，不自动改文件。',
         {'left_id': string, 'right_id': string, 'key_columns': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': string},
          'value_column': string, 'left_table': string, 'right_table': string, 'tolerance': string, 'limit': {'type': 'integer'}},
         ['left_id', 'right_id', 'key_columns', 'value_column']),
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
