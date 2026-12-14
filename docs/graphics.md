# 第六阶段 · 单机图形实验

Windows x64。当前写入范围只有《光与影：33号远征》Steam App 1903340、构建 23765773、指定 EXE 和原版 DLSS SR 310.2.1.0。新构建、其他商店版本、联网保护、扫描不完整、已有包装器或插件冲突时停止。识别出 DLL 只能说明文件存在。

| 方案 | 改动 | 适合的对照 |
|---|---|---|
| `opti58` | OptiScaler 0.9.5，DLSS 输入和输出，倍率 1.724，约 58% | 原生同等比例 |
| `opti625` | 倍率 1.60，62.5% | `opti58`，只比较比例 |
| `rcas58` | 在 58% 方案上启用 RCAS，锐度 0.30 | `opti58`，只比较锐化 |
| `sr3109` | 只将 NVIDIA 超分库从 310.2.1.0 换到 310.9.16.0 | 原版原库，不加载 OptiScaler |

前三项在 `Sandfall/Binaries/Win64/` 新建 `dxgi.dll` 和 `OptiScaler.ini`。使用原始模板，设置进程过滤、`OverlayMenu=true`、异步调试日志，关闭自带帧生成、自动检查更新、ASI 插件、NVAPI 覆盖和硬件伪装，不要求关 Steam 叠加层。末项只替换 `Sandfall/Plugins/NVIDIA/DLSS/Binaries/ThirdParty/Win64/nvngx_dlss.dll`。四项都不修改游戏自身的帧生成开关、帧生成库、光线重建库、驱动或存档。

## 在工作区复现

按 [INSTALL.md](../INSTALL.md) 准备环境。测试本身使用合成字节和日志，无须下载 DLL。

```powershell
.\bin\test.cmd -k graphics
.\bin\uo.cmd graphics catalog
.\bin\uo.cmd graphics status
```

真实副本测试要有相应游戏和获准使用的本地文件。下列路径用自己的文件替换，两项材料可分开导入。工具不下载文件、运行安装器或加载 DLL。

```powershell
$game = 'D:\SteamLibrary\steamapps\common\Expedition 33'
.\bin\uo.cmd graphics inspect $game
.\bin\uo.cmd graphics prepare --archive '.\runs\input\Optiscaler_0.9.5-final.20261116.7z'
.\bin\uo.cmd graphics prepare --sr '.\runs\input\nvngx_dlss.dll'
.\bin\uo.cmd graphics plan $game opti58
.\bin\uo.cmd graphics lab $game opti58
.\bin\uo.cmd graphics lab $game opti625
.\bin\uo.cmd graphics lab $game rcas58
.\bin\uo.cmd graphics lab $game sr3109
.\bin\uo.cmd graphics review 'input\OptiScaler.log'
```

- `prepare` 校验[固定摘要](../uo/graphics_assets.py)，用系统 tar 从已核对的 7z 仅读取主库和模板。超分库须匹配 NVIDIA 发布文件的 SHA-256、Git blob、Windows 签名和文件版本。资源写入 `.local/tools/graphics-v1/`，校验失败时不覆盖。未捆绑任何二进制。
- `inspect` 只读检测。`plan` 把构建、游戏目录、变更文件、模板内容和资源摘要绑定到固定摘要 `plan_sha256`。`fingerprint` 为 10 分钟单次票据，消费后要重新生成。操作前仍须核实授权。
- `lab` 在 `runs/<ID>/copy/` 模拟必要目录，只复制原版超分库。先备份、写入和读回，再自动恢复。成功时 `lab.json` 中有 `status=lab_passed`、`runtime=not_run`。每轮保留副本和凭据。可用 `graphics status` 检查中断。
- `review` 输入相对 `runs/` 的单次 0.9.5 正式版日志。持续调用要求 DLSS 创建成功、至少 100 次成功调用、跨度 10 秒到 6 小时、最大间断不超过 2 秒且没有记录到相关失败。阈值用于筛查。信息级日志缺少逐次数据时返回 null。记录到成功调用也可能随后冻结。

## 副本空间与清理

`graphics inspect` 显示各方案的工作区预计峰值字节数。启动副本试验前会复核磁盘剩余空间，实际压缩率和文件系统开销可能不同。

```powershell
.\bin\uo.cmd graphics cleanup
.\bin\uo.cmd graphics cleanup --apply
```

第一条命令列出可回收字节数、试验 ID 及跳过项。第二条只删除已通过并完成恢复的试验目录中重复的 `copy` 原版 SR。每次核对摘要、文件身份和其他完好副本，保留 `before`、备份 ZIP、原始配置、报告及待恢复试验。配置冲突、已改动或缺少备份的试验需要单独核查。

## 获得独立授权后的实机流程

本阶段验收仅使用副本和历史日志。下面的流程会写入游戏目录。需先说明方案列出的文件、第三方代码在游戏进程内运行的影响、保留期限和恢复步骤，并获对应授权。只限受支持的单机离线环境，禁止用于受保护的联网游戏。不要在实测期间更新、校验游戏文件或手动编辑模组配置。保持可信的本地工作区，工作区锁无法阻止外部程序并发写入。

