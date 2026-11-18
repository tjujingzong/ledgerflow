# 项目文件架构

`winning-project` 是可直接运行和复核的源码项目。目录按“应用代码、验收工具、文档、运行脚本”分层，运行数据库和密钥由本地生成，不进入仓库。

## 目录树

```text
winning-project/
├─ assets/                              # 主办方原始资料与可复核扩展案例
│  ├─ 01_参赛说明.docx
│  ├─ 02_示例数据.xlsx
│  ├─ 03_业务规则.docx
│  ├─ complex_cases/                   # 8 份合成业务文件、README、expected.json
│  └─ extended_cases/                  # 银行/薪酬/费用字段变体与数据契约样本
├─ data/
│  └─ README.md                        # 运行数据、备份与隔离说明
├─ docs/
│  ├─ DESIGN.md                        # 工程设计与方案取舍
│  ├─ EXPERIMENTS.md                   # 实验方法、对照结果与限制
│  ├─ PROJECT_STRUCTURE.md             # 本文件：目录树与职责
│  ├─ REQUIREMENTS.md                  # 官网要求与实现映射
│  ├─ SEMIFINAL_ARCHITECTURE.md        # 复赛架构、状态与恢复
│  ├─ SEMIFINAL_AUDIT.md               # 要求、加分项与证据逐项审计
│  ├─ STARTUP.md                       # 安装、配置、启动和故障排查
│  └─ DATA_CONTRACT.md                 # 支持业务、格式、字段语义与统一验收
├─ scripts/
│  ├─ benchmark_semifinal.py           # 初赛/复赛同模型对照实验
│  ├─ build_extended_cases.py          # 可重复生成扩展资料样本
│  ├─ build_extended_workbooks.mjs     # 可选 Artifact Tool 表格制样与预览
│  ├─ package_submission.py            # 白名单打包源码、证据和演示材料
│  └─ verify_submission.py             # ZIP 完整性、全新安装和真实 API 校验
├─ src/
│  ├─ config/
│  │  └─ settings.py                   # .env、环境变量和模型/数据库配置
│  ├─ core/
│  │  ├─ agent_loop.py                 # 规划、工具执行、结果表达和输入快照
│  │  ├─ answer_verification.py         # 文件汇总回复金额校验与确定性纠正
│  │  ├─ context.py                    # 上下文预算、任务槽位和模型输入
│  │  ├─ errors.py                     # 面向用户的领域错误
│  │  └─ llm_client.py                 # Chat Completions、JSON 和 SSE 流式客户端
│  ├─ data/
│  │  ├─ database.py                   # SQLite 连接、事务和 WAL
│  │  ├─ importer.py                   # 原始 Excel/规则首次导入
│  │  └─ models.py                     # 数据模型和持久化查询
│  ├─ knowledge/
│  │  ├─ knowledge_base.py             # 规则/资料版本、启停和检索
│  │  └─ rule_engine.py                # 规则解析、有效版本和校验
│  ├─ memory/
│  │  └─ memory_manager.py             # 用户偏好、企业上下文和有效期
│  ├─ orchestration/
│  │  ├─ conversation.py               # 会话、缺口追问、任务恢复和授权
│  │  └─ task_service.py               # 预览、确认、事务、回读和幂等
│  ├─ platform/
│  │  ├─ api.py                        # 平台 API
│  │  ├─ batches.py                    # 批量预览、局部修订和批次状态
│  │  ├─ context.py                    # 文件/Agent/Skill 的上下文组装
│  │  ├─ documents.py                  # Excel、CSV、Word、PDF、字段契约和来源定位
│  │  ├─ registry.py                   # Agent、Skill、Tool 注册与版本
│  │  ├─ runs.py                       # 执行记录、阶段、输入快照和恢复
│  │  ├─ schema.py                     # 平台 SQLite 表结构与增量初始化
│  │  └─ tool_definitions.py            # 可调用工具白名单与能力声明
│  └─ tools/
│     ├─ analytics.py                  # 银行/发票语义查询、排序和汇总
│     └─ finance_tools.py              # 财税读写工具与权限边界
├─ static/
│  ├─ app.js                           # 对话、SSE、Markdown 和主工作台交互
│  ├─ platform.js                      # Agent、资料、规则、记忆和执行轨迹页面
│  ├─ sse.js                            # 事件流连接、重连和阶段状态
│  ├─ style.css                         # 统一视觉系统与响应式布局
│  └─ vendor/                           # 本地第三方前端库，无 CDN 依赖
├─ templates/
│  └─ index.html                        # 单页工作台骨架
├─ tests/
│  ├─ test_*.py                         # 回归、字段契约和边界测试
│  ├─ complex_document_acceptance.py    # 复杂 Excel/Word/PDF 的真实网关验收
│  ├─ extended_live_acceptance.py       # 换字段、银行/薪酬/费用与异常真实验收
│  ├─ semifinal_live_acceptance.py      # 真实 API 复赛场景验收
│  ├─ semifinal_browser_smoke.py        # Playwright 配置、文件和移动端验收
│  └─ artifacts/                         # 最终验收证据（不含密钥和运行数据库）
├─ tools/
│  ├─ run.bat                           # Windows：安装统一依赖并跑回归
│  ├─ run.sh                            # Linux/macOS：安装统一依赖并跑回归
│  └─ start_web.bat                     # Windows：启动本地网页
├─ .env.example                         # 模型与数据库配置模板
├─ .gitignore                            # 密钥、数据库、缓存和构建产物过滤规则
├─ 00_评审入口.md                        # 评审阅读顺序与最短演示
├─ README.md                             # 项目总览、快速开始和导航
├─ server.py                             # Flask 应用、API、SSE 和网页入口
├─ requirements.txt                      # 运行/测试/浏览器验收统一依赖
├─ requirements-lock.txt                 # 已验证的精确版本
├─ pytest.ini                            # 测试发现和 Python 路径配置
├─ 作品使用说明.md                       # 分场景操作说明
└─ 自主创新说明.md                       # 创新点、基线与证据
```

