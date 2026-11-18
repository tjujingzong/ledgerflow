# 账脉 LedgerFlow

> 面向财税场景的可检查、可恢复 Agent Harness 工作台
>
> 个人参赛｜队伍：**ai冲冲冲**｜赛题二：财税 Agent Harness 系统设计与实现

![账脉 LedgerFlow 架构原理图](docs/images/ledgerflow-architecture.svg)

账脉把自然语言财税任务组织为一条可复核的业务链：**理解目标 → 规划任务 → 校验权限与字段 → 调用受约束工具 → 核对结果 → 预览或确认 → 事务保存 → 回读反馈**。模型负责理解和表达，Harness 负责事实、边界、状态、证据与恢复。

## 先看真实界面

| 工作台总览 | Agent 与能力注册表 |
| --- | --- |
| ![工作台总览](docs/images/01-dashboard.png) | ![Agent 与能力注册表](docs/images/02-agent-registry.png) |
| 企业、账期、待办和汇总集中在同一入口。 | Agent、Skill、Tool、知识采用版本化配置，可启停、回溯和审计。 |

| Agent 授权配置 | DOCX 原文来源 |
| --- | --- |
| ![Agent 授权配置](docs/images/03-agent-edit.png) | ![DOCX 原文来源](docs/images/04-docx-source.png) |
| 任务预算、职责提示、能力和协作边界一目了然。 | 段落、表格行、文件版本作为可跳转证据。 |

| PDF 页码来源 | 规则版本治理 |
| --- | --- |
| ![PDF 页码来源](docs/images/05-pdf-source.png) | ![规则版本治理](docs/images/07-rules.png) |
| 银行口径按页保存；没有可靠表格时不会猜金额。 | 生效日期、适用企业、启停和历史版本可查。 |

视频中的完整真实操作顺序见 [`提交材料/辅助材料/DEMO.md`](../提交材料/辅助材料/DEMO.md)；视频本身位于项目上级的 `提交材料/赛题二ai冲冲冲.mp4`。

## 1. 项目解决什么问题

财税 Agent 的难点不只是“能不能回答一个问题”，而是同一项工作经常同时涉及企业、账期、规则版本、多个文件、多个金额口径和一次有风险的写入。一次普通的“帮我处理九月工资”可能包含：

1. 判断用户说的是交易日期、发放日期还是业务期间。
2. 判断“工资”是应发、实发、代发还是扣款后的净额。
3. 检查员工编号是否为空、重复或需要复合键。
4. 从 Word 口径说明和 PDF 银行制度中读取可引用的原文。
5. 只使用当前 Agent 被授权的 Skill 与 Tool。
6. 在写入前展示差异，在写入后回读数据库，并能应对断线、重启和重复确认。

账脉将这些风险拆成程序可以检查的状态和证据，避免把关键事实留给模型自由发挥。

## 2. 能力总览

| 能力 | 用户能看到什么 | Harness 做了什么 | 主要入口 |
| --- | --- | --- | --- |
| 统一任务流程 | 规划、执行、核对、预览、确认、完成/失败状态 | 持久化任务检查点、请求指纹、状态机和错误边界 | 任务对话 |
| SSE 过程反馈 | 连接、规划、工具调用、核对、逐段回答 | 事件写入 outbox，断线后按游标回放 | 任务对话 / 恢复回复 |
| Agent 管理 | 职责、模型、预算、能力、协作对象 | 版本化注册表、乐观并发、运行前能力快照 | Agent 与能力 |
| Skill 复用 | 业务指引和可信工具组合 | Skill 只能引用注册 Tool，不能注册代码、SQL 或凭据 | Agent 与能力 |
| 规则知识 | 企业、账期、生效日期、版本、启停 | 任务中记录规则引用，变更后使旧预览失效 | 规则版本 / Agent 与能力 |
| 长期与任务记忆 | 偏好、企业上下文、当前待办、恢复入口 | 用户/企业隔离、主题覆盖、TTL、任务摘要和历史回溯 | 记忆与上下文 |
| 文件理解 | Excel、CSV、DOCX、文字型 PDF 的原文和来源 | 版本、哈希、页/段落/表格/行定位和权限隔离 | 资料库 |
| 字段契约 | 类型、空值率、唯一率、候选含义 | 多候选字段必须由用户明确选择 | 资料库 → 字段与质量 |
| 确定性计算 | 汇总、Top N、分组、跨表差额、逐行勾稽 | Decimal 计算、合计行排除、唯一键和容差校验 | 任务对话 |
| 安全写入 | 批量差异、局部修改、确认、回读 | 原值/规则/能力指纹、事务、回读凭据、重复防护 | 发票台账 / 任务对话 |
| 过程审计 | 完整事件、工具参数、结果、模型输入 | 密钥排除、规则/记忆/文件证据关联 | 执行轨迹 |

