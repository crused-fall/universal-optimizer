---
title: G-Assist MCP 后端和工作区 V2 插件验证
game: Universal Optimizer
engine: Python 3.12 / NVIDIA G-Assist
kind: project
hardware: Windows 11, RTX 4070 Laptop 8 GB, NVIDIA 621.47
status: verified
date: 2026-12-14
---

## 验证范围

在 Windows 普通权限工作区测试两条通信路径。复用玩家授权保存在本机的实战记录，未再次启动游戏。插件测试只在工作区进行。

## 结果

1. 官方 G-Assist stdio 后端报告 gassist 0.1.0，提供 22 个工具。只读状态工具能返回驱动与助手的限帧和 DLSS 状态，但没有目标游戏参数。不能用这次查询确认某个游戏的 DLSS 生效。
2. 工作区模拟宿主采用 NVIDIA SDK 的 V2 协议，调用插件的 performance。插件通过本地项目 MCP 读取已录制的《绝地潜兵 2》数据，得到两轮提交 FPS 55.4、50.3，1% Low 为 21.2、28.5，与 CSV 复算相符。
3. 默认项目 MCP 只读，实际授权路径用临时配置副本验证。真实宿主的插件发现、英文语义路由以及游戏内唤醒均未验证。

## 复现

见[运行说明](../../docs/decision.md)与 [NVIDIA 插件协议](https://github.com/NVIDIA/G-Assist/blob/main/plugins/sdk/python/PROTOCOL_V2.md)。插件 V2 使用带长度前缀的消息，MCP 标准输入输出使用独立子进程。不要把其中一个入口直接当成另一个入口。
