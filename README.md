# 账脉 LedgerFlow

面向财税场景的 Agent Harness 工作台。系统把一次自然语言请求组织成“理解目标 → 规划 → 工具执行 → 结果核对 → 预览/确认 → 回读反馈”的可检查任务，并将任务进度、规则、记忆、上下文和执行证据分开保存。

参赛信息：个人参赛，队伍 **ai冲冲冲**，赛题二「财税 Agent Harness 系统设计与实现」。

## 项目亮点

- **可恢复任务**：任务进度、待补信息、预览、确认凭据和幂等结果持久化，断线或重启后可继续查看。
- **证据链执行**：每个阶段记录计划、工具参数、原始结果、规则/记忆依据和模型输入快照；前端可展开检查。
- **安全变更流程**：修改先生成绑定原记录与规则指纹的预览，确认时再次校验权限和版本，事务保存并回读核验。
- **统一语义工具**：银行流水、发票和上传资料共用筛选、排序、Top N、分组汇总、跨文件核对等受约束工具，避免把 SQL/Python 交给模型。
- **动态能力配置**：网页可管理 Agent、Skill、资料版本、规则版本和用户/企业记忆，不需改代码重启。
- **自然交互**：SSE 阶段状态与增量回答、Markdown 渲染、来源定位和移动端布局均已覆盖。

## 快速开始

要求 Python 3.10+，推荐使用本次验收的 Python 3.13；首次安装需要访问 PyPI，自然语言任务需要有效的模型 API。前端直接使用本地 HTML/CSS/JavaScript，无需安装 Node.js 或构建前端；SQLite 随 Python 提供。

在项目根目录打开 PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# 编辑 .env，填写模型接口、密钥和模型名称
.venv\Scripts\python.exe server.py
```

浏览器打开 <http://127.0.0.1:5002/>，终端保持运行，按 Ctrl+C 停止。已有虚拟环境也可双击 `tools/start_web.bat`。

Linux/macOS：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
# 编辑 .env 后启动
.venv/bin/python server.py
```

`requirements.txt` 统一包含运行、回归和浏览器验收的 Python 依赖，原开发/UI 依赖文件已合并。需要复现最终 Windows / Python 3.13.5 验收环境时，将安装命令中的文件替换为 `requirements-lock.txt`；它包含同一套依赖的精确版本及传递依赖。安装 Playwright 包不会自动下载浏览器，浏览器内核仅在执行网页自动验收时另行安装。

## 模型与数据配置

`.env.example` 可复制为 `.env`，支持：

```dotenv
LLM_API_KEY=填写自己的密钥
LLM_API_BASE=https://yxaihub.yunzhangfang.com/v1
LLM_MODEL=qwen3.8-max
LLM_ENABLE_THINKING=false
DB_PATH=data/runtime/app.db
```

进程环境变量优先于 `.env`。网页“设置”页也可填写、测试并保存本机 API 配置；读取时只返回密钥掩码。API Base 填兼容服务根地址，不附加 `/chat/completions`。接口需要兼容 Chat Completions、JSON 模式和流式响应；当前网关为 `https://yxaihub.yunzhangfang.com/v1`，真实验收模型为 `qwen3.8-max`。旧版 `DEEPSEEK_API_*` 变量仅作为迁移兼容，不再作为示例配置。

首次启动从 `assets/02_示例数据.xlsx` 导入两家企业、两名模拟用户、40 张发票、48 条流水，从业务规则文档导入规则。`assets/complex_cases/` 保留基准资料，`assets/extended_cases/` 另含银行 CSV、字段变体工资与代发回单、费用报销和字段约定文档，需在资料库按需上传，不会自动混入官方账套。系统新增 `inspect_document_schema` 字段契约工具：先展示字段类型、空值率、唯一性、示例和同义候选，再执行统一分析/核对；候选不唯一时要求明确，不静默猜金额口径。日常数据库保存在 `data/runtime/app.db`，后续启动不会覆盖已保存的内容。U001 可读写两家企业；U002 只读甲企业、无乙企业权限。身份切换用于比赛演示，尚未集成真实账号登录。

Qwen 网关支持 `LLM_ENABLE_THINKING=false`，当前用它减少隐藏推理等待；删除此项可使用供应商默认模式，设为 `true` 可启用。该选项只对名称以 `qwen` 开头的模型发送，其他兼容服务不携带该参数。网页保存配置会保留这类本地选项及旧配置注释。

`.env` 和 `data/runtime/` 均被 Git 与提交打包排除。需要独立复核账套时用 `DB_PATH` 指向新文件；备份请先停止服务，再复制整个 `data/runtime/`。测试脚本使用临时数据库。

