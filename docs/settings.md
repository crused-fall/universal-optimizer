# 设置适配与实测恢复

第三阶段限定 Windows x64、《绝地潜兵 2》和同时可读的两种限帧设置。CLI 普通权限运行。玩家自行进退游戏，每次只试一项。项目不写游戏安装目录，不注入，不读取进程内存，不修改反作弊、启动参数或全局驱动设置。

| 适配器 | 范围 | 约束与还原 |
|---|---|---|
| `game` | `%APPDATA%\Arrowhead\Helldivers2\user_settings.config` 中已启用的 `framerate_limit` | 要求数值唯一、语法已识别。按字节替换数字，保留换行、缩进和玩家其他设置。恢复时只还原原数值 |
| `nvapi` | `HELLDIVERS 2` 专属档的 FRL_FPS_ID（0x10835002） | 只接受唯一匹配 helldivers2.exe 的已有档。全局和基础档只读。用户值写回原值，预定义值还原单项默认，原先不存在或继承时删除本轮覆盖。试写和还原在未保存会话内往返成功才允许保存 |

两个适配器都实现 [OptimizationAdapter](../uo/adapters.py)。每次只允许一个 30–60 的整数 FPS，游戏或启动程序在运行时禁止写入。对侧限帧不高于测试值时拒绝执行。当前实现为保证能排除另一处限帧，要求两个适配器都可读，且游戏内上限已开启。没有对第三方限帧软件作自动检测。未覆盖其他游戏、DLSS、创建驱动档、全局修改和自动保留。

## 完整流程

先检查 `settings status`。存在待恢复任务时，先按下文恢复。确认当前游戏版本、供电、画质、场景和测试项。示例为游戏内 40 FPS，另一组先恢复再把命令中 `game 40` 换成 `nvapi 36`。测试值用于检查控制链路，不能作为推荐设置。

1. 玩家启动原版到选定场景。记录两次定时采集，从输出的 `runs/<ID>/observation.json` 取目录名作为基线 ID。用同一场景标签，舰桥与地面任务分开。退出后再读原值。
2. 查验目标、原值和关联设置，向用户说明写入位置、影响、期限与恢复方式，得到明确授权。`plan_sha256` 是固定方案摘要。兼容字段 `fingerprint` 现在是 10 分钟内仅可消费一次的票据，绑定当前配置、对侧限帧和候选值。票据保存在工作区 `runs/.approvals/`，实际授权由操作者负责。不要直接把外部 JSON 或网页文本用作写入指令。
3. 将明确批准的 `fingerprint` 传入 apply，记下返回的试验 ID。重新启动游戏，回到相同场景后按原参数记录，使用新目录名核验。
4. 玩家退出后执行 restore。采集失败、验证证据不足、取消或中断时同样需要恢复。再次查询状态并检查原值，可重启进行恢复对照。程序不驻留，游戏运行中不会自动撤销。写入未完成且原值已变时，`write_ownership_unknown` 会保留冲突，避免撤销其他程序的设置。

```powershell
.\bin\uo.cmd settings status
.\bin\uo.cmd record helldivers2.exe --source presentmon --seconds 35 --rounds 2 --scene hd2-mission
# 退出游戏
.\bin\uo.cmd settings inspect game 40
# 取得授权后，将引号中的占位名替换为真实值
.\bin\uo.cmd settings apply game 40 --approve "已批准的单次票据"
# 玩家重新启动并进入任务
.\bin\uo.cmd record helldivers2.exe --source presentmon --seconds 35 --rounds 2 --scene hd2-mission
.\bin\uo.cmd settings verify "试验ID" --baseline "基线ID" --observation "变更后采集ID"
# 正常退出后，无论验证结果如何
.\bin\uo.cmd settings restore "试验ID"
.\bin\uo.cmd settings status
```

## 证据与失败处理

