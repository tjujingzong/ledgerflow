#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv 2>/dev/null || true
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
echo "Web UI: .venv/bin/python server.py"
echo "LLM smoke test: export DEEPSEEK_API_KEY then run tests/live_agent_smoke.py"
