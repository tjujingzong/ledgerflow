# 账脉 LedgerFlow 启动与复核指南

个人参赛 · ai冲冲冲 · 赛题二：财税 Agent Harness 系统设计与实现

本包包含可运行源码、原始赛题材料、复赛设计说明和验收记录。评审建议先读根目录 `作品使用说明.md` 与 `自主创新说明.md`，再按下列步骤启动。

## 1 环境与安装

要求 Python 3.10+，可连接模型 API。最终验收环境为 Windows、Python 3.13.5。前端为本地 HTML/CSS/JavaScript，无 Node 构建和 CDN 依赖。SQLite 随 Python 提供，不需另装数据库。普通运行不需 FFmpeg 或自动化测试浏览器。

在解压后的 `LedgerFlow` 目录打开 PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

`requirements.txt` 是统一安装入口，已合并应用、回归和浏览器验收的 Python 依赖，无需另装开发/UI 依赖文件。若要精确复现最终 Windows / Python 3.13.5 环境，将安装文件替换为 `requirements-lock.txt`。两者均不自动下载浏览器内核，普通体验无需下载。首次安装需访问 PyPI；包内不附虚拟环境。不要覆盖已经配置好的 `.env`。

macOS/Linux 对应命令：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
# 编辑 .env 后启动
.venv/bin/python server.py
```

Linux/macOS 为兼容运行方式，本次全新解压安装实测在 Windows 完成。

## 2 配置自己的模型

编辑 `.env`，填写提供 OpenAI Chat Completions 兼容接口的服务信息：

```dotenv
LLM_API_KEY="填写自己的密钥"
LLM_API_BASE="https://yxaihub.yunzhangfang.com/v1"
LLM_MODEL="qwen3.8-max"
LLM_ENABLE_THINKING=false
# 旧版 DEEPSEEK_API_* 变量仅作为迁移兼容，不再作为示例配置。
```

API Base 填根地址，不要加 `/chat/completions`。模型需要支持 JSON 模式和流式回答；当前网关与 `qwen3.8-max` 已通过真实接口验收。

也可先启动，在页面「设置」填写 API 地址、模型和密钥并测试连接；可选择保存到本机 `.env`。环境变量优先于 `.env`，设置修改立即用于当前进程。提交包只含模板，不含参赛者真实密钥。模型调用产生的费用由使用的 API 账号承担。

## 3 启动

```powershell
.venv\Scripts\python.exe server.py
```

浏览器访问 `http://127.0.0.1:5002/`。准备好虚拟环境后可双击 `tools/start_web.bat`。`tools/run.bat` 是安装统一依赖和运行回归的检查脚本；Linux/macOS 对应 `bash tools/run.sh`。网页使用 `server.py` 启动。

默认选择 U001、甲企业 C001、2026 年 9 月。U001 可读写两家企业；U002 只读甲企业、无乙企业权限。身份是赛题模拟身份，未提供生产账号认证。

首次启动从 `assets/02_示例数据.xlsx` 初始化数据库，从业务规则文档导入知识。当前数据在 `data/runtime/app.db`，重启不会覆盖保存值。退出服务按 Ctrl+C。备份前停止服务，复制整个 `data/runtime/`，不要仅复制仍在写入的主 DB 文件。

## 4 按三场景复核

下列期望值适用于全新账套。日常账套如果已修改，以当前数据库为准。

1. 资料查询：输入「请查询本期发票价税合计、银行收入和支出」。甲企业 2026 年 9 月分别为 **9622.06、13000.50、7180.74 元**。再问「哪笔银行支出最大」，应定位 **T008、2680.50 元**。银行收入与支出分别统计，不与发票相加。
2. 多轮检查：输入「检查本期发票用途，保留所有待办，优先处理 F009」。应按 R002 2.0 列出 **F002、F003、F004、F006、F009**。再说「先给这张补用途」，应只追问缺少的用途内容，不猜用途、不写库。
3. 补充保存：输入「用途填写：车间生产设备维修」，再说「更正为：九月车间生产设备维修配件」。检查最新预览；此时台账仍为空。
4. 新建对话，说「继续上次任务，先展示预览」。应恢复 F009 最新内容，仍未保存。点击「确认保存」或明确回复「确认保存刚才的 F009 用途预览」。打开台账核对实际用途，剩余用途待办应为 **4 项**。
5. 再确认同一项，检查执行记录，应复用已完成结果，没有第二次修改。停止服务并重启，再查台账，保存值仍存在。

## 5 管理与边界检查

- 记忆：明确说「长期记住，查询结果先给金额，再列编号」。新建对话询问偏好；到记忆页更正、删除，再查询应使用最新状态。切换用户、企业检查隔离。
- 规则：规则页可导入、查看、编辑和启停。甲企业九月使用 R002 2.0，停用的 1.0 不能替代；乙企业使用 R003 1.0、1000 元含等于边界。建议在独立验收账套试改规则。
- 预览冲突：生成预览后另行修改该记录或有效规则，再确认旧预览应失败，需重新预览确认。
- 权限：切换 U002 修改甲企业用途，应拒绝。不能写银行记录、金额、日期、销售方等字段。
- 空数据：查询 2026 年 7 月应说明无记录、合计为 0.00；非法日期、无权限、API 失败不能解释为零。
- 检查过程：执行轨迹展开阶段、工具参数与原始结果、所用规则/记忆和逐次模型输入。API 密钥不进入输入快照；展示的是业务执行依据，不是模型隐藏思考。
- SSE：提交后立即显示阶段状态，回答按服务返回的增量显示；Markdown 代码、表格和列表经过净化后渲染。