## 评审演示路径

1. 选择 U001、甲企业、2026 年 9 月，询问“哪笔银行支出最大”，应定位 **T008 / 2680.50 元**，并查看来源与执行轨迹。
2. 询问“检查本期全部发票用途，保留待办，优先处理 F009”，查看规则版本、缺口清单和任务进度。
3. 补充用途并要求更正，先检查预览；确认前台账不变，确认后回读实际值，再重复确认验证幂等。
4. 在确认保存前新建对话，点击“继续任务”，验证预览恢复后再确认保存；到“记忆与上下文”更正一条长期偏好。
5. 在“Agent 与能力”创建 Skill/Agent，在“资料库”上传 Excel、CSV、Word 或 PDF；先执行字段契约检查，再按部门、状态、期间分析和跨文件核对。
6. 展开“执行轨迹”查看阶段、工具参数、完整结果、规则/记忆依据及逐次模型输入；断线后使用“恢复回复”。

更完整的现场脚本见 [`作品使用说明.md`](作品使用说明.md)，复赛要求逐项对照见 [`docs/SEMIFINAL_AUDIT.md`](docs/SEMIFINAL_AUDIT.md)。

扩展资料按 [`数据契约`](docs/DATA_CONTRACT.md) 接入：资料库提供“字段与质量”检查；不同表头可显式映射，左右表分别筛选期间与状态；通用逐行加减工具验证工资扣款等勾稽关系。多个金额/日期候选先明确选择，文件汇总回复还会核对金额依据，校正原因保留在执行记录中。银行、薪酬和费用均使用同一任务流程。

## 验收与打包

```powershell
# 本地回归（统一依赖已包含 pytest 与 playwright）
.venv\Scripts\python.exe -m pytest -q

# 使用本机 .env 的真实模型验收，使用临时数据库
.venv\Scripts\python.exe tests\semifinal_live_acceptance.py

# 合成复杂文档端到端验收（真实模型、HTTP 上传、SSE、工具证据）
.venv\Scripts\python.exe tests\complex_document_acceptance.py

# 换字段银行/薪酬/费用资料验收（真实模型、字段契约、同义键核对）
.venv\Scripts\python.exe tests\extended_live_acceptance.py

# 同模型对照实验（已有结果随项目提供；重新运行会调用真实 API）
.venv\Scripts\python.exe scripts\benchmark_semifinal.py --project . --report tests\artifacts\semifinal-comparison-after.json

# 浏览器验收（首次安装浏览器内核）
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe tests\semifinal_browser_smoke.py

# 生成项目上级“提交材料”中的 ZIP 与校验清单（需已有演示视频）
.venv\Scripts\python.exe scripts\package_submission.py
.venv\Scripts\python.exe scripts\verify_submission.py
.venv\Scripts\python.exe scripts\package_submission.py
.venv\Scripts\python.exe scripts\verify_submission.py --integrity-only
```

回归也可使用 `tools/run.bat`（Windows）或 `bash tools/run.sh`（Linux/macOS）。这两个脚本负责安装依赖并测试，网页由 `server.py` 或 `tools/start_web.bat` 启动。

| 检查范围 | 入口 | 证据位置 |
| --- | --- | --- |
| 业务回归、权限、规则和事务 | `python -m pytest -q` | `tests/artifacts/regression-final.txt` |
| 文件分析、批量办理、协作与长上下文 | `tests/semifinal_live_acceptance.py` | `tests/artifacts/semifinal-live.json` |
| 多表工资、PDF 对账、复合键、Word 版本和不可信引用 | `tests/complex_document_acceptance.py` | `tests/artifacts/complex-live.json` |
| 换字段银行 CSV、薪酬代发、逐行勾稽、口径追问与异常阻断 | `tests/extended_live_acceptance.py` | `tests/artifacts/extended-live.json` |
| 网关模型列表、对话、JSON 与流式协议 | 真实 HTTP 验证 | `tests/artifacts/gateway-qwen-verification.json` |
| 页面配置、文件版本、会话与移动端 | `tests/semifinal_browser_smoke.py` | `tests/artifacts/semifinal-browser.json` |
| 全新安装、HTTP 启动、回归与真实 API | `scripts/verify_submission.py` | `tests/artifacts/submission-clean-verification.json` |

验收报告是特定数据和模型下的复核记录，测试范围及对照实验限制见 [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md)。真实 API 验收会产生模型调用费用，读取本机配置且不输出密钥。

## 提交材料