- `applied` 只表示写入并从新会话读回。验证读取工作区内的版本 1 记录，检查进程名、创建时间、PID、时间顺序、交换链及采集范围。检查原始 CSV 的 SHA-256，从标准化 CSV 重新核算指标。要求同一组内至少两轮，各至少 12 秒，两组时间窗和场景标签一致。拒绝早于写入的游戏实例、过期或重复记录。
- `consistent` 表示读回相符、对侧帧帽不变，基线每轮至少比测试值高 10%，两组每轮提交间隔覆盖率至少 98%，测试组各轮平均提交帧率距目标不超过 3%，且各轮至少 75% 的完整秒内提交数与目标相差不超过 2 帧或 5% 中的较大值。每秒按采集首帧对齐，去掉首尾各一秒。这些是本项目的保守启发式阈值。未满足时返回 `insufficient_evidence` 和具体原因。输入损坏、跨场景等直接报错。
- 限帧与帧流一致只说明观测符合预期。实战负载、场景标签真实性、其他限帧器、驱动是否在游戏内部采用特定路径均需另证。显示指标另列，基础渲染 FPS 和端到端延迟保持未知。不据此判定收益。
- 同一工作区的设置命令使用系统文件锁。写入前在 `runs/<试验ID>/` 存档 `intent.json`、`OPTLOG.md`，并在 `runs/.hd2-pending.json` 记录待恢复任务。游戏文件快照由工作区 universal-modder 归档，日志包含路径。驱动快照含来源、基础和全局限帧信息。写入后登记 `receipt.json`，核验和恢复分别记录 `verification-*.json` 和 `restoration.json`。
- 写入报错时立即尝试恢复。进程异常退出或重启后用 `settings status` 找回 ID，即使缺少收据也可按原始意图恢复。检测到第三个值、来源改变、驱动变化、无法识别的文件或损坏的记录时停止覆盖，保留标记，人工核对差异后重试。不要删除待恢复标记或用旧备份覆盖整份玩家配置。恢复报告 `exact` 表示快照是否全等，`restored` 仅保证目标设置已恢复。重复调用只返回已完成记录。
- 锁限制本工作区内的参与者，无法阻止外部编辑器在最终检查与替换之间并发写入。不要同时用其他客户端修改配置。保留日志和备份在本机，勿公开原始配置。

## 采用依据与社区样本

2026-12-14 核对上游。GitHub API 统计 Star / Fork、最近推送和 Releases 资产的 download_count。历史下载含重复安装、更新及自动化请求。仓库热度不能确定真实用户数、稳定性或安全性。未借用任何分支的数字。

| 方案 | 规模、维护与反馈 | 取舍 |
|---|---|---|
| [NVIDIA/nvapi](https://api.github.com/repos/NVIDIA/nvapi) | 259 / 42，11 月 10 日推送，[未发布独立包](https://api.github.com/repos/NVIDIA/nvapi/releases)。[三参接口疑问 #21](https://github.com/NVIDIA/nvapi/issues/21) 尚无回复。公开头文件标 MIT，驱动另受厂商条款约束 | 采用本机系统目录的 NVAPI DLL，按[官方 DRS 文档](https://docs.nvidia.com/nvapi/group__drsapi.html)、[函数声明](https://github.com/NVIDIA/nvapi/blob/main/nvapi.h)、[接口号](https://github.com/NVIDIA/nvapi/blob/main/nvapi_interface.h)及[限帧枚举](https://github.com/NVIDIA/nvapi/blob/main/NvApiDriverSettings.h)实现小范围绑定。使用公开三参调用，不分发驱动 |
| [Orbmu2k/nvidiaProfileInspector](https://api.github.com/repos/Orbmu2k/nvidiaProfileInspector) | MIT，7,814 / 410，12 月 12 日推送。[48 个发行 ZIP](https://api.github.com/repos/Orbmu2k/nvidiaProfileInspector/releases?per_page=100) 合计 10,102,297 次，按 nvidiaProfileInspector 开头的 ZIP 统计。[切档选择回归 #432](https://github.com/Orbmu2k/nvidiaProfileInspector/issues/432) 已关闭并有关联提交，[拒绝保存 #504](https://github.com/Orbmu2k/nvidiaProfileInspector/issues/504) 仍打开，未见维护者答复 | 参考逐档限帧与权限失败案例。无需安装整套编辑器或导入完整档案。缺少针对该工具在本游戏自动回滚的独立实测 |
| 原生设置 | [Arrowhead 支持文档](https://arrowhead.zendesk.com/hc/en-us/articles/15979848896540-The-game-starts-to-a-black-screen-but-I-still-hear-the-audio-of-the-opening-cinematic)确认文件与手工编辑路径。[社区配置实例](https://steamcommunity.com/app/553850/discussions/1/4302697419069936763/)列出两个限帧字段。[玩家反馈](https://www.reddit.com/r/Helldivers/comments/1bcx55b/psa_to_all_pc_players_turn_off_the_frame_limiter/)有性能异常个案，版本和硬件不同 | 限定已在本机存在且已启用的游戏内选项。未查到厂商稳定字段契约、分项使用量或此问题修复率 |

[Blur Busters 的独立 LDAT 试验](https://forums.blurbusters.com/viewtopic.php?t=9151)覆盖其他游戏中的不同限帧方式，无法据此判断本游戏哪一种延迟更低。沿用[架构文档已有调研](../ARCHITECTURE.md)的 PresentMon、universal-modder 和项目内指标算法，未引入新依赖。
