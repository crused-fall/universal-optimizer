# 离线实验 · 第一阶段

[架构与验收条款](../ARCHITECTURE.md#phase-1) · [输入样例](../tests/data/replay.json) · [可执行验收用例](../tests/test_experiment.py)

本阶段面向已有采集文件。它能回答同一场景下候选设置的两次表现是否一致、有无超过基线波动、哪些证据缺失。报告中的收益只针对输入样本。实验不会启动游戏、调用驱动、写入用户设置或保留变更。

## 运行一次

按 [INSTALL.md](../INSTALL.md) 准备工作区后，在仓库根目录执行。样例仅依赖仓库中的六个合成 CSV。

```powershell
.\bin\uo.cmd experiment --help
.\bin\uo.cmd experiment tests/data/replay.json
.\bin\uo.cmd experiment tests/data/replay.json --simulate
```

终端输出一条 JSON，其中 `report` 给出工作区相对路径。每次创建独立的 `runs/<实验ID>/experiment.json`，保留计划、每轮原件引用、SHA-256、指标、原因、收据与恢复状态。原始 CSV 以计划文件所在目录为基准，重放时请保留原件。可用以下方式读取报告。

```powershell
$summary = .\bin\uo.cmd experiment tests/data/replay.json --simulate | ConvertFrom-Json
$result = Get-Content -LiteralPath $summary.report -Raw -Encoding utf8 | ConvertFrom-Json
$result.runs | Select-Object id,arm,@{n='FPS';e={$_.metrics.displayed.values.avg_fps}},@{n='恢复';e={$_.restoration.status}}
```

模拟模式的预期结果如下。样例仅用于验算公式与控制流程。

| 顺序 | 轮次 | 组 | 显示 FPS | 显示 1% Low | 恢复 |
|---|---|---|---:|---:|---|
| 1、2 | aa1、aa2 | A、A | 50.0 | 47.6 | not_needed |
| 3、4 | ab1、ab2 | A、B | 50.0 → 66.7 | 47.6 → 62.5 | B 已恢复 |
| 5、6 | ba1、ba2 | B、A | 66.7 → 50.0 | 62.5 → 47.6 | B 已恢复 |

`status=completed`，`verdict.status=benefit`，`threshold_pct=5`，两对均按 B 相对 A 计算，基于一位小数的帧率各提升 33.4%。`retention_authorized=false`，`retained=false`。只读模式全部为 `not_needed`。两种模式下 `rendered.values.avg_fps` 都为 `null`。

## 输入契约

[records.py](../uo/records.py) 定义 JSON 类型、校验与读写规则。UTF-8，版本字段 `version` 为整数 1，版本化入口支持下表中的四种文档。输入保留扩展字段，重复键、未支持版本及非有限数字会被拒绝。未知目标约束阻止收益判定，变更对象只接受一个字段的三项描述。

| kind 与文件 | 用途 | 重放及查询 |
|---|---|---|
| `series` · series.json | 玩家确认的方案模板 | `record --series` 采集，尚无结果时 MCP 只显示计划状态 |
| `observation` · observation.json | 已完成、失败、取消或进行中的采集 | `decision analyze` 复算完整观测，`uo_get_results` 也能读取部分状态和脱敏原因 |
| `plan` · plan.json | 离线输入或采集时绑定的实验方案 | `experiment` 独立回放，`uo_run_experiment` 通过采集 ID 严格回放 |
| `experiment` · experiment.json | 判定、配对与恢复记录 | `uo_get_results` 可读独立实验摘要，重新计算需提供配套方案与原始记录 |

上述 CLI 在 Windows 使用 `.\bin\uo.cmd`，MCP 通过工作区记录 ID 查询。画质评审、设置及图形意图由各自模块解析，不直接作为实验方案。一般统计与新观测的 P99 取排序后第 `ceil(0.99 × N)` 项，首项编号为 1。旧观察记录缺少 `p99_method` 时沿用旧索引校验。

`experiment --strict` 对未完成或证据不足的实验在保存报告后返回退出码 2。明确回退仍是有效判定。`bench --strict` 要求有效帧和完整进程采样。无效输入返回非零退出码。一般对比仅在变化绝对值超过 3% 时显示好坏，资源使用变化只报告方向。不同来源或场景的比较显示警告。

| 字段 | 含义 |
|---|---|
| target | 游戏、可执行文件名、构建、硬件、驱动、供电、路线、分辨率、帧帽和帧生成状态。无帧帽用 null |
| capture | 相同的来源、版本、模式、时钟列和毫秒时间窗。使用左闭右开区间，预热数据放在窗口之前 |
| goal | basis 选择 submitted、displayed 或 rendered，allow_frame_generation 明确帧生成策略。支持 min_gain_pct、min_fps、min_low1_fps、max_long_frames、max_latency_ms 和 require_quality |
| change | key、before、after 均为字符串。只能描述一项设置，不能从计划加载代码或授予系统写权限 |
| rounds | 按采集顺序排列。每轮给独立 id、arm、csv、pid、进程创建时间 created_ns、交换链 chain、文件总数据行数 rows 与 evidence。可用 sha256 绑定原件。单轮显式给出的 target 或 capture 必须与全局条件相同 |
| evidence | readback、runtime 分别记录配置读回与运行时观察，source 说明来源。空对象可用于未知证据。质量底线要求 quality 为 pass 且 quality_source 为 player、motion 或合成测试的 synthetic。延迟底线要求 latency_ms 和 latency_source |

计划路径相对工作区根目录，CSV 相对计划目录，只能读取目录内的文件。Windows 路径建议也用正斜杠。格式错误或不支持的顺序会使 CLI 非零退出。能读出的实验即使某轮无效也会给出报告，调用方要检查 `status`、`verdict`、`runs[].errors` 和 `restoration`。

### 帧流与证据边界

- 每个 CSV 只提供一个渲染进程和一条交换链。使用带表头的 UTF-8 单行记录，支持 BOM 和 CRLF，最后一行须有换行符。必需列为 Application、ProcessID、SwapChainAddress、TimeInMs 或 CPUStartQPCTimeInMs，以及至少一列帧间隔。遇错 PID、换链、重复或倒退时间戳、行数不符、缺头尾覆盖会拒绝该轮。可选 ProcessCreatedNs 和 CaptureID 是用于绑定采集的扩展列。
- 标准 CSV 如果没有这些扩展列，创建时间和轮次来源由清单声明。请从采集记录提供真实元数据和原始哈希。控制器检查重复 ID 和整文件哈希，无法从改写过的文件证明路线、独立性或元数据真实性。切分一趟跑动不构成多次实验。
- 提交与显示分别取 MsBetweenPresents 和 MsBetweenDisplayChange。只用有效正间隔，零、空及 NA 不补零。指标记录列名、单位、窗口、样本数和缺失原因。主口径缺样保守判为证据不足，部分有效数据仍可供查看。记录 FrameType 的分布，第一阶段没有可靠的渲染帧分类器，基础帧率保留未知。限帧附近有 possible_frame_cap 提示。
- [bench.frame_stats](../uo/bench.py) 统一计算均值、最慢 1% 间隔的倒数、P99、最长间隔，另计严格超过 50 ms 的次数。百分比按相同舍入后的指标计算，零基线只报绝对差。[live.CSVLines](../uo/live.py) 复用增量拆行，整轮统计保留窗口内全部有效样本。面板原有 1 秒 FPS 和 15 秒低帧窗口保持不变。

## 判定与恢复

`A` 用于单轮检查，`AA` 估算自然波动，`ABBA` 可显示两个反向配对差值。完整的 `AAABBA` 才能同时核对基线和两个独立配对。两对均以 A 为分母，改善须各自严格超过 3%、A/A 帧率相对波动绝对值、用户最小收益三者的最大值。两对都明显变慢或触及用户底线时为 `regression`。方向矛盾、仅有配置读回、证据缺失或未超过门槛时为 `insufficient_evidence`。

[三类协议](../uo/adapters.py) 分别负责采集、导入和设置。[CSVImport](../uo/replay.py) 只实现导入。[控制器](../uo/experiment.py) 默认无写入适配器。显式选择模拟时，只在内存内模拟指定字段，把写前意图、收据及恢复结果追加至同目录 journal.jsonl。中断或部分失败后仍检查当前值和来源，恢复后再次读回。冲突、恢复异常或核验失败会停止后续轮次并返回 `recovery_required`。内存状态随进程消失。跨进程恢复、现场采集、系统授权、驱动控制和自动画质判别留待后续阶段。

## 复用与验收

2026-12-14 查阅 [PresentMon 列定义](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md)、[CapFrameX 的多轮分析](https://github.com/CXWorld/CapFrameX) 和 [pyperf 的比较与最小收益参数](https://pyperf.readthedocs.io/en/stable/cli.html)。沿用本项目已验证的 bench 和 live，避免安装采集后端、启动外部进程或新增依赖。PresentMon 与 CapFrameX 的上游下载口径、许可、玩家反馈和本机实测见[架构选型记录](../ARCHITECTURE.md#4-已验证的复用边界)。本次 GitHub API 复查分别为 2,749 / 214 和 1,441 / 62 Star / Fork。多轮原始帧合并会抹掉顺序，第一阶段按轮比较。

[pyperf 上游](https://github.com/psf/pyperf) MIT，965 Star、117 Fork，最近推送 2026-12-01。[16 条 GitHub 发布](https://api.github.com/repos/psf/pyperf/releases?per_page=100)无可计数的发行附件，未统计 PyPI 下载，关注度不能换算用户数。[资源计量问题](https://github.com/psf/pyperf/issues/259)有成员跟进，缺独立游戏帧流对照。[2.11.0](https://pypi.org/project/pyperf/2.11.0/)要求 Python 3.11 及以上，项目仍支持 3.10。仅参考多轮记录与最小收益思路。没有引入其运行器或系统调优功能。

从仓库根目录执行 `.\bin\test.cmd` 和 `git diff --check`。测试包括离线 CLI、六轮判定、逐字节分块和整批一致性、错误输入、模拟取消、写入部分失败、恢复冲突与恢复读回失败。旧版 bench、compare、monitor、plan 和 proc 仍可独立使用。compare 的零基线现在返回 absolute 和空的 change_pct。