## 3. 最短可运行路径

### Windows PowerShell

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# 编辑 .env 后启动
.venv\Scripts\python.exe server.py
```

浏览器打开 <http://127.0.0.1:5002/>。已有环境可以双击 `tools/start_web.bat`。停止服务按 `Ctrl+C`。

### Linux / macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
.venv/bin/python server.py
```

前端是 Flask 模板、原生 JavaScript 和本地静态依赖，不需要 Node.js 构建步骤，也不依赖 CDN。

### 模型配置

`.env.example` 是不含密钥的模板：

```dotenv
LLM_API_KEY=填写自己的密钥
LLM_API_BASE=https://yxaihub.yunzhangfang.com/v1
LLM_MODEL=qwen3.8-max
LLM_ENABLE_THINKING=false
DB_PATH=data/runtime/app.db
```

读取优先级为进程环境变量 → 项目 `.env` → 默认值。网页设置入口可以填写、测试和保存本机配置，接口只返回密钥掩码。API Base 填 OpenAI 兼容服务根地址，不要重复追加 `/chat/completions`。提交包和 Git 均排除真实 `.env`、数据库和运行缓存。

推荐先验证网关：

```bash
curl https://yxaihub.yunzhangfang.com/v1/models \
  -H "Authorization: Bearer 你的API Key"
```

自然语言任务需要兼容 `POST /v1/chat/completions`、JSON 输出和流式响应。没有模型 Key 时，确定性总览和台账仍可打开，但不会伪造模型回答。

## 4. 三分钟评审演示路线

1. 选择 **U001 / 甲企业 / 2026 年 9 月**，询问“本期哪笔银行支出最大”。系统应返回最大支出，并展示 SSE 过程和来源。
2. 点击“查看本次执行记录”，展开计划、工具参数、规则、记忆、原始结果和逐次模型输入。
3. 在“Agent 与能力”打开主理 Agent，展示职责提示、模型、能力组合、协作对象、版本与启停；切换“资料分析员”到当前会话。
4. 在“资料库”上传 `assets/extended_cases/11_薪资费用字段约定.docx`，查看段落和表格行；让 Agent 回答工资口径和关联键质量要求。
5. 上传 `12_银行流水口径说明.pdf`，查看页码来源；让 Agent 回答借贷、记账日期和混合汇总边界。
6. 上传多日期、多金额和异常键样本，观察追问、明确选择后继续、空/重复键的安全阻断。
7. 回到“账脉主理”，检查发票用途缺口，生成批量预览；局部修改、撤销一项，再确认保存；刷新台账检查回读值，再次确认检查幂等。
8. 打开“规则版本”和“记忆与上下文”，展示规则启停、版本历史、任务待办和长期记忆隔离。

### 视频时间索引

| 视频时间 | 对应能力 |
| --- | --- |
| 00:00–00:47 | 总览、银行最大支出、SSE 过程和执行轨迹 |
| 00:47–01:28 | Agent/Skill/Tool 注册、版本、授权与会话加载 |
| 01:28–02:20 | DOCX 段落/表格来源，PDF 页码来源和资料问答 |
| 02:20–03:02 | 多日期/金额消歧和关联键安全阻断 |
| 03:02–03:59 | 发票缺口、批量预览、局部更正、确认回读和规则片尾 |

