# -*- coding: utf-8 -*-
"""
深度记忆系统：工作记忆 + 长期记忆 + 语义聚类

设计原理（调研总结）：
1. 短期工作记忆：滑动窗口对话历史，支持上下文拼接
2. 长期情景记忆：跨会话的任务进度、偏好、经验
3. 长期语义记忆：客观事实、业务规则（复用知识库）
4. 长期程序记忆：常用操作流程（可学习）
5. 混合检索：精确匹配 + 关键词加权 + LLM 重排序

关键创新（区分度设计）：
- 记忆重要性评分：LLM 自动评估，低于阈值不存储
- 记忆过期机制：根据时效性自动衰减
- 记忆聚合：相同主题的多条记忆合并为摘要
"""
import hashlib
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any
from .memory_manager import MemoryManager


class AdvancedMemorySystem(MemoryManager):
    """
    继承 MemoryManager，增加高级功能：
    - 重要性自动评分
    - 主题聚类与摘要
    - 跨会话记忆恢复
    - 记忆质量监控
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._memory_embeddings = {}  # 简易哈希索引（无向量库时用）

    def evaluate_importance(self, user_id: str, company_id: Optional[str],
                           content: str) -> float:
        """
        评估记忆重要性（0-1）。
        实际实现可用规则或 LLM，这里用启发式评分。
        """
        score = 0.0

        # 1. 显式指令增强
        if any(kw in content for kw in ["记住", "保存", "以后用这个"]):
            score += 0.3

        # 2. 偏好声明
        if any(kw in content for kw in ["喜欢", "偏好", "习惯", "应该"]):
            score += 0.2

        # 3. 任务进度关键字
        if any(kw in content for kw in ["正在查", "还需要", "下一步", "未完成"]):
            score += 0.2

        # 4. 重复出现（简单计数）
        similar = [m for m in self.list_memories(user_id, company_id)
                   if self._jaccard_similarity(content, m.content) > 0.5]
        score += min(0.3, len(similar) * 0.1)

        return min(1.0, max(0.0, score))

    def _jaccard_similarity(self, a: str, b: str) -> float:
        """Jaccard 相似度（轻量级文本相似）"""
        set_a = set(a.split())
        set_b = set(b.split())
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set_b
        union = set_a | set_b
        return len(intersection) / len(union)

    def save_long_term_memory(
        self, user_id: str, company_id: Optional[str],
        content: str, tags: List[str] = None, importance: float = None,
        expire_days: Optional[int] = 30
    ) -> str:
        """智能保存长期记忆（自动评分 + 去重 + 过期）"""
        if importance is None:
            importance = self.evaluate_importance(user_id, company_id, content)

        if importance < 0.2:  # 阈值过滤
            return ""

        # 简单去重：哈希查重
        h = hashlib.md5(content.encode()).hexdigest()[:8]
        if h in self._memory_embeddings:
            return self._memory_embeddings[h]  # 已存在则返回原 ID

        memory_id = super().save_long_term_memory(
            user_id, content=content, memory_type="context",
            company_id=company_id, importance=importance,
            ttl_days=expire_days or 30, tags=tags or []
        )

        self._memory_embeddings[h] = memory_id
        return memory_id

    def retrieve_relevant_memories(
        self, user_id: str, company_id: Optional[str],
        query: str, k: int = 3
    ) -> List[Dict[str, Any]]:
        """
        混合检索相关记忆：
        1. 关键词加权匹配
        2. 按相关性排序
        3. 取前 K 条
        """
        all_memories = self.list_memories(user_id, company_id)
        scored = []

        for m in all_memories:
            if m.is_deleted:
                continue
            # 关键词得分
            score = 0.0
            query_words = query.split()
            for w in query_words:
                if w in m.content:
                    score += 1.0
                if any(w in tag for tag in m.tags):
                    score += 0.5
            # 重要性加成
            score *= m.importance
            scored.append((score, m))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [{"memory": m, "score": s} for s, m in scored[:k]]

    def aggregate_similar_memories(self, user_id: str, company_id: Optional[str]) -> int:
        """
        将相似的记忆聚合成摘要（减少冗余）。
        返回聚合成数。
        """
        memories = [m for m in self.list_memories(user_id, company_id) if not m.is_deleted]
        clusters = []
        threshold = 0.6

        for m in memories:
            placed = False
            for cluster in clusters:
                if self._jaccard_similarity(m.content, cluster["representative"]) > threshold:
                    cluster["members"].append(m)
                    placed = True
                    break
            if not placed:
                clusters.append({"representative": m.content, "members": [m]})

        # 合并小规模簇（<3 条）
        merged_count = 0
        for cluster in clusters:
            if len(cluster["members"]) >= 3:
                summary = f"【记忆聚合】共有 {len(cluster['members'])} 条相似记录："
                summary += "；".join([m.content[:50] for m in cluster["members"][:5]])
                self.save_long_term_memory(
                    user_id, company_id,
                    content=summary,
                    tags=["聚合记忆"],
                    importance=max(m.importance for m in cluster["members"])
                )
                # 标记旧记忆为软删除
                for m in cluster["members"]:
                    self.delete_memory(m.memory_id, user_id)
                merged_count += 1

        return merged_count

    def export_memory_summary(self, user_id: str, company_id: Optional[str]) -> str:
        """导出当前记忆的摘要（用于跨会话恢复）"""
        memories = [m for m in self.list_memories(user_id, company_id)
                   if not m.is_deleted and m.memory_type == "context"]
        if not memories:
            return "无活跃记忆"

        lines = ["=== 当前记忆摘要 ==="]
        for m in sorted(memories, key=lambda x: x.importance, reverse=True)[:10]:
            lines.append(f"[{m.importance:.2f}] {m.content[:100]}")
        return "\n".join(lines)
