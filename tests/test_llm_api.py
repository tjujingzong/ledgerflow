# -*- coding: utf-8 -*-
"""真实 LLM 接口连通性和 function calling 支持测试。

这是需要显式调用模型的联调脚本，不纳入默认 pytest 单元测试。
设置 DEEPSEEK_API_KEY 后可直接运行：
    .venv\\Scripts\\python.exe tests\\test_llm_api.py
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
        print("SKIP: 未设置 DEEPSEEK_API_KEY，跳过真实 LLM 接口测试")
        return

    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}

    # 1. 基础对话测试
    print("=== 测试 1: 基础对话 ===")
    try:
        r = httpx.post(f"{API_BASE}/chat/completions", headers=headers, json={
            "model": MODEL,
            "messages": [{"role": "user", "content": "用一句话说明什么是发票价税合计。"}],
            "temperature": 0.3,
            "max_tokens": 200,
        }, timeout=60)
        print("Status:", r.status_code)
        data = r.json()
        print(json.dumps(data, ensure_ascii=False, indent=2)[:1500])
    except Exception as e:
        print("ERROR:", e)

    # 2. Function calling 测试
    print("\n=== 测试 2: Function Calling ===")
    tools = [{
        "type": "function",
        "function": {
            "name": "query_invoice_amounts",
            "description": "查询指定企业某月份的发票金额统计",
            "parameters": {
                "type": "object",
                "properties": {
                    "company_id": {"type": "string", "description": "企业编号，如 C001"},
                    "month": {"type": "integer", "description": "月份，1-12"},
                    "year": {"type": "integer", "description": "年份"}
                },
                "required": ["company_id", "month"]
            }
        }
    }]
    try:
        r = httpx.post(f"{API_BASE}/chat/completions", headers=headers, json={
            "model": MODEL,
            "messages": [{"role": "user", "content": "帮我查一下甲企业9月的发票总额"}],
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.3,
        }, timeout=60)
        print("Status:", r.status_code)
        data = r.json()
        print(json.dumps(data, ensure_ascii=False, indent=2)[:2000])
    except Exception as e:
        print("ERROR:", e)


if __name__ == "__main__":
    main()