最终上传项目上级 `提交材料/赛题二ai冲冲冲.mp4` 与 `提交材料/赛题二ai冲冲冲.zip`，均低于 500MB。视频为 1920×1080 MP4，约 3 分 21 秒，是真实浏览器操作录屏，含中文解说和烧录字幕；视频说明与字幕位于 `提交材料/辅助材料/`。

ZIP 中的 `LedgerFlow/` 是可运行源码，`提交材料/` 是视频与辅助说明；顶层 `MANIFEST.json` 记录大小与 SHA-256。打包使用文件白名单，排除密钥、虚拟环境、日常数据库和缓存。完整验收后再次打包，将新报告写入 ZIP，最后执行 `--integrity-only` 确认最终包的运行文件与实测版本一致。

仅从 Git 克隆的源码不含视频；若要重新打包参赛材料，需将既有 MP4 和辅助文件放回项目上级 `提交材料/`，布局见 [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)。直接运行网页不依赖视频。

## 设计边界

模型只能选择受约束的语义字段和操作，不能提交 SQL/Python。金额使用 Decimal 计算，查询无数据、权限不足、日期非法或 API 失败均会明确反馈。当前账套只允许修改发票用途和备注，银行流水只读；系统不执行付款、申报、记账或自动推断发票与流水的付款关系。

项目是本地单进程工作台，SQLite 使用 WAL。多实例部署还需外部锁、账号认证和集中任务队列。扫描 PDF 需先 OCR；复杂法律条款需补充经过审核的规则策略。完整支持业务、格式、字段含义和评审数据契约见 [`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md)。

## 项目结构

完整目录树和每类文件的职责见 [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)。核心布局如下：

```text
winning-project/
├─ assets/       # 主办方原始资料、complex_cases/ 与 extended_cases/ 合成案例
├─ docs/         # 启动、设计、复赛要求和验收说明
├─ scripts/      # 打包、完整性校验、对照实验
├─ src/          # 配置、Agent、记忆、规则、数据、平台与财务工具
├─ static/       # 前端 JavaScript/CSS/SSE 与本地第三方库
├─ templates/    # Flask 页面模板
├─ tests/        # 回归、真实 API 和浏览器验收
├─ tools/        # Windows/Linux 启动与回归脚本
├─ server.py     # Flask 应用入口
├─ .env.example  # 配置模板
├─ requirements.txt       # 统一依赖入口
├─ requirements-lock.txt  # 锁定验收版本
└─ README.md     # 项目主文档
```

`src/` 含平台与业务 Python 模块；`tests/` 含回归、字段契约和真实验收脚本；`docs/` 含启动、架构、审计和数据契约文档；`assets/` 含主办方原始资料、`complex_cases/` 基准案例和 `extended_cases/` 换字段案例。数量不含缓存和本地运行产物。

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 页面打不开 | 保持服务终端运行，确认访问 `127.0.0.1:5002`；关闭占用该端口的旧服务后重启。 |
| API 401/403、超时或限流 | 在设置页检查密钥、接口根地址、模型及服务权限；查看本次执行记录中的错误。 |
| Playwright 找不到浏览器 | 执行 `.venv\Scripts\python.exe -m playwright install chromium`；普通网页使用无需该步骤。 |
| 预览确认失效 | 原记录、规则或能力版本已变化；重新生成预览并核对后确认。 |
| 演示值与文档不同 | 示例期望值基于全新账套；已补录的日常账套请用独立 `DB_PATH` 复核。 |

更多故障排查和部署边界见 [`docs/STARTUP.md`](docs/STARTUP.md)。

## 文档导航

- [`作品使用说明.md`](作品使用说明.md)：按页面说明完整演示流程。
- [`自主创新说明.md`](自主创新说明.md)：初赛基线、复赛改进和对照证据。
- [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)：目录树与文件职责。
- [`docs/STARTUP.md`](docs/STARTUP.md)：安装、配置、验收和故障排查。
- [`docs/SEMIFINAL_ARCHITECTURE.md`](docs/SEMIFINAL_ARCHITECTURE.md)：复赛架构设计。
- [`docs/SEMIFINAL_AUDIT.md`](docs/SEMIFINAL_AUDIT.md)：官方要求与加分项映射。
- [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md)：赛题要求对照。
- [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md)：实验方法、结果与限制。
- [`docs/DESIGN.md`](docs/DESIGN.md)：工程方案和参考取舍。
- [`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md)：银行、薪酬、费用、发票和制度资料的字段契约与统一验收方式。

第三方前端库及许可证随 `static/vendor/` 提供，无 CDN 依赖，来源与许可说明见 [`static/vendor/README.md`](static/vendor/README.md)。Python 依赖遵循各包自带许可证；`assets/` 保留主办方原始资料。
