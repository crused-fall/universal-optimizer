---
title: "《光与影：33号远征》单游戏 DLSS 比例覆盖与恢复"
game: "Clair Obscur: Expedition 33"
engine: "Unreal Engine 5"
kind: shipped
hardware: "Core i9-13900H, RTX 4070 Laptop 8 GB, 16 GB RAM, Windows 11"
status: verified
date: 2026-12-14
---

## 验证目标

Steam 构建 23765773，驱动 621.47。只测启动与标题菜单，检查逐游戏设置能否控制 DLSS 超分比例并恢复。未加载存档。

## 对照与恢复

在 [NVAPI DRS](https://docs.nvidia.com/nvapi/group__drsapi.html) 中按完整 EXE 路径找到配置档，记录原值和继承来源。开启 NGX_DLSS_SR_OVERRIDE 后分别测试 DLAA 和自定义 61%。[字段定义](https://github.com/NVIDIA/nvapi/blob/main/NvApiDriverSettings.h)适用于驱动，不直接套用到游戏枚举。

游戏在 1920×1080 下自行写出的 sg.ResolutionQuality 依次为 58、100、61，撤销后重启回到 58。菜单里 NVIDIA 统计能识别两种目标模式，同时显示“未激活”。没有验证实战画质和模型激活。每组两轮各 10 秒，基线与恢复后提交 FPS 相差约 50%，不能用本组数据判定提速。

超分覆盖期间，除手动写入的开关、模式和比例外，启动游戏还出现 SL_DLSS_OVERRIDE。回滚必须比较启动前后差异，仅撤掉本轮新增且值仍匹配的项。恢复后重新加载会话并复查游戏配置和加载库。

## 失败样本

[OptiScaler 0.9.5](https://github.com/optiscaler/OptiScaler/releases/tag/v0.9.5) 仅主库与配置、DLSS 输入和输出、比例 1.60、关闭其帧生成与菜单。两次都记录到 38 次 1200×675 至 1920×1080 的成功处理，随后停在启动警告页。开启和关闭 NVIDIA 统计显示均复现。存在 Streamline 报错，因果未定。这一组合不宜默认启用。

## 2026-12-14 启动复测

Steam 构建 23765773，RTX 4070 Laptop 8 GB，驱动 621.47，Windows 11 ReviOS。六次关闭 OptiScaler 菜单的测试在 38 至 42 次成功调用后冻结。仅阻止 Steam 叠加层、调整超分比例、对齐分辨率请求或关闭游戏内帧生成均未解决。

作为 dxgi.dll 加载时，保留原生帧生成 2× 和 Steam 叠加层，将 [Menu] 下的 OverlayMenu 设回 true，保持 FGInput 和 FGOutput 为 nofg、Dxgi 伪装为 false。无需打开菜单面板。两次重启均进入主菜单，分别成功处理 6,180 和 6,260 次，游戏写回的分辨率比例为 62.5%。未进入存档，未验证实战稳定性。

[DXGI 初始化](https://github.com/optiscaler/OptiScaler/blob/v0.9.5/OptiScaler/hooks/Dxgi_Hooks.cpp#L321-L346)在原失败配置下会提前返回。两次成功日志均出现交换链包装和 [LocalPresent](https://github.com/optiscaler/OptiScaler/blob/v0.9.5/OptiScaler/wrapped/wrapped_swapchain.cpp#L454-L490)。这解释了开关为何会影响提交路径，具体阻塞点未定位。成功时仍见 1E7 和短暂的深度、运动矢量标签缺失。应分别核验日志、实际分辨率、菜单响应和持续帧提交。

## 2026-12-14 春日草甸手动实玩

关闭帧生成，1080p，原生平衡档写回 58%。OptiScaler 默认平衡档写回 58.8%，输入 1129×636。倍率 1.724 时写回 58%，输入 1114×627。两组游戏配置相同，接管日志的 [PerfQualityValue](https://github.com/optiscaler/OptiScaler/blob/v0.9.5/OptiScaler/upscalers/IFeature.cpp#L114-L164) 在校准前后从 1 变为 3。未直接获取原生底层枚举。相同比例不足以证明模型和质量模式相同。

各合并两段 20 秒林地移动，PresentMon 2.6.1 测得原生与接管平均 FPS 50.4 / 49.4，1% Low 25.5 / 21.8，P99 帧时间 33.80 / 35.78 ms。接管组有一帧 155.84 ms。手动路线不同，较相似的 8 秒花丛短样本方向相反。截图未见明确画质优势，无法判断连续运动中的闪烁。接管组从读档后到战斗观察 242 秒，5 次提交间隔超过 100 ms，最长约 492 ms，未复现持续冻结。只有接管组进入战斗。恢复游戏配置与原生 2×，保留玩家进度。

## 2026-12-14 原生 2× 帧生成与超分接管

保持游戏 1080p、DLSS 平衡档、58% 与原生 2×，OptiScaler 0.9.5 只接管超分，倍率 1.724。接管日志确认 1114×627 输入，读档阶段曾短暂停用插帧，跑动前已恢复每帧生成 1 帧。两组均正常退出，未复现持续冻结。

原生与接管各一次连续跑动 90 秒，按 [PresentMon 2.6.1](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md) 的 MsBetweenDisplayChange 统计，平均显示 FPS 为 96.4 / 89.1，显示 1% Low 为 40.5 / 28.6，超过 50 ms 的间隔为 0 / 6 次，最长 48.97 / 283.28 ms。排除每次截图前后各 0.32 秒仍为 96.8 / 89.7 FPS。FrameType 全为 Application，无法拆分生成帧与渲染帧。两组镜头和拾取进度不同，截图未见稳定的画质提升。此环境优先用原生 DLSS。清理接管文件并核对原文件，保留玩家进度。