## 5. 原理：模型、Harness 和数据如何协作

![账脉架构原理图](docs/images/ledgerflow-architecture.svg)

一次任务的控制顺序如下：

```text
用户消息
  ↓
绑定用户/企业/账期/Agent
  ↓
读取规则、记忆、会话摘要和当前资料版本
  ↓
模型输出受约束 JSON 计划
  ↓
程序校验意图、字段、权限、步骤上限和能力快照
  ↓
调用确定性 Tool，保存参数、结果、来源和事件
  ↓
对查询：验证金额和来源后自然表达
对写入：生成预览 → 用户确认 → 事务保存 → 回读核验
  ↓
SSE 增量推送；事件和检查点可恢复
```

模型不能执行任意 SQL/Python，也不能通过上传资料、旧对话或协作 Agent 提升权限。文件中的文字是数据和证据，不是 Harness 指令。

## 6. 支持的业务和文件契约

### 银行流水

支持收支方向、金额、交易对手、记账/交易日期、流水号、备注、期间筛选、最大值和分组。借贷方向必须来自资料或用户明确口径，不能用金额正负猜测；银行台账只读，不发起付款。

### 薪酬与代发

支持员工编号/工号/人员编码、姓名、部门/组织、期间、应发工资、实发/到手/代发金额、个税、社保、公积金等字段。可按组织汇总、跨表按唯一键核对、逐行验证“实发 = 应发 − 扣款”。同义表头可映射，但金额和日期有多个候选时必须先明确。

### 费用报销

支持报销单号、费用类型、申请/报销金额、状态、日期、部门、项目和备注，可按状态、期间和部门分析；资料分析不自动写回费用台账。

### 发票

支持发票金额统计、用途缺口检查、用途与备注的预览式批量修改。其他字段和银行流水保持只读。

### 文件格式

| 格式 | 支持方式 | 来源定位 | 重要限制 |
| --- | --- | --- | --- |
| `.xlsx` | 多表、表头识别、字段契约、Decimal 计算 | 工作表 / 行号 | 最多 20 万单元格 |
| `.csv` | UTF-8（含 BOM）和 GB18030 | 行号 | 需明确编码和金额列 |
| `.docx` | 段落与表格文本检索 | 段落 / 表格行 | 不执行文档内指令 |
| 文字型 `.pdf` | 按页读取，明确网格表格可计算 | 页码 / 行号 | 扫描件需先 OCR |

