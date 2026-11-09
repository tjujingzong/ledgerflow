# 运行数据目录

程序运行时生成的 SQLite 数据库统一放在 `data/runtime/`：

- `app.db`：命令行应用数据
- `streamlit.db`：Web 界面数据
- `demo_agent.db`：Agent 演示数据

该目录已加入 `.gitignore`，可通过删除目录安全重建。
