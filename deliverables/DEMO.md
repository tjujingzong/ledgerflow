# 账脉 LedgerFlow 演示视频

主视频为 `LedgerFlow-demo.mp4`：1920 × 1080、25 fps、H.264 / AAC、约 4 分 14 秒，适合浏览器及常见播放器。中文旁白使用合成男声；画面下方烧录同步字幕，另含可切换的中文字幕轨、独立 `LedgerFlow-demo.srt` 与播放器章节。

## 演示内容

企业与账期 → 最大银行支出与原始流水 → 用途核验、完整待办和优先级 → 缺失信息追问 → 补充、更正和变更预览 → 长期偏好、跨对话恢复 → 用户确认、事务保存与台账回读 → 规则更新、启停和企业切换 → 记忆更正 → 阶段、工具参数、结果和逐次模型输入。

新版重新运行真实模型 API，使用独立临时数据库及端口 5004。录制脚本直接核对最大支出、待办数量、确认前未写入、恢复后仍待确认、保存后台账值，以及规则和记忆更新；没有修改日常演示账套。剪辑去掉模型等待，并保留操作片段、延长关键结果的阅读时间。解说是对可检查操作与结果的说明。

旁白正文与分镜在 `narration.json`；制作过程、原始录屏、语音分句和操作断言位于被 Git 忽略的 `tests/artifacts/video-production/`。最终验证结果见 `video-verification.json`。原版 `LedgerFlow-demo.webm` 保留作为历史无旁白录屏；提交压缩包使用新版 MP4。

## 复现

先配置本机 `.env`，安装 FFmpeg / FFprobe 并加入 PATH，然后执行：

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-video.txt
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe scripts/produce_demo.py all
```

也可依次运行 `voice`、`record`、`render`、`verify`。`voice` 通过 Edge TTS 生成旁白，需联网；`record` 调用真实 LLM API；`render` 和 `verify` 使用本机 FFmpeg，分别负责剪辑、字幕、音量统一，以及完整解码、音轨、格式和浏览器播放检查。剪辑阶段无需再次调用模型。

本版额外使用 `evidence` 阶段补录了一轮真实查询的工具参数、模型输入和返回记录特写。需要补录时可在 `record` 后运行此阶段，再执行 `render`、`verify`；它不会替换主流程的业务验证。

视频验证通过后运行 `python scripts/package_submission.py`，同步更新比赛提交压缩包。普通运行和核心业务测试不依赖语音服务或视频制作工具。
