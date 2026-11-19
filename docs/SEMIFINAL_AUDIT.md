# 复赛要求与验收审计

本文按主办方复赛要求检查“可运行系统、设计说明、操作入口、真实保存 Demo”，并把官网关注的任务记忆、规则文档、上下文管理、工具执行、过程可检查和自然表达映射到可复核的代码与证据。

## 八项能力对照

| 复赛关注点 | 当前实现 | 复核入口 |
| --- | --- | --- |
| Agent 管理与能力复用 | Agent、Tool、Skill、知识都采用版本化注册表；启停、审计、乐观并发和当前指纹校验；同一执行器服务不同 Agent | `src/platform/registry.py`、`src/platform/api.py`、网页“Agent 与能力” |
| 复杂多轮任务 | 统一计划→校验→执行→预览/确认→事务→回读→回复；单项与批量任务可局部修订、取消、跨会话恢复 | `src/orchestration/conversation.py`、`src/platform/batches.py`、`作品使用说明.md` B |
| 长期记忆与任务记忆 | 任务检查点独立于偏好/企业上下文；主题覆盖、TTL、更正、删除、用户/企业隔离；删除后旧索引失效 | `src/memory/memory_manager.py`、`src/platform/context.py` |
| 规则与知识库 | 企业、账期、版本、生效日期和启停过滤；检索引用当前版本；规则/知识变化会令预览失效 | `src/knowledge/`、`src/platform/registry.py`、规则页 |
| 文件理解与工具执行 | Excel、CSV、Word、文字型 PDF 版本化解析；先用 `inspect_document_schema` 输出字段契约，再做 Decimal 计算、合计行防重、行/页/段落定位；跨文件支持同义键映射、唯一键与差额检查 | `src/platform/documents.py`、`src/platform/tool_definitions.py`、`src/tools/analytics.py` |
| 上下文管理 | 预算、可回溯语义摘要、事实/约束/待确认项、原文回溯、工具结果裁剪标识；企业、账期、任务约束和当前消息固定保留 | `src/core/context.py`、`src/platform/context.py`、`src/core/agent_loop.py` |
| 过程可检查与恢复 | durable run、SSE outbox、事件序号、断线回放、请求幂等；模型输入、参数、规则、记忆、来源、回读证据、阶段耗时、工具耗时、provider usage 与重试均可展开 | `src/platform/runs.py`、`src/platform/schema.py`、执行轨迹页 |
| 自然表达 | 模型按实际工具结果组织回复；等待补充、等待确认、失败、已保存状态分开；SSE 增量输出，前端净化渲染 Markdown | `src/core/agent_loop.py`、`static/app.js`、`static/platform.js` |

## 加分方向与证据

| 加分方向 | 已完成内容 | 证据与边界 |
| --- | --- | --- |
| 长对话摘要 | 结构化保留事实、账期/票号/金额线索、约束、待确认问题与主题，并带版本、消息范围和回溯入口；任务检查点仍独立保存 | `src/platform/context.py`、`GET /api/chat/<sid>/summary`；原始消息始终可回溯 |
| 更正记忆、更新规则、切换企业、修改后正确处理 | 记忆 CRUD 和范围隔离；规则新版本按生效日期选择；确认重新检查记录/规则/Agent 指纹；切换企业不能越权 | `tests/test_management_api.py`、`tests/test_task_service.py`、真实验收 |
| 超时/重启恢复、避免重复执行 | 请求指纹、业务凭据、事务回读、SSE 事件 outbox；重启将运行标记中断，恢复只展示待确认预览 | `src/platform/runs.py`、`src/platform/batches.py`；单进程 SQLite 边界写明 |
| 对比记忆/检索/输入策略 | 同模型、同初始数据的初赛基线与复赛对照；记录通过条件、耗时和 token；复赛 12/12 条件通过 | `自主创新说明.md`、`tests/artifacts/semifinal-comparison-before.json`、`...after.json`；小样本，不虚构人民币成本 |
| 多文件与复杂业务 | 工资表分组、跨文件核对、Word 来源、银行 CSV、费用状态、换表头同义键、批量变更、只读协作和权限交集 | `tests/artifacts/semifinal-live.json`、`tests/artifacts/extended-live.json`；真实 API 使用临时账套 |
| 人工复核与冲突闭环 | 统一复核队列支持待确认、处理中、已解决、已驳回；OCR低置信度、金额冲突、模型/业务异常都保存来源、原因和建议动作 | `src/platform/reviews.py`、网页“复核与更正”、`/api/reviews` |
| 票据更正生命周期 | 原单、退回、重新打开、新建更正单、原单关联、更正批准/驳回和事件历史均有状态与审计 | `src/platform/corrections.py`、`/api/corrections` |
| 扫描 PDF | 上传时识别扫描件并保留原始版本；可插拔 OCR（手工/本地 Tesseract/云适配器）记录页数、置信度和金额冲突，低置信度进入复核 | `src/platform/documents.py`、`POST /api/documents/<id>/ocr` |
| 运行质量指标 | 保存总耗时、plan/execute/verify 阶段耗时、请求次数、重试次数、prompt/completion/total tokens、工具耗时 | `RunRecord.metrics`、`run_metrics`、执行轨迹 API |
| 多模型冲突验证 | 只读 Agent 结论可通过交叉验证接口比较；一致才通过，不一致自动进入 `model_conflict` 复核，不得直接保存 | `POST /api/reviews/cross-validate` |

