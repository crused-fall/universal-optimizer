# Universal Optimizer 核心架构 V1.0

2026-12-14 确定设计。基于 [GameRipper665/universal-optimizer](https://github.com/GameRipper665/universal-optimizer) 的既有代码和 Git 历史增量开发。V1.0 表示设计版本，功能交付以代码、测试和 [README](README.md) 为准。第一阶段见[交付与验收](#phase-1)。

用户给出游戏、性能目标、画质和响应底线。系统在同一台机器上比较原设置与候选设置，提供可追溯的结论，并能恢复用户原值。第一批用例是 Windows 上玩家操作、项目监控的单机游戏。DLSS 是首个验证案例，通用核心不依赖特定游戏、显卡或 AI 客户端。

## 1. 系统边界

```text
玩家 ── Codex 或直接 CLI ────────┐
玩家 ── G-Assist 可选插件（待验证）──┤
                                ▼
                 CLI / 本地 MCP 共用的 Python 接口
                                │
             环境与能力识别 → 目标与单变量提案
                                │
                      权限、冲突与范围检查
                                ▼
    工作区记录 ←────────── 实验控制器 ──────────→ 结果报告
       ↑                 /        |        \
    知识库        采集与分析    执行与恢复    生效与画质验证
                     │            │              │
              PresentMon 或    原生配置、NVAPI    读回、运行日志
              CapFrameX        可选图形增强       玩家确认
              + NVML / CPU
```

入口负责表达意图。模型只能提交结构化提案，不能将网页、日志或游戏文本直接变成命令。控制器检查授权、组织重复实验、维护状态和判定结果。适配器负责与具体工具交互。已有 [CLI](uo/cli.py) 和 Python 模块是起点，核心按需运行，无须常驻服务、全局插件或数据库。

## 2. 模块与接口

表中的接口为目标设计。模块代表职责，可合并在同一 Python 文件中，避免为每一行创建包和进程。

| 模块 | 入口与输出 | 复用范围 | 项目负责 |
|---|---|---|---|
| 环境识别 | `discover(query) → Target` | [plan](uo/plan.py)、universal-modder、psutil、NVIDIA App | 确认 EXE、版本、进程创建时间、GPU 和反作弊风险 |
| 能力识别 | `capabilities(target) → Capability[]` | 已安装库、驱动和工具清单 | 分开表达可读、可写、可验证、可恢复和未知，识别冲突 |
| 性能采集 | `start_capture(target, spec) → Session` | [monitor_win](uo/monitor_win.py)、PresentMon、CapFrameX、NVML | 绑定进程、统一时钟、记录缺口和来源 |
| 性能分析 | `analyze(run) → Metrics` | [bench](uo/bench.py)、[live](uo/live.py)、CapFrameX | 统一指标范围，区分提交、显示和真实渲染，提示限帧干扰 |
| 优化决策 | `propose(goal, capabilities, metrics) → Plan` | Codex、现有建议和知识库 | 生成单变量候选、预期效果、代价和停止条件 |
| 优化执行 | `apply(change, snapshot) → Receipt` | 游戏配置、NVAPI、可选第三方工具 | 按游戏映射字段和枚举，声明重启要求，限制写入范围 |
| 生效验证 | `verify(receipt, evidence) → Verification` | 配置读回、驱动状态、日志、玩家确认 | 区分写入成功与实际运行状态 |
| 自动测试 | `experiment(plan, adapters) → Experiment` | 玩家操作、游戏自带基准、可复现场景 | 组织 A/A、A/B、B/A，管理失败、中断和重试 |
| 画质评估 | `evaluate_quality(a, b) → QualityEvidence` | 已有截图对照、用户观察 | 匹配机位，记录锐度、拖影、闪烁、HUD 和不确定性 |
| 效果评估 | `evaluate(experiment, goal) → Verdict` | 现有指标、比较与异常检查 | 判断收益、退化和证据不足，解释触发条件 |
| 备份回滚 | `snapshot(scope)`、`restore(snapshot, receipt)` | universal-modder 的文件备份 | 原值与继承来源、冲突检查、异常恢复、恢复后核验 |
| 知识库 | `query(target)`、`record(finding)` | [知识笔记模板](knowledge/TEMPLATE.md)、手册 | 按版本、驱动、硬件和证据范围索引，区分个案与通用结论 |

### 适配器协议

采集与改设置有独立生命周期。采集器只需要采集接口，离线导入器只需要读取接口。以下为调用约定，具体类型、错误及序列化由第一阶段测试固定。

```text
CaptureAdapter       start_capture(target, spec) → session
                     stop_capture(session) → run
ImportAdapter        load(source, metadata) → run

OptimizationAdapter  capabilities(target) → capabilities
                     read(target) → observed_state
                     snapshot(scope) → snapshot
                     validate(change) → checks
                     apply(change, snapshot) → receipt
                     verify(receipt, evidence) → verification
                     restore(snapshot, receipt) → restoration
```

适配器对每项设置声明允许值、作用对象、权限、互斥项、写入时机、重启要求与恢复能力。只读或人工路径不注册写入能力。控制器先校验授权与可恢复性，再快照、执行、读回和检查运行时效果。验证失败或临时授权到期后恢复。模型和界面不能跳过控制器。

## 3. 统一数据与实验规则

| 数据 | 必须能表达的内容 |
|---|---|
| 目标与目标值 | 游戏标识、构建、硬件、驱动、电源、场景、分辨率、帧帽、期望的 FPS 口径、是否允许帧生成、体验底线 |
| 单次记录 | 格式版本、实验与轮次 ID、A/B 标签、数据源与版本、采集模式、PID 和创建时间、交换链、时间范围、有效样本数、缺失原因、原始数据引用 |
| 指标 | 名称、单位、时间窗、来源、有效性。帧间隔使用毫秒，整机 CPU、整卡 GPU 和进程指标单列 |
| 变更与证据 | 请求值 → 配置读回 → 运行时证据 → 实测结果。字段来源、授权范围、原值、预期写后值与恢复结果分别保留 |
| 结论 | 收益、退化或证据不足，附理由和触发指标。是否获准保留、是否已恢复单独记录 |

记录保存在工作区 `runs/<实验ID>/`，采用可离线读取的版本化 JSON 和原始采集文件。优先引用原件，避免覆盖旧实验。导入时保留来源与未知字段的语义，缺失量不能填零。涉及隐私的路径、存档、截图和硬件标识不进入公共知识库。

1. **确认目标。** 先匹配可执行文件和渲染进程，再检查时间范围与交换链。进程名重复、采集为空、记录陈旧或换链未解释时标为无效或待核实。每轮只采用一个主采集源，面板与离线分析共用同一口径。
2. **控制变量。** 预热后对原设置 A 至少测两次。B 每次只改变一项，分别执行 A→B 和 B→A。固定游戏版本、路线、供电、帧帽与采集方式。手动游玩时支持等待玩家就绪，不能把一趟跑动切成两次独立测试。
3. **核算表现。** 平均 FPS 为 1000 除以平均有效帧间隔。1% Low 为最慢的 `max(1, floor(N × 0.01))` 个间隔平均值的倒数乘 1000。另列 P99、长帧次数与最长间隔。提交使用 `MsBetweenPresents`，显示使用有效 `MsBetweenDisplayChange`。帧类型证据不够时基础帧率留空，禁止将显示帧率除以插帧倍率。没有可信延迟测量就保留未知。
4. **评价收益。** 主性能指标的相对改善须超过项目 3% 线、A/A 自然波动和用户最小收益要求中的最大值，且两对方向一致。零基线只报绝对差。稳定性、长帧、画质和延迟受用户底线约束。必要指标缺失、场景不匹配或结果矛盾时不自动保留。静态截图无法排除动态重影。
5. **恢复与记录。** 无论结果如何，临时修改按授权恢复。结果和恢复状态独立验收。用户明确同意长期保留且核验通过后才可保留变更。

## 4. 已验证的复用边界

| 工具 | 接入与边界 |
|---|---|
| [PresentMon](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md) | 默认复用 Windows CLI 与管道。当前面板关闭显示跟踪，只能报告提交帧率。显示与帧类型需要单独验证采集配置和驱动支持 |
| [CapFrameX](https://github.com/CXWorld/CapFrameX#mcp-server-ai-integration) | 通过 HTTP MCP 可调用采集、帧时间、指标和比较。本机 1.9.2 的 `cfx_start_capture` 按进程名选择，须另核验 PID 与新记录。与 PresentMon 的同源数据只作计算互验 |
| [NVML](https://developer.nvidia.com/management-library-nvml) | 读取整卡遥测，先确认设备映射。映射不清时不作游戏独占归因 |
| [NVAPI DRS](https://docs.nvidia.com/nvapi/group__drsapi.html) | 本机已验证《33号远征队》配置档超分比例写入、读回与恢复。检查同档关联的应用，不据此宣称所有游戏的模型预设均生效 |
| NVIDIA App 与 [G-Assist](https://github.com/NVIDIA/skills/blob/main/skills/g-assist-mcp-skill/SKILL.md) | 分别为 HTTP MCP 和 stdio MCP。本机可用前者发现游戏与整套预设，后者辅助查状态和诊断。尚未验证 G-Assist 能直接控制 CapFrameX 或通过本机 MCP 逐游戏写回所有 DLSS 字段。恢复默认值不能替代恢复原值 |
| [OptiScaler](https://github.com/optiscaler/OptiScaler/releases/tag/v0.9.5) 与 [DLSS Swapper](https://github.com/beeradmoore/dlss-swapper) | 运行时接管与版本管理分开。0.9 分支已结束主动开发，v10 另验。DLSS Swapper 先参考版本与恢复机制，未假定存在可调用的自动化接口 |

### 选型证据与限制

2026-12-14 的 GitHub 公开数据快照见下表。Star / Fork 表示仓库关注度。下载为当日可见历史发布附件按项目口径汇总，含版本更新和重复请求，不能换算为用户数或证明安全。上游、第三方分支与厂商产品分开评价。当前优先复用已核验的本机接口，不在项目中重发第三方程序。

| 上游与发布来源 | Star / Fork | 下载约数 | 证据与取舍 |
|---|---:|---:|---|
| [universal-modder](https://github.com/rehan-remade/universal-modder) | 10,173 / 1,160 | 无正式包 | MIT，沿用项目锁定版本的识别和备份。独立恢复可靠性统计不足 |
| [PresentMon](https://github.com/GameTechDev/PresentMon/releases) | 2,747 / 214 | 73.9 万 | MIT，历史多包合计。本机限帧校准通过，[换链反馈](https://github.com/GameTechDev/PresentMon/issues/758)提示需验证帧类型 |
| [CapFrameX](https://github.com/CXWorld/CapFrameX/releases) | 1,440 / 62 | 27.0 万 | 随附组件许可分别核对。本机已复算五份记录，也遇过空记录。[DLSS 信息请求](https://github.com/CXWorld/CapFrameX/issues/397)不能作为功能支持证明 |
| [OptiScaler](https://github.com/optiscaler/OptiScaler/releases) | 13,630 / 644 | 226.1 万 | GPL-3.0，25 个同名 7z 主包。[独立测试](https://www.techspot.com/article/3096-handheld-gaming-holy-grail-dll-upscaling/)显示效果依游戏而异。[显存问题](https://github.com/optiscaler/OptiScaler/issues/1348)有维护者跟进与夜间版改善反馈。只作可选项 |
| [DLSS Swapper](https://github.com/beeradmoore/dlss-swapper/releases) | 8,278 / 256 | 305.3 万 | GPL-3.0，历史主包。[库识别问题](https://github.com/beeradmoore/dlss-swapper/issues/996)有作者跟进，缺本机同条件画质收益验证 |

NVIDIA App、G-Assist、NVAPI 和 NVML 按厂商提供的接口及许可使用，缺少同口径用户数据和逐游戏维护响应统计。[G-Assist 早期独立体验](https://www.pcgamer.com/software/ai/i-tested-nvidias-ai-gaming-assistant-it-advised-me-to-update-to-old-drivers-and-told-me-i-wasnt-playing-a-game-i-was-playing-a-game-but-maybe-i-shouldve-expected-that-from-version-0-1/)与本机测试均提示需单独核对目标。插件仓库规模不代表助手的装机量。

## 5. 权限与恢复

- 遵循 [AGENTS.md](AGENTS.md) 和 [工作区安装规则](INSTALL.md)。核心以普通权限运行。外部写入须事先明确路径、影响、期限和回退方式，复用同范围有效授权。不得默认安装服务、修改全局驱动配置或提权。
- 修改前用工作区的 `bin\um.cmd backup` 备份涉及的文件，登记新增文件、哈希和恢复路径到 `OPTLOG.md`。驱动字段另存不存在、继承、预定义或用户值。保留玩家存档和授权范围之外的变化。
- 写操作前持久化意图，执行后记录收据。对同一配置档或游戏目录串行写入。启动时检查未完成的恢复。当前值与预期写后值冲突时停止覆盖并报告。恢复后重新读回，必要时按授权重启复核。重复恢复应安全。
- 联网反作弊游戏只使用允许的原生设置、官方启动选项、文档化配置及驱动或系统选项。禁止包装器、注入、补丁和规避保护机制。来源、兼容性或恢复路径不明时保留只读能力。

## 6. 对外接口与路线

第五阶段已通过 `bin\uo.cmd serve` 暴露本地 stdio MCP，与 CLI 共用决策、采集、实验和恢复代码。下表为接口职责。实际参数、一次性授权和 G-Assist 工作区验证范围见[接口说明](docs/decision.md)。默认会话只读，不能直接应用建议。没有安装系统插件。

| 工具 | 输入与输出 |
|---|---|
| `uo_discover_game` | 查询条件 → 目标与身份凭据 |
| `uo_get_capabilities` | 目标 ID → 支持项与约束 |
| `uo_analyze_performance` | 记录 ID → 性能指标与瓶颈线索 |
| `uo_create_plan` | 实测记录 ID、目标和约束 → 有范围和代价的玩家复测建议 |
| `uo_run_experiment` | 记录 ID → 回放配对实验，或经本地授权验证临时试验 |
| `uo_query_compatibility` | 游戏、构建、驱动、硬件、场景 → 匹配级别及局限 |
| `uo_capture` | 单次授权的进程、时长、场景 → PresentMon 双轮记录 |
| `uo_apply_limit` | 精确授权的适配器与帧帽 → 临时试验收据 |
| `uo_graphics_catalog` | 无参数 → 本地资源校验、支持的构建与图形方案、待恢复状态 |
| `uo_recovery_status` | 无参数 → 当前待恢复试验 |
| `uo_get_results` | 实验 ID → 指标、证据、建议与恢复状态 |
| `uo_commit_changes` | 试验、基线、实测 ID 与独立授权 → 已验证帧帽的保留结果，与 Git 提交无关 |
| `uo_restore` | 限帧实验 ID → 恢复结果、差异或冲突 |

| 阶段 | 交付 | 优先级 |
|---|---|---|
| 1 | 统一数据格式、适配器协议、实验控制器，先做离线回放 | P0 |
| 2 | 对接 PresentMon 与 CapFrameX，自动调度实测和 A/B 比较 | P0 |
| 3 | 游戏配置与 NVAPI 适配器、运行时证据、可靠恢复 | P0 |
| 4 | 优化决策、兼容性知识库、画质评估 | P1 |
| 5 | MCP 接口和 G-Assist 互操作验证 | P1 |
| 6 | [OptiScaler、DLSS 超分库版本管理、RCAS 实验与恢复](docs/graphics.md) | P2 |

第六阶段的 [GraphicsAdapter](uo/graphics.py) 在单个已识别的 Steam 构建上实现设置协议。默认在工作区副本测写入与恢复。配置接管、锐化实验和单独换库互斥。真实运行证据单列，MCP 可读取资源、结果和恢复状态，图形写入与恢复只开放本地 CLI。验收范围见[历史日志和副本验证](knowledge/notes/expedition-33-graphics.md)。

<a id="phase-1"></a>
## 7. 第一阶段交付与验收

**目标是让现有脚本中已经验证的测量和实验流程可以在没有游戏、显卡及管理员权限的环境中复现。** 本阶段只读取测试输入，在工作区输出结果。实际接管、驱动写入和联网服务留给后续阶段。

1. 定义带格式版本的基础数据类型与 JSON 往返规则，覆盖目标、采集口径、轮次、变更、证据、结论和恢复状态。复用现有 Python 工程及依赖。
2. 定义采集、导入与设置适配器协议。提供一个可执行的离线 CSV 导入路径和内存模拟适配器，运行时工具缺席也能测试。兼容既有 `bench --from-csv` 和 `compare` 用例。
3. 实现实验控制器的最小流程。支持只读回放、A/A 和两组反向配对，按整轮比较，输出逐轮证据和结论。以模拟适配器测试取消、部分失败、恢复和冲突，禁止实际外部写入。
4. 在已有 CLI 暴露可复现的本地调用方式，提供基于脱敏小样本的使用示例。保持 `plan`、`bench`、`compare`、`monitor` 和 `proc` 兼容。实际命令随实现写入 README。
5. 用正常数据、缺列、空值、错 PID、重复记录、换链、截断、零基线和帧类型缺失验证结果。相同有效帧流的批量与分块计算须在同一时间窗、公式和舍入规则下相符。不可比的数据不能产生自动保留建议。
6. 使用工作区 `bin\test.cmd` 运行测试，执行 `git diff --check`。提交验收说明时列出新增入口、样例输入与输出、测试结果以及尚未覆盖的边界。测试和文档不得依赖本机私有路径或被 Git 忽略的实验数据。
