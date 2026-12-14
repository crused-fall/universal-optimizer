# 第二阶段 · Windows 分轮采集

在[本地环境](../INSTALL.md)内运行，玩家操作游戏。每轮只启动一个主采集源，保留原件和校验值。观察模式不会生成优化判定。不得在受保护游戏中注入 DLL、使用注入式叠加层或绕过保护。

## 实战观察

```powershell
.\bin\uo.cmd record --help
.\bin\uo.cmd record Demo.exe --source presentmon --seconds 60 --rounds 2 --scene gameplay
.\bin\uo.cmd record 1234 --source capframex --seconds 60 --rounds 2 --scene gameplay
```

替换正在渲染的程序名或 PID。省略 `--source` 时默认使用普通权限 PresentMon，CapFrameX 可复用已运行的实例。分别执行，前一条结束后再启动后一条。多进程重名时用 PID。CapFrameX 按进程名选择，同名候选不唯一时仍会拒绝。每轮 5 至 900 秒，可用 `--delay 5` 在每轮开始前等待 5 秒。进程启动时间、PID 或名称变化将中止后续轮次。

- PresentMon 使用[项目固定的 2.6.1 控制台](../INSTALL.md#live-panel)，核对路径和 SHA-256。使用当前用户权限和独立 ETW 会话，按目标 PID 计时。默认 `timed_submitted` 只测提交帧，关闭逐帧显示、GPU 与输入跟踪，仍独立采集 NVML 设备负载。需要显示帧和帧类型时加 `--track-display`，显示帧目标的系列自动启用。两种口径分开记录，限帧验证和从基线生成的复测系列要求模式一致。详见[本机对照与限制](repairs.md)。程序不会修改组成员、提权或停止其他会话。
- CapFrameX 需要由用户授权后单独启动的 1.9.2.4 便携版，使用普通 JSON 记录、无钩子和叠加层。临时开启 MCP 后重启生效。客户端仅访问 127.0.0.1 的 /mcp，不跟随重定向，不通过代理。默认端口 61524，可用 `--port` 指定。默认工作区目录 `.local/tools/cfx-lab-192/cfx/Portable/Captures` 可用 `--captures` 指定。上游[服务器启动](https://github.com/CXWorld/CapFrameX/blob/v1.9.2/source/CapFrameX/App.xaml.cs)使用通配地址，仅在受信网络与防火墙保护下按需开启。退出后还原偏好。客户端不改变系统或工具配置。
- 启动前分别核对 MCP 协议 2024-11-05、服务版本 1.0.0.0 和 Windows 应用文件版本 1.9.2.4。HTTP.sys 代管端口时要求唯一 CapFrameX 实例。版本不明或不匹配时停止，仍需检查原始 JSON 的版本。普通权限无法读取时可直接用 PresentMon。
- 根据[采集生命周期](https://github.com/CXWorld/CapFrameX/blob/v1.9.2/source/CapFrameX.Mcp/Tools/CaptureLifecycleTools.cs)检查空闲、候选 PID、启动回执和计时结束。只接受本轮随机标签、文件名全新、目录匹配的单轮记录。原生 JSON 没有交换链地址，标记为 unreported。PID 由回执提供，仅在同一进程存活时采用。中断后 CapFrameX 可能继续计时至本轮结束，控制器不发送无归属标识的全局停止请求。

每次在工作区创建独立的 `runs/<ID>/`。events.jsonl 为进度，原始 CSV 或 JSON 旁有规范化 CSV，round-N.json 逐轮落盘，observation.json 汇总状态和各轮结果。失败或取消仍保留已完成轮次。原始记录可能包含硬件标识，仅保留在本地。首尾各预留 1 秒，以第一个帧事件为相对零点。使用[第一阶段的计量口径](experiment.md)分别报告提交与有效显示间隔、有效样本和缺失数。即便帧类型均写着 Application 也不推算基础帧率。CPU 为整机，GPU 为 NVML 设备 0，首帧时间按请求与采集结束时间扣除帧跨度后所得区间的中点估计。若启动响应延迟或对齐误差上界超过 0.5 秒或有效窗口的 5%，或 GPU 样本覆盖不足，拒绝据此推荐调整渲染比例。不能做逐帧归因。不同场景、不同采集源的 FPS 不用于互相排名。

CapFrameX 的叠加渲染器需要明确选 `Off`，控制器每轮读回状态检查。只隐藏显示或单改 EnableHookOverlay 仍可能让程序在启动时重新启用 InGame 渲染器。客户端发现叠加层开启时拒绝采集。两套采集器已经分别用 60 FPS 的 D3D11 窗口校准，均读到 60.0 FPS。两者复用同类帧事件，结果用于复核采集路径。

## 玩家确认的对照组

另存并修改[示例系列](../tests/data/series.json)，填入真实游戏、场景、设备、目标和一个设置项。仅在可重复的场景使用。程序按 A/A、A/B、B/A 安排六次独立定时采集。预检会拒绝未知目标、帧生成策略冲突、未指定场景和无法验证的指标。CapFrameX 的交换链未报告，使用 `--rounds` 观察，严谨对照使用 PresentMon。玩家自行调节、核对游戏实际生效值并在终端输入，随后利用延时回到相同场景。不能确认时按回车取消。每个 B 轮采集结束后按目标询问动态画质、实测延迟及其来源，未测延迟可留空。最后一轮回到 A，若中途取消请自行确认恢复原值。

```powershell
.\bin\uo.cmd record Demo.exe --source presentmon --series tests/data/series.json --seconds 60 --delay 8
```

系列模式额外输出 plan.json、experiment.json。严格回放要求原始记录、规范化数据与采集时的方案摘要一致。交换链变化或未知时保留观察结果，暂停收益判断。可用 `.\bin\uo.cmd experiment runs/<ID>/plan.json` 独立复算，会标记为 `independent_offline`。运行状态证据来自玩家，不属于驱动级核验。设置写入与真实回滚属于第三阶段。证据不足时不建议自动保留。

## 复用与验证

2026-12-14 查阅[上游 PresentMon](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md)、[CapFrameX](https://github.com/CXWorld/CapFrameX/releases/tag/v1.9.2)及[记录实现](https://github.com/CXWorld/CapFrameX/blob/v1.9.2/source/CapFrameX.Mcp/Tools/RecordTools.cs)。许可、规模、维护反馈与选型口径见[架构](../ARCHITECTURE.md#4-已验证的复用边界)和[第一阶段](experiment.md)。CapFrameX 的 CX-PresentMon 属于同源实现，不按两项独立证据计算。本机 60 FPS 探针验证了 PresentMon 的 UTF-16 重定向输出，对 9 份已有 CapFrameX 原生文件复算得到 45 或 60 FPS。未引入新依赖、系统服务或自制 ETW 采集器。

运行 `.\bin\test.cmd` 验证无设备场景下的状态机、模拟回执、重复或错 PID、截断、超时、冲突、取消和调度。