## 统一验收

本地回归包含平台注册、Agent/Skill/知识版本、文件解析、字段契约和同义映射、批量事务、记忆隔离、上下文预算、SSE 断线和前端接口。真实模型验收另外验证：工资表按部门汇总、跨文件差额、Word 来源定位、银行 CSV、费用状态、字段发现、批量预览/局部修订/确认/重复确认、只读协作、长上下文约束保留以及只读 Agent 越权拒绝。

2026-11-17 补充 `qwen3.8-max` 网关验收与 8 份合成业务资料。新增真实场景覆盖多表分组、PDF 网格/页码、分分钱差与容差、复合键、Word 新版本和外部引用指令隔离；确定性回归增至 97 项。资料与期望值见 `assets/complex_cases/README.md`，真实工具与模型输入证据见 `tests/artifacts/complex-live.json`。

2026-11-17 追加 `assets/extended_cases/` 的 7 份换字段资料：11 个真实场景覆盖字段发现、薪酬异构表头核对、银行 CSV、费用状态、双侧期间筛选、逐行勾稽、PDF 口径、歧义追问与继续、异常键阻断；确定性回归增至 109 项，包含另行生成的 73 条自定义字段记录。新增字段选择校验与汇总回答金额核验，避免模型在明确前擅自选列或组织回复时改变金额。字段格式和评审准备方式见 `docs/DATA_CONTRACT.md`，完整工具与模型证据见 `tests/artifacts/extended-live.json`。金额核验只检查汇总值和金额依据，不宣称验证全部自然语言事实。

2026-11-19 完成最高优先级控制面补强：运行记录持久化总耗时、计划/执行/核验阶段耗时、请求/重试次数、Token 用量和工具耗时；模型冲突、业务异常和扫描 PDF 低置信度统一进入人工复核状态机；已交付票据支持退回、重新打开、新建更正单、关联、批准/驳回和事件审计；扫描 PDF 保留原件并提供可插拔 OCR；长对话语义摘要保存事实、约束、待确认项和消息范围，原始消息仍可回溯。新增确定性回归现为 113 项，新增证据见 `tests/test_high_priority_harness.py`。演示视频末段以真实浏览器操作展示上述能力，视频校验记录在项目上级 `提交材料/辅助材料/video-verification.json`。

```powershell
.venv\Scripts\python.exe -m pytest -q
node --check static/app.js
node --check static/platform.js
.venv\Scripts\python.exe tests/semifinal_browser_smoke.py
.venv\Scripts\python.exe tests/semifinal_live_acceptance.py
```

最后一次真实验收和浏览器验收报告必须显示 `passed: true`。报告中只保留模型名、输入和业务结果，不包含 `.env` 密钥；失败的中间报告不作为提交证据。新增能力可用确定性 API 验收：创建复核任务并完成状态流转，创建更正任务并执行原单→更正单关联，上传扫描 PDF 后调用 OCR 接口检查置信度和复核任务，长对话摘要接口返回版本化事实与约束。

## 提交材料完整性

- 可运行源码：`server.py`、`src/`、`static/`、`templates/`、`assets/`。
- 环境与启动：`requirements.txt`、`requirements-lock.txt`、`.env.example`、`作品使用说明.md`、`docs/STARTUP.md`。
- 设计与创新：`自主创新说明.md`、`docs/SEMIFINAL_ARCHITECTURE.md`、本文。
- 入口与记录：网页 `http://127.0.0.1:5002/`、任务/规则/记忆/资料/轨迹页面及 API。
- Demo：项目上级 `提交材料/赛题二ai冲冲冲.mp4`；字幕和视频校验文件在 `提交材料/辅助材料/`。ZIP 解压后保持相同的媒体路径，与 `LedgerFlow/` 源码分开。

`scripts/package_submission.py` 只收集白名单文件，并在压缩包中写入 `MANIFEST.json`。`scripts/verify_submission.py --integrity-only` 检查路径穿越、数据库/密钥泄漏、SHA-256、官方原始资料字节、视频校验和 500MB 限制。
