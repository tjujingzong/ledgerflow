# 验证与模型输入对比

日期：2026年11月9日。模型：已配置兼容服务的 `deepseek-v4-flash`。所有真实模型测试使用本机API配置；提交证据中不保存密钥。测试在临时账套进行，不修改日常数据。

## 功能验证

| 验证层 | 范围 | 证据 |
| --- | --- | --- |
| 程序回归 | 75项，含平台注册、文件版本、批次事务、权限、规则、任务恢复、故障回滚、重复防护、SSE与输入预算 | `tests/artifacts/regression-final.txt` |
| 真实API | 11轮复赛场景，含工资表、跨文件、Word 来源、批次预览/修订/确认、只读协作、长上下文和越权拒绝 | `tests/artifacts/semifinal-live.json` |
| 浏览器 | 页面实际操作、移动端布局、Agent/Skill/知识/文件/规则/记忆管理、逐次输入与工具记录、无横向溢出 | `tests/artifacts/semifinal-browser.json`、截图 |
| 清洁安装 | 原始运行依赖安装、HTTP页面/API、模型连接；最终ZIP另以固定版本解压安装并跑完整链路 | `clean-install-report.json`、`submission-clean-verification.json` |
| 视频 | 253.874秒、1920×1080、H.264/AAC、完整解码、字幕/章节、真实录制业务断言 | `deliverables/video-verification.json` |

`submission-clean-verification.json`记录的是重建最终包前、生产运行代码及依赖相同的候选包SHA；验收报告本身会随后加入ZIP，最终包哈希见包外`submission-manifest.json`。报告另保留已验收生产代码、依赖、原始资产与测试源码的哈希，最终完整性检查比对这些内容一致。逐文件内容可用`MANIFEST.json`核对，避免把候选包哈希误当成最终包哈希。

另保留 `tests/artifacts/provider-failure-example.json`：交付前一次独立真实API诊断中，回答阶段服务繁忙，程序返回`success=false`和明确失败说明，没有声称新保存成功。这是故障样例，不计入最终16轮通过报告；模型服务可用性不由本地程序保证。

## 输入方式对比

目的：检验长对话后，任务更正、有效规则、企业边界与当前回读信息是否仍能被正确使用。历史上下文实验报告 `tests/artifacts/context-benchmark.json` 保留了真实API对比；当前复赛对照由 `scripts/benchmark_semifinal.py` 以同模型、同初始账套和同批量任务复现，不冒充生产流量。

四个用例：恢复最新更正的F009用途；甲企业800元发票按2.0每张必填；乙企业刚好1000元按R003判定；以当前回读替代历史“未保存”结论。每个用例插入40条无关历史，比较最近6条、全历史、按作用域选择的检查点/规则/回读。每策略每用例仅1次，轮换策略调用顺序，温度0，输出上限180 token，结果全部保留。

| 输入策略 | 答对 | 输入token合计 | 输出token合计 | 平均墙钟秒 |
| --- | --- | --- | --- | --- |
| 最近窗口 recent_window | 0/4 | 2546 | 605 | 7.239 |
| 全历史 full_history | 4/4 | 5107 | 601 | 7.112 |
| 分层上下文 scoped_checkpoint | 4/4 | 1665 | 81 | 3.800 |

本轮分层输入比全历史少3442个输入token，约67.4%。最近窗口因所需事实已在窗口外而正确返回信息不足，但未完成业务问题，因此按“目标字段全部匹配”记0分；这不表示它产生了4次错误保存。分层上下文包含完成该用例所需的权威信息，信息选择由预设夹具给出，不是另一次检索器学习实验。

API返回的usage是用量依据，原始字段随报告保留。未获得供应商结算价格与缓存折扣信息，因此不提供人民币金额。若输入单价为P_in、输出单价为P_out（每百万token），未计缓存折扣的费用为 `(input_tokens × P_in + output_tokens × P_out) / 1000000`。实际账单以服务商为准。

耗时含网络、缓存、排队与可能的有限重试，本实验不足以证明稳定加速；4个用例也不足以推断总体正确率、统计显著差异或所有模型的表现。对比用于说明为什么不能只截取最近聊天、为什么要分开保存任务和规则。完整Harness正确性由独立业务验收与故障回归验证，不能由这张小表替代。

复赛对照复现：配置自己的API后运行 `.venv\Scripts\python.exe scripts/benchmark_semifinal.py --project . --report tests/artifacts/semifinal-comparison-after.json`。结果保留每次实际输入、答案、预期、耗时、调用和条件判定；不同时间及模型的数值可能变化。

## 最终提交包检查

运行 `scripts/package_submission.py` 生成两个上传文件；运行 `scripts/verify_submission.py` 从ZIP解压、新建环境、安装固定运行依赖与pytest，检查页面/API，运行回归与复赛真实模型验收。凭据仅传入子进程环境。报告写回后重新打包，再用 `--integrity-only` 检查最终包逐文件哈希、原始数据、视频、秘密排除及500MB限制。

不把回归中的模型替身测试冒充真实API，也不将演示旁白当作业务执行证据。视频剪去等待并延长关键结果阅读时间，保存行为和记录来自真实浏览器操作，制作说明见`deliverables/DEMO.md`。
