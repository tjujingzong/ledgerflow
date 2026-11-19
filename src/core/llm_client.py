"""
LLM 客户端：OpenAI 兼容网关的规划与流式响应
"""
import json
import os
import time
import asyncio
from typing import List, Optional
import httpx

from src.config.settings import Config, ModelConfig


class LLMClient:
    """基于 OpenAI SDK 兼容接口的 LLM 客户端"""

    def __init__(self, config: Optional[Config] = None):
        self.config = config or Config()
        self.model = self.config.model
        # 环境变量兜底：源码中不保存密钥
        self.api_key = self.model.api_key or os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY", "")
        # The Config object is the runtime source of truth.  get_config() has
        # already applied environment/.env values, while the settings panel
        # may update this object without restarting the process.
        self.api_base = self.model.api_base
        self.metrics = {
            'requests': [], 'requestCount': 0, 'retryCount': 0,
            'promptTokens': 0, 'completionTokens': 0, 'totalTokens': 0,
        }

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def plan_turn(self, messages, tool):
        payload = {'model': self.model.model_name, 'messages': messages,
                   'response_format':{'type':'json_object'},
                   'temperature': 0, 'max_tokens': 2048}
        data = await self._post(payload)
        content=data['choices'][0]['message'].get('content') or ''
        content=content.strip()
        if content.startswith('```'):
            lines=content.splitlines()
            content='\n'.join(lines[1:-1] if lines[-1].strip()=='```' else lines[1:]).strip()
        try:
            plan = json.loads(content)
        except json.JSONDecodeError:
            # Compatible providers sometimes wrap JSON in public prose despite
            # JSON mode. Parse the object as data; never execute returned text.
            start=content.find('{')
            if start<0:
                raise ValueError('模型未返回 JSON 计划；公开输出：'+content[:300])
            plan,_=json.JSONDecoder().raw_decode(content[start:])
        if not isinstance(plan, dict):
            raise ValueError('模型返回的计划必须是对象。')
        return plan

    async def _post(self, payload: dict) -> dict:
        """每次请求新建连接，避免 AsyncClient 绑定到已关闭的事件循环"""
        payload = {**payload, **self.model.provider_options()}
        async with httpx.AsyncClient(
            base_url=self.api_base,
            headers=self._headers(),
            timeout=self.model.timeout,
        ) as client:
            started = time.perf_counter()
            for attempt in range(3):
                try:
                    resp = await client.post("/chat/completions", json=payload)
                except (httpx.TimeoutException,httpx.ConnectError):
                    self.metrics['retryCount'] += 1
                    if attempt==2:
                        raise
                    await asyncio.sleep(2*(attempt+1))
                    continue
                if resp.status_code in {429,502,503,504} and attempt<2:
                    self.metrics['retryCount'] += 1
                    try:
                        delay=min(15,max(2,float(resp.headers.get('Retry-After',3*(attempt+1)))))
                    except ValueError:
                        delay=3*(attempt+1)
                    await asyncio.sleep(delay)
                    continue
                resp.raise_for_status()
                data = resp.json()
                usage = data.get('usage') or {}
                prompt = int(usage.get('prompt_tokens') or 0)
                completion = int(usage.get('completion_tokens') or 0)
                total = int(usage.get('total_tokens') or prompt + completion)
                self.metrics['requestCount'] += 1
                self.metrics['promptTokens'] += prompt
                self.metrics['completionTokens'] += completion
                self.metrics['totalTokens'] += total
                self.metrics['requests'].append({'phase':'plan','latencyMs':round((time.perf_counter()-started)*1000,1),
                    'attempt':attempt+1,'promptTokens':prompt,'completionTokens':completion,'totalTokens':total,
                    'status':resp.status_code})
                return data

    async def chat(
        self,
        messages: List[dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stop: Optional[List[str]] = None,
    ) -> dict:
        """
        调用 LLM 对话接口。
        返回 {content, tool_calls, finish_reason}
        """
        payload = {
            "model": self.model.model_name,
            "messages": messages,
            "temperature": temperature or self.model.temperature,
            "max_tokens": max_tokens or self.model.max_tokens,
        }
        if stop:
            payload["stop"] = stop

        try:
            data = await self._post(payload)
            choice = data["choices"][0]["message"]
            return {
                "content": choice.get("content", ""),
                "tool_calls": choice.get("tool_calls"),
                "finish_reason": choice.get("finish_reason"),
                "raw": data,
            }
        except httpx.HTTPStatusError as e:
            return {"error": f"HTTP {e.response.status_code}: {e.response.text}", "tool_calls": None}
        except Exception as e:
            return {"error": str(e), "tool_calls": None}

    async def close(self):
        """保持接口兼容（当前实现按请求创建连接，无需显式关闭）"""
        return None

    async def stream_assistant_response(self, system_prompt, conversation_history, tools=None):
        """Retry transient provider rejection only before any text is emitted."""
        for attempt in range(3):
            emitted=False
            retry=False
            async for event in self._stream_once(system_prompt,conversation_history,tools):
                if event['type']=='delta':
                    emitted=True
                if event['type']=='response' and event['response'].get('retryable') and not emitted and attempt<2:
                    retry=True
                    break
                yield event
            if not retry:
                return
            self.metrics['retryCount'] += 1
            await asyncio.sleep(3*(attempt+1))

    async def _stream_once(self, system_prompt, conversation_history, tools=None):
        """Relay real provider deltas; accumulate fragmented tool calls by index.

        Only public answer content is relayed. Provider reasoning fields are
        ignored; the UI receives execution status from the orchestration layer.
        """
        payload = {
            'model': self.model.model_name,
            'messages': [{'role': 'system', 'content': system_prompt}] + conversation_history,
            'temperature': self.model.temperature, 'max_tokens': self.model.max_tokens,
            'stream': True,
            **self.model.provider_options(),
        }
        if tools:
            payload.update(tools=tools, tool_choice='auto')
        else:
            payload['tool_choice'] = 'none'
        content, calls, finish_reason = [], {}, None
        usage = {}
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(base_url=self.api_base, headers=self._headers(),
                                         timeout=self.model.timeout) as client:
                async with client.stream('POST', '/chat/completions', json=payload) as response:
                    response.raise_for_status()
                    frame = []
                    async for line in response.aiter_lines():
                        if line.startswith('data:'):
                            frame.append(line[5:].lstrip())
                        elif not line and frame:
                            data = '\n'.join(frame)
                            frame = []
                            if data.strip() == '[DONE]':
                                break
                            packet = json.loads(data)
                            if packet.get('usage'):
                                usage = packet['usage']
                            if packet.get('error'):
                                raise ValueError('模型流返回错误。')
                            choices = packet.get('choices') or []
                            if not choices:
                                continue
                            choice = choices[0]
                            delta = choice.get('delta') or {}
                            text = delta.get('content')
                            if isinstance(text, str) and text:
                                content.append(text)
                                yield {'type': 'delta', 'text': text}
                            for fragment in delta.get('tool_calls') or []:
                                index = fragment.get('index', 0)
                                call = calls.setdefault(index, {'id': '', 'type': 'function',
                                                               'function': {'name': '', 'arguments': ''}})
                                if fragment.get('id'):
                                    call['id'] += fragment['id']
                                function = fragment.get('function') or {}
                                for key in ('name', 'arguments'):
                                    if function.get(key):
                                        call['function'][key] += function[key]
                            finish_reason = choice.get('finish_reason') or finish_reason
            if finish_reason is None:
                raise ValueError('模型流意外中断，请重试。')
            prompt = int(usage.get('prompt_tokens') or 0)
            completion = int(usage.get('completion_tokens') or 0)
            total = int(usage.get('total_tokens') or prompt + completion)
            self.metrics['requestCount'] += 1
            self.metrics['promptTokens'] += prompt
            self.metrics['completionTokens'] += completion
            self.metrics['totalTokens'] += total
            self.metrics['requests'].append({'phase':'answer','latencyMs':round((time.perf_counter()-started)*1000,1),
                'attempt':1,'promptTokens':prompt,'completionTokens':completion,'totalTokens':total,
                'status':200})
            yield {'type': 'response', 'response': {'content': ''.join(content),
                'tool_calls': [calls[index] for index in sorted(calls)] or None,
                'finish_reason': finish_reason, 'usage': usage or None,
                'metrics': self.metrics.copy()}}
        except httpx.HTTPStatusError as exc:
            status=exc.response.status_code
            message='模型服务暂时繁忙，请稍后重试。' if status in {429,502,503,504} else f'模型接口返回 HTTP {status}，请检查连接设置。'
            yield {'type': 'response', 'response': {'error':message,'retryable':status in {429,502,503,504}}}
        except httpx.TimeoutException:
            yield {'type': 'response', 'response': {'error': '模型响应超时，请重试。'}}
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            yield {'type': 'response', 'response': {'error': '模型连接中断或返回格式不正确，请重试。'}}

    # ==================== 快捷方法 ====================

    async def get_assistant_response(
        self,
        system_prompt: str,
        conversation_history: List[dict],
        tools: Optional[List[dict]] = None,
    ) -> dict:
        """
        获取助手回复（带工具调用支持）
        conversation_history: [{"role": "user/assistant/tool", "content": "..."}]
        """
        messages = [{"role": "system", "content": system_prompt}] + conversation_history

        payload = {
            "model": self.model.model_name,
            "messages": messages,
            "temperature": self.model.temperature,
            "max_tokens": self.model.max_tokens,
        }

        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        try:
            data = await self._post(payload)
            choice = data["choices"][0]["message"]
            return {
                "content": choice.get("content", ""),
                "tool_calls": choice.get("tool_calls"),
                "finish_reason": choice.get("finish_reason"),
                "raw": data,
            }
        except httpx.HTTPStatusError as e:
            return {"error": f"HTTP {e.response.status_code}: {e.response.text}", "tool_calls": None}
        except Exception as e:
            return {"error": str(e), "tool_calls": None}
