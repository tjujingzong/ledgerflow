# 验证与模型输入对比

所有真实模型测试使用本机 API 配置和临时账套，不修改日常数据；报告不保存密钥。

## 当前复赛验收

| 验证层 | 范围 | 证据 |
| --- | --- | --- |
| 程序回归 | 113 项，含平台注册、文件版本、批次事务、权限、规则、任务恢复、故障回滚、重复防护、SSE、输入预算、复杂文档，以及人工复核/票据更正/OCR/长对话摘要 | `tests/artifacts/regression-final.txt`、`tests/test_high_priority_harness.py` |
| 真实 API | 工资表分组、跨文件核对、Word 来源、批次预览/修订/确认、只读协作、长上下文和越权拒绝 | `tests/artifacts/semifinal-live.json` |
| 复杂文档真实 API | 8 场景：多表工资、已审批正负金额、PDF 网格汇总、容差对账、复合关联键、合同页码、Word 新版本、外部引用指令隔离 | `tests/artifacts/complex-live.json` |
| 新网关协议 | `qwen3.8-max` 模型列表、对话、JSON 模式及 SSE 增量 | `tests/artifacts/gateway-qwen-verification.json` |
| 浏览器 | Agent/Skill 创建与版本历史、文件上传与来源、文件版本更新、会话切换和 390px 移动端布局 | `tests/artifacts/semifinal-browser.json` |
| 同模型对照 | 初赛 4/12 条件通过，复赛 12/12 条件通过；同模型、同初始账套、同批量任务 | `tests/artifacts/semifinal-comparison-before.json`、`semifinal-comparison-after.json` |
| 清洁安装 | 从提交 ZIP 解压、新建环境、固定依赖安装、回归、HTTP 启动和真实 API 验收 | `tests/artifacts/submission-clean-verification.json` |
| 视频 | 约287.6秒（低于5分钟）、1920×1080、H.264/AAC、真实浏览器操作录屏，完整解码和字幕校验；末段补充最高优先级能力 | 项目上级 `提交材料/辅助材料/video-verification.json` |

## 对照实验

`scripts/benchmark_semifinal.py` 使用同一个兼容模型、同一批初始账套和两类批量任务，对比初赛 Harness 与复赛 Harness 的预览完整性、确认前不写库、事务保存、取消项保持和重复确认回放，共 12 个条件。当前复赛报告为 12/12，通过条件和每轮实际响应都保存在 `tests/artifacts/semifinal-comparison-after.json`。

输入预算、任务检查点、规则版本、来源文件和实际执行结果都在执行记录中保留。费用只以模型返回的 token 用量为依据；未获得供应商计费价格，因此不虚构人民币成本或统计显著性。

## 复现与提交包

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe tests/semifinal_live_acceptance.py
.venv\Scripts\python.exe tests/complex_document_acceptance.py
.venv\Scripts\python.exe scripts/package_submission.py
.venv\Scripts\python.exe scripts/verify_submission.py
.venv\Scripts\python.exe scripts/package_submission.py
.venv\Scripts\python.exe scripts/verify_submission.py --integrity-only
```

`scripts/package_submission.py` 使用白名单，从源码、当前验收证据和项目上级 `提交材料/` 的演示素材生成 ZIP；`scripts/verify_submission.py` 检查 SHA-256、路径穿越、密钥/数据库泄漏、官方原始资产、视频和 500MB 限制。ZIP 解压后 `LedgerFlow/` 为源码、`提交材料/` 为视频及辅助材料；源码目录本身不保存媒体和中间录屏。全新安装报告生成后需再次打包，最终完整性检查会验证包内运行文件与已实测版本一致。

全新安装报告中的 `testedCandidateSha256` 对应实测候选 ZIP；加入新报告后，最终 ZIP 哈希会变化，以包外 `提交材料/辅助材料/submission-manifest.json` 为准。`testedRuntimeSha256` 绑定源码、依赖、启动/打包脚本和测试文件，最终完整性报告确认这些文件未在验收后改变。

`provider-failure-example.json` 是保留的真实 API 故障样本，不计入通过轮次；其用途是展示服务异常时的明确失败反馈。不把回归中的模型替身当作真实 API 验收，视频旁白也不替代业务执行记录。

## 2026 年 11 月 17 日网关迁移与复杂资料

当前默认网关为 `https://yxaihub.yunzhangfang.com/v1`、模型为 `qwen3.8-max`。本轮原有 11 个业务轮次及新增 8 个复杂资料场景均使用这一真实网关；历史初赛/复赛同模型对照仍是原报告注明的 DeepSeek 模型，不与本轮混为同一次实验。

合成资料位于 `assets/complex_cases/`：3 份 XLSX、3 份 DOCX、2 份文字型 PDF。工资总额为 50501.10 元，已审批费用为 6900.60 元，PDF 回单合计为 44090.71 元。精确对账为一致 3、差额 2、仅左 1、仅右 1；0.01 元容差时为一致 4、差额 1、仅左 1、仅右 1。确定性测试另覆盖并列最大值、空关联键、缺失公式缓存、文档停用、版本更新和私有权限。

测试发现并修复：合法 XLSX 未提供尺寸元数据时的解析异常；对账将合计行误当明细；分组分页缺少整体总额；来源页码/行号丢失；模型重复传回同一预览槽位原值时被误拒；回答阶段沿用历史工具调用。金额与来源使用程序结果，答案阶段显式禁止新工具调用。

Qwen 网关已验证支持 `LLM_ENABLE_THINKING=false`。同一条规划输入的一组单次观测为默认模式约 35.6 秒、关闭隐藏推理约 5.5 秒；这只是延迟诊断，不构成稳定性能或质量对照结论。完整验收仍检查实际结果、来源与数据库，而不是只看自然语言回答。超时、参数失败和权限拒绝分别保存，传输失败不能被计作越权拦截成功。

所有 Word 样本均以本机 WPS 只读导出 PDF 后逐页检查，PDF 四页与 Excel 工作表预览也完成目视核验。缺失缓存的公式样本刻意保留原始缺陷，上传解析不会替它重新计算。截图、渲染 PDF 和生成辅助代码保存在项目外的本机归档，不进入源码。
