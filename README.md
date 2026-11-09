# 账脉 LedgerFlow

财税 Agent Harness 工作台。围绕一个真实任务完成查询、追问、补充、更正、预览、确认保存和回读核验，任务跨对话和服务重启保留。

参赛信息：个人参赛，队伍 **ai冲冲冲**，赛题二。评审请从 `00_评审入口.md` 开始；三页作品说明见 `docs/作品说明与设计说明.pdf`，完整启动验收见 `docs/STARTUP.md`，官网基础要求及加分项对照见 `docs/REQUIREMENTS.md`。最终上传文件由打包脚本生成于 `deliverables/final/`，分别为 `赛题二ai冲冲冲.mp4` 和 `赛题二ai冲冲冲.zip`。

## 启动

Python 3.10+，Windows PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# 编辑 .env，填写 API Key、兼容接口地址与模型名称
.venv\Scripts\python.exe server.py
```

最终验证版本另固定于 `requirements-lock.txt`，可替代上述 `requirements.txt` 使用；包含依赖的传递版本，全新解压安装验证以该文件为准。

打开 http://127.0.0.1:5002/ 。已有虚拟环境可直接运行 `start_web.bat`。Linux/macOS 使用 `.venv/bin/python`。`main.py`、`app.py`、`demo_agent.py` 是同一主应用的兼容启动入口。

`.env` 支持 `DEEPSEEK_API_KEY`、`DEEPSEEK_API_BASE`、`DEEPSEEK_MODEL`、`DB_PATH`。进程环境变量优先于文件；设置面板可以测试连接、修改当前进程配置，并选择保存到本机 `.env`。密钥字段留空保留已有值，读取设置只返回掩码。需要兼容 Chat Completions、JSON 模式及流式响应的模型服务。

首次启动从 `assets/02_示例数据.xlsx` 导入两企业、两用户、40 张发票、48 条流水，并建立 5 个规则版本。当前账套保存在 `data/runtime/app.db`，后续启动不会覆盖已保存的修改。`DB_PATH` 可指定独立账套。内置 U001/U002 为赛题模拟身份；身份切换用于演示企业权限，尚未集成真实账号登录。

## 演示路径

1. 选择 U001、甲企业、2026 年 9 月；查询本期金额或“哪笔银行支出最大”。预期最大为 T008，2680.50 元。
2. “检查本期发票用途，保留待办，优先处理 F009。”缺口为 F002、F003、F004、F006、F009，使用 R002 2.0。
3. “先补这张的用途。”系统只追问缺少内容；补充用途，再更正，查看最新预览。确认前数据库不变。
4. 明确保存一条长期回复偏好；新建对话，点击“继续任务”恢复预览。核对后点击“确认保存”，回读成功，缺口更新。
5. 台账可以修改用途、备注；记忆页可查看、更正、删除偏好和企业上下文。规则页可新增导入、修改版本、启用/停用。
6. 执行轨迹展开每个阶段、工具参数与完整结果，以及逐次模型请求中的提示、规则、记忆和输入预算。

演示视频：`deliverables/LedgerFlow-demo.mp4`，1080p，约 4 分 14 秒。包含中文合成旁白、烧录字幕、可切换的中文字幕轨和章节导航，独立字幕见 `deliverables/LedgerFlow-demo.srt`。视频重新调用真实 API 在临时账套执行，剪去模型等待并延长关键结果的阅读时间；不会修改日常演示账套。开发工作区保留历史无旁白 WebM，最终提交包只提供新版 MP4。

## 任务与技术边界

模型先输出经 Schema 校验的 JSON 计划，理解需求、选择读工具或提出变更；程序执行统一的计划、预览/执行、核验生命周期。回答模型依据执行结果生成自然语言，通过 SSE 增量输出。不存在服务端关键词路由替代模型理解。

通用 `analyze_finance` 支持银行/发票的筛选、排序、并列最大值、Top N、分组汇总与最长 24 个月比较。模型仅能选择字段和操作，不能提交 SQL/Python；金额由 Decimal 计算。更广的新数据源和跨源关联需要扩展语义层。

仅能修改发票用途、备注；企业与编号共同定位。预览绑定原记录及规则指纹，确认时再次检查权限和指纹。保存、回读及幂等凭据在同一事务中提交。旧预览遇到并发修改或规则变化即失效；重复操作返回原结果。新对话恢复不会自动授权保存。

任务进度、明确偏好/企业上下文、规则、当前业务数据分开维护；每用户每企业至多一个待办检查点和一个待确认变更。输入有 40000 字符上限，任务槽位固定保留，优先移除旧轮次；完整业务结果保留在记录中。无法识别的规则正文明确返回无法判定。

应用采用单进程工作台与 SQLite WAL。本地开发服务器用于比赛复现；多实例部署需增加外部锁和账号认证。不会执行记账、付款、申报、银行写入，也不猜发票用途或推断发票与流水的付款关联。正文规则解析覆盖赛题必填/金额门槛；任意复杂法律条款需审核后扩展策略。

## 验收

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
# 真实模型完整业务验收，使用临时数据库
.venv\Scripts\python.exe tests/competition2_live_acceptance.py
# 在全新虚拟环境安装运行依赖、启动并调用真实 API
.venv\Scripts\python.exe tests/clean_install_smoke.py
# 浏览器、移动端及真实录屏（需要额外安装）
.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe tests/competition2_browser_demo.py
# 重新制作中文解说 MP4（还需系统安装 FFmpeg / FFprobe）
.venv\Scripts\python.exe -m pip install -r requirements-video.txt
.venv\Scripts\python.exe scripts/produce_demo.py all
```

API 测试读取本机 `.env`；结果会写入 `tests/artifacts/`，不输出凭据。测试中期的失败报告不作为最终验收。最终对照表见 `docs/competition2-final-audit.md`；设计取舍见 `docs/DESIGN.md`。

视频制作细节、解说稿与分阶段复现命令见 `deliverables/DEMO.md`。普通启动不需要视频制作依赖。

## 代码位置

| 入口 | 职责 |
| --- | --- |
| `server.py` | Flask API、用户/企业范围、任务确认、SSE |
| `src/core/agent_loop.py` | 模型规划、执行、依据结果表达与输入快照 |
| `src/orchestration/conversation.py` | 缺失信息、任务恢复、授权、偏好管理 |
| `src/orchestration/task_service.py` | 通用生命周期、原值/规则校验、事务、幂等 |
| `src/core/context.py` | 预算与模型输入快照 |
| `src/tools/analytics.py` | 受约束的财务语义查询 |
| `src/knowledge/`、`src/memory/` | 有效规则与独立记忆 |

第三方前端库及许可证随 `static/vendor/` 提供，无 CDN 依赖。最终提交包采用白名单生成，排除 `.env`、虚拟环境、当前账套和历史调试产物；打包命令为 `python scripts/package_submission.py`。
