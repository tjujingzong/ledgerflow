# -*- coding: utf-8 -*-
"""真实 LLM tool calling 往返联调脚本。

这是需要显式调用模型的联调脚本，不纳入默认 pytest 单元测试。
设置 DEEPSEEK_API_KEY 后可直接运行：
    .venv\\Scripts\\python.exe tests\\test_tool_roundtrip.py
"""
import json
import os
import sys
import httpx

API_BASE = os.getenv("DEEPSEEK_API_BASE", "https://speed10.toter.me/v1")
API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not API_KEY:
        print("SKIP: 未设置 DEEPSEEK_API_KEY，跳过真实 LLM tool calling 测试")
        return

    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    tools = [{
        "type": "function",
        "function": {
            "name": "query_invoice_amounts",
            "description": "查询指定企业某月份的发票金额统计",
            "parameters": {
                "type": "object",
                "properties": {
                    "company_id": {"type": "string", "description": "企业编号，C001=甲企业, C002=乙企业"},
                    "month": {"type": "integer", "description": "月份，1-12"},
                    "year": {"type": "integer", "description": "年份，如 2026"}
                },
                "required": ["company_id", "month", "year"]
            }
        }
    }]

    msgs = [
        {"role": "system", "content": "你是财税助手。需要业务数据时必须调用工具，不能凭空编造。"},
        {"role": "user", "content": "帮我查一下甲企业 2026 年 9 月的发票总额和银行收支。"},
    ]

    r = httpx.post(f"{API_BASE}/chat/completions", headers=headers, json={
        "model": MODEL, "messages": msgs, "tools": tools, "tool_choice": "auto", "temperature": 0.2,
    }, timeout=60)
    r.raise_for_status()
    d = r.json()
    msg = d["choices"][0]["message"]
    print("第一轮 tool_calls:", json.dumps(msg.get("tool_calls"), ensure_ascii=False, indent=2))
    print("content:", msg.get("content"))

    # 模拟工具返回
    if msg.get("tool_calls"):
        msgs.append(msg)
        msgs.append({
            "role": "tool",
            "tool_call_id": msg["tool_calls"][0]["id"],
            "content": json.dumps({"企业": "C001", "月份": "2026-09", "发票张数": 10, "价税合计总额": 9622.06}, ensure_ascii=False)
        })
        r2 = httpx.post(f"{API_BASE}/chat/completions", headers=headers, json={
            "model": MODEL, "messages": msgs, "tools": tools, "temperature": 0.2,
        }, timeout=60)
        r2.raise_for_status()
        d2 = r2.json()
        print("\n第二轮回复:", d2["choices"][0]["message"].get("content"))


if __name__ == "__main__":
    main()