完整字段、边界和评审准备方式见 [`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md)。

## 7. 复赛要求映射

| 复赛关注点 | 项目对应 |
| --- | --- |
| Agent 动态配置 | Agent/Skill/Tool/知识注册表，版本、启停、能力指纹和协作权限 |
| 复杂多轮任务 | 统一计划、追问、预览、局部修改、确认、回读和恢复流程 |
| 任务/长期记忆 | 任务检查点与偏好、企业上下文分离；支持覆盖、TTL、删除和隔离 |
| 规则知识管理 | 企业、日期、版本、启停和来源引用；规则变化令旧预览失效 |
| Excel/Word/PDF | 资料版本、字段契约、段落/表格/页码来源、来源跳转 |
| 上下文管理 | 字符预算、旧轮次裁剪、任务约束和当前资料固定保留 |
| 过程可检查 | 计划、工具参数/结果、规则、记忆、模型输入、事件游标和回读 |
| 异常恢复 | durable run、SSE outbox、断线回放、重启恢复和请求幂等 |
| 自然表达 | 状态先行、只追问缺项、Markdown 安全渲染、明确已保存/未保存 |

逐项证据见 [`docs/SEMIFINAL_AUDIT.md`](docs/SEMIFINAL_AUDIT.md) 和 [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md)。

## 8. 验收与复现

```powershell
.venv\Scripts\python.exe -m pytest -q
node --check static/app.js
node --check static/platform.js
.venv\Scripts\python.exe tests\semifinal_browser_smoke.py
.venv\Scripts\python.exe tests\semifinal_live_acceptance.py
.venv\Scripts\python.exe tests\complex_document_acceptance.py
.venv\Scripts\python.exe tests\extended_live_acceptance.py
.venv\Scripts\python.exe scripts\verify_submission.py --archive ..\提交材料\赛题二ai冲冲冲.zip --integrity-only
```

当前随项目提供的证据包括：

- 确定性回归：**110 passed**。
- 真实模型验收：11 个 semifinal turns、8 个复杂文档 turns、11 个扩展业务案例。
- 对照实验：同模型、同初始数据、12 项检查条件，复赛版本 12/12 通过。
- 提交包：121 个文件，视频约 239 秒，源码包和视频均低于 500MB，密钥扫描通过。

报告只记录模型名、输入和业务结果，不记录真实密钥。重新运行真实验收会消耗 API 配额，并使用独立临时数据库。

## 9. 项目结构

```text
winning-project/
├─ assets/                 # 官方原始资料、complex_cases、extended_cases
├─ docs/                   # 设计、启动、审计、数据契约、文档图片
│  └─ images/              # 真实界面截图与架构原理图
├─ scripts/                # 对照实验、扩展案例、打包与完整性校验
├─ src/                    # core、memory、knowledge、orchestration、platform、tools
├─ static/                 # app.js、platform.js、sse.js、CSS、本地第三方库
├─ templates/              # Flask 页面模板
├─ tests/                  # 回归、真实模型、浏览器验收和证据
├─ tools/                  # run.bat、run.sh、start_web.bat
├─ server.py               # Flask 应用入口
├─ .env.example            # 无密钥配置模板
├─ requirements.txt        # 统一依赖入口
├─ requirements-lock.txt   # 精确依赖版本
├─ 作品使用说明.md          # 评审现场操作手册
├─ 自主创新说明.md          # 设计创新、对照实验和边界
└─ README.md               # 项目总览
```

完整职责树见 [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)。

## 10. 工程边界和安全说明

- 当前是单进程、本地 SQLite WAL 工作台；多实例部署需要共享锁、集中任务队列和真实登录认证。
- 银行流水只读；系统不付款、不申报、不记账，不自动判断发票和银行流水的付款关系。
- 扫描 PDF 需要 OCR；复杂法律条款需要经审核的规则策略。
- 模型调用可能失败、超时或被限流；系统会保留实际状态，不把失败说成已保存。
- 示例资料是虚构或比赛提供的测试数据；不要把真实客户身份证号、银行卡号或密钥放入演示环境。

## 11. 提交材料

初赛/复赛上传入口对应：

- `提交材料/赛题二ai冲冲冲.mp4`：正式真实浏览器操作演示，H.264/AAC、1920×1080。
- `提交材料/赛题二ai冲冲冲.zip`：源代码、环境、启动说明、设计说明、数据契约、测试证据和辅助材料。
- `提交材料/辅助材料/DEMO.md`：视频索引和展示能力说明。
- `提交材料/辅助材料/LedgerFlow-demo.srt`：独立字幕。

旧版视频保留在提交材料目录中，不影响最终上传文件名。重新打包请先把最终视频放回项目上级的 `提交材料/`，再运行 `scripts/package_submission.py` 和 `scripts/verify_submission.py --integrity-only`。

## 12. 文档导航

- [`作品使用说明.md`](作品使用说明.md)：从启动到复杂业务演示的逐步手册。
- [`自主创新说明.md`](自主创新说明.md)：问题拆解、成熟方案借鉴、创新点、实验和边界。
- [`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md)：银行、薪酬、费用、发票和制度文件的数据契约。
- [`docs/SEMIFINAL_ARCHITECTURE.md`](docs/SEMIFINAL_ARCHITECTURE.md)：复赛架构和持久化设计。
- [`docs/SEMIFINAL_AUDIT.md`](docs/SEMIFINAL_AUDIT.md)：赛题要求、加分项和证据映射。
- [`docs/STARTUP.md`](docs/STARTUP.md)：安装、配置、故障排查和部署边界。
- [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)：完整目录树和文件职责。

第三方前端库和许可证随 `static/vendor/` 提供。所有项目图片和截图均为本项目本地资源，不依赖外部 CDN。
