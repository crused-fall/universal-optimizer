---
title: 绝地潜兵 2 游戏内与专属驱动限帧的分轮验证
game: HELLDIVERS 2
engine: Native Windows
kind: shipped
hardware: Windows 11 ReviOS, i9-13900H, RTX 4070 Laptop 8 GB, 16 GB RAM
status: verified
date: 2026-12-14
---

## 目标和环境

Steam 构建 27243501，NVIDIA 621.47，配置分辨率 1920×1080，垂直同步关，游戏内上限 80，专属驱动档原先没有限帧字段。玩家手动启动、进入地面任务和操作，普通权限 PresentMon 2.6.1 外部采集。按游戏进程、创建时间和交换链分组。

## 观测

每组两次独立计时，每次 35 秒去掉首尾各 1 秒。下列数字按提交间隔计算。两次计时来自同一次启动，任务负载未固定。舰桥另测两轮 57.9 和 60.2 FPS，未混入实战。

| 实战条件 | 平均 FPS | 1% Low | 超过 50 ms 的间隔数 |
|---|---|---|---|
| 原版 | 55.4 / 50.3 | 21.2 / 28.5 | 5 / 0 |
| 仅游戏内 40 | 39.9 / 39.9 | 24.8 / 23.7 | 1 / 2 |
| 仅驱动 36 | 36.0 / 36.0 | 22.5 / 22.3 | 2 / 1 |
| 恢复后 | 60.6 / 52.8 | 32.2 / 30.4 | 0 / 0 |

## 检验与恢复

1. 仅在游戏关闭后写配置。对照 [Arrowhead 记录的文件](https://arrowhead.zendesk.com/hc/en-us/articles/15979848896540-The-game-starts-to-a-black-screen-but-I-still-hear-the-audio-of-the-opening-cinematic)和[社区字段示例](https://steamcommunity.com/app/553850/discussions/1/4302697419069936763/)，仅改已启用的 `framerate_limit`。退出后还原 80。游戏会自行重写其他字段，不能用整文件回滚覆盖玩家变化。
2. 再通过 [NVAPI DRS](https://docs.nvidia.com/nvapi/group__drsapi.html) 只修改游戏专属档 `FRL_FPS_ID`，退出后删除本轮覆盖。独立驱动会话确认该字段重新缺省。临时设置不保留。
3. 两个限帧组分别有 66 个有效秒，全部在设定值 ±2 次提交范围内，仍各有 3 个超过 50 ms 的提交间隔。还原后重新启动游戏，两轮均超过两个测试上限。

这些数据仅支持限帧控制与恢复在该环境下可用。实战负载不同，目标上限也不同，不能比较限帧器优劣、推断瓶颈或承诺提升。未验证 DLSS、输入延迟或基础渲染帧率。复现和故障恢复见[操作说明](../../docs/settings.md)。
