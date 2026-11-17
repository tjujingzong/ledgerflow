# 测试产物目录

此目录只保留当前验收证据：回归结果、复赛真实 API 与浏览器报告、初赛/复赛对照、供应商故障样本及提交包全新安装报告。

`gateway-qwen-verification.json` 记录新网关协议验证；`complex-live.json` 记录 `assets/complex_cases/` 的 8 个真实业务场景，含 SSE、来源、工具输出和模型输入。仅 `assertionsPassed: true` 的场景计入通过；正式包从空白临时账套完整执行，不使用 `--resume` 跳过。

浏览器截图、临时账套和其他调试文件由测试按需生成并由 `.gitignore` 排除，不随源代码或提交包分发。最终视频、字幕和文件校验清单位于项目上级 `提交材料/`。
