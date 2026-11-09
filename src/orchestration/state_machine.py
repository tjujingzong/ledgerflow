# -*- coding: utf-8 -*-
"""
轻量级状态机编排引擎（LangGraph 思想的精简实现）

设计动机（调研结论）：
- 2025-2026 年主流 Agent 编排采用「状态机 + 图」结构（LangGraph 1.0）
- 优势：显式定义节点与转移、可持久化、可暂停/恢复、节点级重试、可审计回放
- 本项目不引入重型依赖，自研精简版，突出「程序控制流程、模型在允许范围内决策」

核心概念：
- Node（节点）：一个可执行单元，输入 State，输出 State 增量
- Edge（边）：条件转移，根据 State 决定下一个节点
- State（状态）：贯穿生命周期的可变字典（工作记忆）
- Checkpoint（检查点）：状态快照，支持暂停/恢复/回放
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Any


class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class NodeExecution:
    """单个节点的执行记录（用于运行记录与回放）"""
    node_name: str
    status: NodeStatus
    started_at: float
    finished_at: Optional[float] = None
    duration_ms: float = 0.0
    input_snapshot: dict = field(default_factory=dict)
    output_delta: dict = field(default_factory=dict)
    error: Optional[str] = None
    retry_count: int = 0

    def to_dict(self) -> dict:
        return {
            "节点": self.node_name,
            "状态": self.status.value,
            "耗时ms": round(self.duration_ms, 1),
            "输入快照": self.input_snapshot,
            "输出增量": self.output_delta,
            "错误": self.error,
            "重试次数": self.retry_count,
        }


@dataclass
class State:
    """
    工作记忆：贯穿整个工作流的中心化状态对象。
    类比 LangGraph 的 State，支持字段级合并。
    """
    data: Dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value):
        self.data[key] = value

    def update(self, delta: Dict[str, Any]):
        """合并增量（列表字段追加，其余覆盖）"""
        for k, v in delta.items():
            if k in self.data and isinstance(self.data[k], list) and isinstance(v, list):
                self.data[k] = self.data[k] + v
            else:
                self.data[k] = v

    def snapshot(self) -> dict:
        return json.loads(json.dumps(self.data, ensure_ascii=False, default=str))


class Node:
    """图节点：封装一个可执行函数 + 重试策略"""

    def __init__(
        self,
        name: str,
        func: Callable[[State], Optional[dict]],
        max_retries: int = 0,
        description: str = "",
    ):
        self.name = name
        self.func = func
        self.max_retries = max_retries
        self.description = description

    def run(self, state: State) -> tuple[Optional[dict], Optional[str], int]:
        """执行节点，返回 (输出增量, 错误, 重试次数)"""
        last_err = None
        for attempt in range(self.max_retries + 1):
            try:
                delta = self.func(state)
                return delta or {}, None, attempt
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                if attempt < self.max_retries:
                    time.sleep(0.2 * (attempt + 1))
        return None, last_err, self.max_retries


class StateMachine:
    """
    状态机编排引擎。

    用法：
        sm = StateMachine("finance_agent")
        sm.add_node(Node("understand", fn1))
        sm.add_node(Node("execute", fn2))
        sm.set_entry("understand")
        sm.add_edge("understand", lambda s: "execute" if s.get("ok") else None)
        result = sm.run(State({...}))
    """

    MAX_STEPS = 25  # 防止死循环（调研：必须有 max_steps 兜底）

    def __init__(self, name: str):
        self.name = name
        self.nodes: Dict[str, Node] = {}
        self.edges: Dict[str, Callable[[State], Optional[str]]] = {}
        self.entry: Optional[str] = None
        self.history: List[NodeExecution] = []
        self.checkpoints: List[dict] = []

    def add_node(self, node: Node) -> "StateMachine":
        self.nodes[node.name] = node
        return self

    def set_entry(self, node_name: str) -> "StateMachine":
        self.entry = node_name
        return self

    def add_edge(self, from_node: str, router: Callable[[State], Optional[str]]) -> "StateMachine":
        """router 返回下一个节点名，或 None 表示终止"""
        self.edges[from_node] = router
        return self

    def run(self, state: State, verbose: bool = False) -> State:
        """执行状态机直到终止或达到最大步数"""
        current = self.entry
        steps = 0
        self.history = []

        while current and steps < self.MAX_STEPS:
            steps += 1
            node = self.nodes.get(current)
            if not node:
                raise ValueError(f"未知节点：{current}")

            exec_rec = NodeExecution(
                node_name=current,
                status=NodeStatus.RUNNING,
                started_at=time.time(),
                input_snapshot=state.snapshot(),
            )
            if verbose:
                print(f"  [{steps}] ▶ 执行节点：{current}")

            delta, err, retries = node.run(state)
            exec_rec.finished_at = time.time()
            exec_rec.duration_ms = (exec_rec.finished_at - exec_rec.started_at) * 1000
            exec_rec.retry_count = retries

            if err:
                exec_rec.status = NodeStatus.FAILED
                exec_rec.error = err
                state.set("_last_error", err)
                if verbose:
                    print(f"      ✗ 失败：{err}")
            else:
                exec_rec.status = NodeStatus.SUCCESS
                exec_rec.output_delta = delta
                state.update(delta)
                if verbose:
                    print(f"      ✓ 完成（{exec_rec.duration_ms:.0f}ms）")

            self.history.append(exec_rec)
            self.checkpoints.append({
                "step": steps,
                "node": current,
                "state": state.snapshot(),
            })

            # 路由到下一个节点
            router = self.edges.get(current)
            if router is None:
                break
            current = router(state)

        if steps >= self.MAX_STEPS:
            state.set("_hit_max_steps", True)

        return state

    def replay_summary(self) -> List[dict]:
        """生成执行回放摘要（用于运行记录）"""
        return [e.to_dict() for e in self.history]
