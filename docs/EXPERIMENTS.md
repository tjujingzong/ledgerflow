# 验证与模型输入对比

所有真实模型测试使用本机 API 配置和临时账套，不修改日常数据；报告不保存密钥。

## 当前复赛验收

| 验证层 | 范围 | 证据 |
| --- | --- | --- |
| 程序回归 | 82 项，含平台注册、文件版本、批次事务、权限、规则、任务恢复、故障回滚、重复防护、SSE、输入预算、模型可选空参数与文件查询证据 | `tests/artifacts/regression-final.txt` |
| 真实 API | 工资表分组、跨文件核对、Word 来源、批次预览/修订/确认、只读协作、长上下文和越权拒绝 | `tests/artifacts/semifinal-live.json` |
| 浏览器 | Agent/Skill 创建与版本历史、文件上传与来源、文件版本更新、会话切换和 390px 移动端布局 | `tests/artifacts/semifinal-browser.json` |
| 同模型对照 | 初赛 4/12 条件通过，复赛 12/12 条件通过；同模型、同初始账套、同批量任务 | `tests/artifacts/semifinal-comparison-before.json`、`semifinal-comparison-after.json` |
| 清洁安装 | 从提交 ZIP 解压、新建环境、固定依赖安装、回归、HTTP 启动和真实 API 验收 | `tests/artifacts/submission-clean-verification.json` |
| 视频 | 253.874 秒、1920×1080、H.264/AAC、完整解码和字幕校验 | 项目上级 `提交材料/辅助材料/video-verification.json` |

## 对照实验

`scripts/benchmark_semifinal.py` 使用同一个兼容模型、同一批初始账套和两类批量任务，对比初赛 Harness 与复赛 Harness 的预览完整性、确认前不写库、事务保存、取消项保持和重复确认回放，共 12 个条件。当前复赛报告为 12/12，通过条件和每轮实际响应都保存在 `tests/artifacts/semifinal-comparison-after.json`。

输入预算、任务检查点、规则版本、来源文件和实际执行结果都在执行记录中保留。费用只以模型返回的 token 用量为依据；未获得供应商计费价格，因此不虚构人民币成本或统计显著性。

## 复现与提交包

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe tests/semifinal_live_acceptance.py
.venv\Scripts\python.exe scripts/package_submission.py
.venv\Scripts\python.exe scripts/verify_submission.py
.venv\Scripts\python.exe scripts/package_submission.py
.venv\Scripts\python.exe scripts/verify_submission.py --integrity-only
```

`scripts/package_submission.py` 使用白名单，从源码、当前验收证据和项目上级 `提交材料/` 的演示素材生成 ZIP；`scripts/verify_submission.py` 检查 SHA-256、路径穿越、密钥/数据库泄漏、官方原始资产、视频和 500MB 限制。ZIP 解压后 `LedgerFlow/` 为源码、`提交材料/` 为视频及辅助材料；源码目录本身不保存媒体和中间录屏。全新安装报告生成后需再次打包，最终完整性检查会验证包内运行文件与已实测版本一致。

全新安装报告中的 `testedCandidateSha256` 对应实测候选 ZIP；加入新报告后，最终 ZIP 哈希会变化，以包外 `提交材料/辅助材料/submission-manifest.json` 为准。`testedRuntimeSha256` 绑定源码、依赖、启动/打包脚本和测试文件，最终完整性报告确认这些文件未在验收后改变。

`provider-failure-example.json` 是保留的真实 API 故障样本，不计入通过轮次；其用途是展示服务异常时的明确失败反馈。不把回归中的模型替身当作真实 API 验收，视频旁白也不替代业务执行记录。