1. 关闭游戏和启动器进程。执行 `graphics plan`，复核路径和方案。确认授权后，使用同一方案的指纹。一次仅一个真实试验。
2. 成功写入后由玩家启动游戏。按[采集说明](record.md)在同一进程采两轮。在游戏仍运行时执行 `verify`。完成或失败后退出游戏，执行 `restore` 并复查 `status`。程序不常驻，正常部署后须显式恢复。写入部分失败会尝试立即恢复。
3. 只在保持相同版本、路线、供电和设置时按[配对实验](experiment.md)比较。用[画质工具](decision.md)和玩家运动观察核对锐度、重影和闪烁。调试日志有额外开销。不能用日志调用数推算显示 FPS 或插帧前帧率。

```powershell
.\bin\uo.cmd graphics apply $game opti58 --offline --approve '已批准的单次票据'
.\bin\uo.cmd graphics verify '图形试验ID' --record '同一进程的采集ID'
.\bin\uo.cmd graphics restore '图形试验ID'
.\bin\uo.cmd graphics status
```

`verify` 检查进程路径、PID、创建时间、文件摘要、已加载模块路径和同进程采集记录。OptiScaler 还需新日志、匹配的 DLSS 设置和输入尺寸。证据完整时只报告 `dlss_calls_observed` 或 `library_loaded`。RCAS 配置无法证明锐化着色器真正执行，换库无法独立确认驱动使用的模型。证据不足保留 `insufficient_evidence`，不会自动保留任何改动。

`intent.json` 记录涉及的文件、写入前后摘要及 `.local/um/backups/` 内的 ZIP。收据、恢复结果、运行时报告和 `OPTLOG.md` 归入同一个试验目录。中断后先看 `status`，再按 ID 恢复。只处理原值或同时匹配本次文件身份、成功写入记录和内容摘要的文件。游戏已更新时仅可清除原目录内可确认归属的新增文件，禁止将旧 SR 写入新构建。遇到第三方修改则保留待恢复标记，先比对备份和当前文件。不要直接删除标记或覆盖他人修改。如果 INI 冲突导致代理仍在，先保持游戏关闭。另获针对性许可后可运行 `graphics restore <ID> --remove-owned-proxy`，仅移除能证明归属的代理，保留改过的 INI 与冲突状态。旧记录缺少归属证明时需人工比对。中断后只要待恢复标记仍在，重试就会再核对文件。MCP 仅通过 `uo_graphics_catalog`、`uo_get_capabilities`、`uo_get_results` 和 `uo_recovery_status` 查询。

## 选型及证据

2026-12-14 查询 GitHub 上游仓库和公开 Release API，含预发布附件，按名称筛选并累加 download_count。下载可重复，Star、Fork 和下载量均无法换算成活跃用户或证明安全。未将第三方分支、Nexus Mods 或其他渠道合并。

| 上游 | Star / Fork、最近推送、下载口径 | 证据与决定 |
|---|---|---|
| [OptiScaler](https://api.github.com/repos/optiscaler/OptiScaler) | 13,633 / 644，12 月 13 日。[27 个发布](https://api.github.com/repos/optiscaler/OptiScaler/releases?per_page=100)中 25 个以 OptiScaler 开头的 7z 共 2,261,948 次 | GPL-3.0。采用[0.9.5 正式版](https://github.com/optiscaler/OptiScaler/releases/tag/v0.9.5)以复现实测。0.9 分支结束主动开发，未将 v10 夜间版或 MFG 分支视为等价。[独立测试](https://www.techspot.com/article/3096-handheld-gaming-holy-grail-dll-upscaling/)涉及其他游戏。[显存报告](https://github.com/optiscaler/OptiScaler/issues/1348)有协作者回应和夜间版改善反馈。[本作 Steam 叠加层报告](https://github.com/optiscaler/OptiScaler/issues/607)关闭但无讨论，不能解释本机所有冻结 |
| [DLSS Swapper](https://api.github.com/repos/beeradmoore/dlss-swapper) | 8,281 / 256，12 月 12 日。[50 个发布](https://api.github.com/repos/beeradmoore/dlss-swapper/releases?per_page=100)中名称匹配 `^DLSS.Swapper.*(exe\|zip)$` 的 83 包共 2,903,556 次，筛选范围比架构初稿窄 | GPL-3.0。参考版本管理和恢复设计。未确认满足本项目精确授权与恢复要求的命令行接口。[游戏库识别](https://github.com/beeradmoore/dlss-swapper/issues/996)有作者跟进。[媒体转述作者警告](https://www.tomshardware.com/video-games/pc-gaming/modding-tool-dlss-swapper-might-infect-your-pc-with-malware-if-you-download-the-wrong-files-app-creator-warns-against-using-random-user-submitted-dlls)涉及来源不明的 DLL。缺少本作同版本的独立收益实测，不接收用户上传库目录 |
| [NVIDIA DLSS](https://api.github.com/repos/NVIDIA/DLSS) | 1,747 / 142，10 月 16 日。[26 个发布](https://api.github.com/repos/NVIDIA/DLSS/releases?per_page=100)的 Windows 演示包 112,289 次，仅统计演示包 | 按 [SDK 许可](https://github.com/NVIDIA/DLSS/blob/v310.9.16/LICENSE.txt)核对可使用范围，只读取本地合法副本。以[官方 SR 文件](https://github.com/NVIDIA/DLSS/blob/v310.9.16/lib/Windows_x86_64/rel/nvngx_dlss.dll)作版本约束。缺少本作该版本的独立复测、用户共识和维护响应数据 |

沿用项目已有的 universal-modder 备份、采集复核和设置恢复工具。上游软件与本仓库分别遵循各自许可。历史证据见[知识笔记](../knowledge/notes/expedition-33-graphics.md)。