## 文件数量与提交边界

目录树按职责展示，省略 Python 包的 `__init__.py` 和前端图标等细项。`assets/extended_cases/` 中的样本专门覆盖新表头、跨月、零值、负数、重复键和同义字段；完整口径见 `docs/DATA_CONTRACT.md`。`static/vendor/` 随项目分发前端依赖，避免评审时依赖 CDN。

`data/runtime/` 只在本地运行时创建，数据库中包含上传资料原文和任务凭据；`.env` 只保存本机模型配置。两者均被 `.gitignore` 过滤，打包脚本也会再次检查。`tests/artifacts/` 只分发最终复核需要的 JSON/文本证据，浏览器截图、失败中间报告和临时数据库不属于提交包。

## 外层目录与提交材料

```text
yunzhangfang/
├─ winning-project/                      # Git 源码项目，本文件描述的目录
├─ 提交材料/                             # 最终交付，独立于源码
│  ├─ 赛题二ai冲冲冲.zip                 # 源码、说明、证据和同一份演示视频
│  ├─ 赛题二ai冲冲冲.mp4                 # 平台视频上传入口
│  ├─ 提交说明.txt                        # 上传文件与大小/SHA-256
│  └─ 辅助材料/                          # 字幕、解说稿与最终完整性报告
├─ archive/                              # 本机历史资料，不提交源码或 ZIP
└─ …                                     # 原始赛题资料，保留在项目外
```

仅克隆 Git 仓库时只会得到源码项目；媒体和本机历史目录不会自动出现。提交 ZIP 解压后，`LedgerFlow/` 与 `提交材料/` 并列，ZIP 顶层还有 `MANIFEST.json`。

## 脚本与依赖入口

| 位置 | 作用 | 使用条件 |
| --- | --- | --- |
| `tools/start_web.bat` | 从任意当前目录定位项目根目录并启动网页 | 已建立 `.venv` 并安装依赖 |
| `tools/run.bat` / `tools/run.sh` | 创建虚拟环境、安装依赖、运行回归 | Python 已安装；Unix 用 `bash tools/run.sh` |
| `scripts/*.py` | 实验、打包与全新安装校验 | 在项目根目录使用项目虚拟环境运行 |
| `scripts/build_extended_cases.py` / `build_extended_workbooks.mjs` | 可选合成资料制样 | 使用 bundled Python 的 python-docx/reportlab 与 bundled Node 的 Artifact Tool；应用运行和验收不需重新制样 |
| `src/tools/` | 业务工具实现 | 由 Harness 按权限调用，不是人工启动脚本 |
| `requirements.txt` | 应用、回归、浏览器验收的统一安装入口 | 普通安装使用；浏览器内核按需另装 |
| `requirements-lock.txt` | 同一套依赖及传递依赖的精确版本 | 复现 Windows / Python 3.13.5 验收环境 |

## 运行时关系

```text
浏览器
  │  HTML / JSON / SSE
  ▼
server.py
  ├─ src/platform/        配置、资料、执行记录和事件流 API
  ├─ src/core/            模型规划、上下文预算、回答流
  ├─ src/orchestration/   会话和任务生命周期
  ├─ src/tools/           受约束的查询/变更工具
  ├─ src/knowledge/       规则版本和规则校验
  ├─ src/memory/          用户/企业记忆
  └─ src/data/             SQLite WAL、事务、导入和回读
```

一次变更任务只有在模型计划通过 Schema 校验、工具结果形成预览、用户明确确认、原记录与规则指纹再次匹配后才写入数据库；写入后立即回读并把凭据写入执行轨迹。这样目录分层与赛题要求的任务记忆、规则文档、上下文管理、工具执行、过程可检查和自然表达一一对应。
