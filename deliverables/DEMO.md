# 演示说明

`LedgerFlow-demo.webm` 是浏览器实录，真实模型 API、独立临时账套，右下方/左下方步骤字幕用于说明当前验收点。录像时未修改日常演示数据库。

顺序：总览 → 最大开销 → 用途检查与优先级 → 缺失内容追问 → 补充与更正预览 → 明确长期偏好 → 新对话恢复 → 确认与数据库回读 → 台账保存值 → 记忆更正 → 按企业选规则 → 完整模型输入与执行证据。

复现：安装 `requirements-ui.txt` 和 Playwright Chromium，配置 `.env`，运行 `python tests/competition2_browser_demo.py`。脚本自动启动临时端口 5003 并在结束时关闭，不依赖日常端口 5002。

实际时长和每段起点见 `tests/artifacts/competition2-browser-final.json`。验收脚本对真实数据保存、任务恢复、移动端宽度和前端错误做断言，不以录屏或口头说明代替验证。