## 6 自动验收与真实 API

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pytest -q
# 复赛真实模型验收：文件分析、跨文件核对、批次预览/修订/确认、协作、长上下文与越权拒绝
.venv\Scripts\python.exe tests/semifinal_live_acceptance.py
# 初赛同模型同任务对照与复赛结果证据（已随包提供）
.venv\Scripts\python.exe scripts/benchmark_semifinal.py --project . --report tests/artifacts/semifinal-comparison-after.json
# 从提交ZIP解压、新建环境、装依赖、回归、启动、真实模型验收
# 在项目上级“提交材料”中已生成 ZIP 后使用默认路径
.venv\Scripts\python.exe scripts/verify_submission.py
```

若在下载包解压后的目录复核，最后一条需加 `--archive "下载的赛题二ai冲冲冲.zip的完整路径"`；也可先运行 `scripts/package_submission.py` 在项目上级 `提交材料/` 重建包，再使用默认路径。普通评审体验只需启动网页，无需重新执行整套验收。

真实 API 验收读取本机配置，使用临时数据库，不修改默认账套。对比实验用两组固定批量任务衡量预览完整性、局部修订、事务保存及重复确认，不能把其结果当作业务总体正确率；费用以 API 返回的 token 用量表示，实际金额取决于供应商价格。故障与幂等保障另由回归测试验证。

浏览器验收命令见 README；最终视频位于项目上级的 `提交材料/赛题二ai冲冲冲.mp4`，字幕、解说稿和校验文件在 `提交材料/辅助材料/`。ZIP 解压后也保持源码与媒体分开，不需重新录制。视频使用独立临时数据库中的真实浏览器操作，展示查询、资料检查、口径澄清、质量边界和批次确认。

## 7 常见问题

- Python 未找到：安装 Python 3.10+ 并加入 PATH，重开终端；不必激活 venv，直接使用上述完整路径。
- 页面打不开：保持服务终端运行，确认地址和 5002 端口；若已开旧实例，先结束对应服务，再启动本包。
- API 401/403：检查 Key、API Base 和服务权限；429/超时则稍后重试。不要重复点击保存，先看台账和操作凭据。
- 无模型配置：台账与管理入口可用，自然语言任务需有效 API；系统不会以预设回答伪造真实调用。
- 想重置：先备份，再给新进程指定独立路径，例如 `$env:DB_PATH="$PWD/data/runtime/review.db"` 后启动。不要删除已有日常数据。
- 远程部署：当前为本地单进程比赛工作台，多实例、生产认证与公网部署需另外实施。

## 8 包内导航

| 文件 | 用途 |
| --- | --- |
| `作品使用说明.md` | 阅读顺序、验收入口、参赛信息 |
| `自主创新说明.md` | 初赛基线、复赛改进与可复核证据 |
| `docs/SEMIFINAL_ARCHITECTURE.md` | 复赛架构、流程与工程取舍 |
| `docs/SEMIFINAL_AUDIT.md` | 复赛要求与高优先级能力逐项证据 |

## 高优先级能力快速验收

在网页“复核与更正”可以查看人工复核队列和票据更正生命周期。API 入口如下（所有请求仍需带当前用户和企业上下文）：

- `GET/POST /api/reviews`，`POST /api/reviews/<case_id>/<start|resolve|reject|reopen>`：复核状态机。
- `GET/POST /api/corrections`，`POST /api/corrections/<case_id>/<return|reopen|create_correction|approve|reject>`：原单与更正单关联。
- `POST /api/documents/<document_id>/ocr`：提交 OCR 文本、`confidence`、`pages` 和 `amounts`；低置信度/冲突会自动生成复核任务。
- `GET /api/chat/<session_id>/summary`：读取版本化长对话语义摘要；金额、规则和保存授权仍由当轮工具重新确认。
- `GET /api/runs/<run_id>`：`run.metrics` 展示阶段耗时、token usage、重试和工具耗时。
- `POST /api/reviews/cross-validate`：提交两个至四个独立只读结论；不一致时自动建立 `model_conflict` 复核任务。
| `docs/SEMIFINAL_AUDIT.md` | 官方要求、加分方向与验收逐项对照 |
| `docs/STARTUP.md` | 本启动、验收和故障说明 |
| `docs/PROJECT_STRUCTURE.md` | 目录树、文件数量、模块职责和交付边界 |
| `docs/DATA_CONTRACT.md` | 支持业务、文件格式、字段含义、显式映射和评审新数据准备 |
| `docs/REQUIREMENTS.md` | 官网基础要求与加分项对照 |
| `docs/EXPERIMENTS.md` | 测试范围、真实API对比与限制 |
| `docs/DESIGN.md` | 更详细的工程设计与参考 |
| `assets/` | 官方三份原始文件字节未修改；complex_cases/ 与 extended_cases/ 分别保存合成基准和换字段资料 |
| `tests/artifacts/` | 最终关键记录和验收报告 |
| `../提交材料/` | 最终 ZIP、MP4、字幕、校验清单和提交说明 |
| `MANIFEST.json` | ZIP 顶层的文件大小与 SHA256 清单；解压后位于 ZIP 根目录 |
