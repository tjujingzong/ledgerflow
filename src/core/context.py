"""Bounded model inputs; immutable snapshots describe exactly what was sent."""
import json


def encoded(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def brief(value, limit=100):
    if isinstance(value, list):
        result = [brief(item, limit) for item in value[:limit]]
        if len(value) > limit:
            result.append({'omittedRecords': len(value) - limit, 'note': '完整结果保存在执行记录，可按编号继续查询'})
        return result
    if isinstance(value, dict):
        return {key: brief(item, limit) for key, item in value.items()}
    return value


def fit_input(system, messages, tools, budget=40000):
    """Keep the current turn intact, dropping whole older turns before results.

    This is an explicit character budget, not a claim of exact token counting.
    Raw tool results remain in the execution ledger when model rows are reduced.
    """
    messages = json.loads(encoded(messages))
    payload = lambda rows: {'messages': [{'role': 'system', 'content': system}] + rows, 'tools': tools or []}
    removed, reduced = 0, False
    current = max((i for i, row in enumerate(messages) if row['role'] == 'user'), default=0)
    while len(encoded(payload(messages))) > budget and current > 0:
        next_turn = next((i for i in range(1, len(messages)) if messages[i]['role'] == 'user'), current)
        removed += next_turn
        messages = messages[next_turn:]
        current -= next_turn
    if len(encoded(payload(messages))) > budget:
        for row in messages:
            if row['role'] == 'tool':
                try:
                    row['content'] = encoded(brief(json.loads(row['content']), 3))
                    reduced = True
                except ValueError:
                    pass
    size = len(encoded(payload(messages)))
    if size > budget:
        raise ValueError('本轮上下文超过输入预算，请缩小查询范围或缩短规则正文；尚未调用模型。')
    return messages, {'maxChars': budget, 'inputChars': size, 'droppedMessages': removed, 'reducedToolRows': reduced}


def snapshot(phase, config, system, messages, tools, budget, **context):
    value = {'phase': phase, 'model': config.model.model_name,
             'parameters': {'temperature': config.model.temperature, 'max_tokens': config.model.max_tokens,
                            'stream': phase == 'answer', **({'tool_choice':'auto'} if tools else {'tool_choice':'none'} if phase=='answer' else {}),
                            **config.model.provider_options()},
             'messages': [{'role': 'system', 'content': system}] + messages,
             'tools': tools or [], 'budget': budget, **context}
    # Credentials are never a field of a snapshot; redact an accidental literal too.
    text = encoded(value)
    if config.model.api_key:
        text = text.replace(config.model.api_key, '[密钥已隐藏]')
    return json.loads(text)
