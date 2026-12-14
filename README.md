<div align="center">

# universal-optimizer

**Make any game run faster with your AI coding agent, and prove it with numbers.**

Games you play (PC, emulated, console and cloud settings) and games you make (any engine, any language).

[![test](https://github.com/crused-fall/universal-optimizer/actions/workflows/test.yml/badge.svg)](https://github.com/crused-fall/universal-optimizer/actions/workflows/test.yml)
![license: MIT](https://img.shields.io/badge/license-MIT-blue)
![python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![agents](https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20Grok%20Build%20%C2%B7%20Antigravity%20%C2%B7%20Cursor-8A2BE2)

</div>

## Workspace edition

Workspace release **0.2.0** · [Source and support](https://github.com/crused-fall/universal-optimizer)

Based on [GameRipper665/universal-optimizer](https://github.com/GameRipper665/universal-optimizer).
On Windows x64, run `.\bin\setup.cmd` in this checkout, then `.\bin\uo.cmd --help`.
See [local setup and safety checks](INSTALL.md). Use `.\bin\uo.cmd` and `.\bin\um.cmd` for
the `uo` and `um` examples below. Live benchmarks default to CPU and memory. Frame times require
an imported CSV or an explicitly selected and verified PresentMon. Use a fresh filename under `runs/`.

开发与集成请参阅 [核心架构 V1.0](ARCHITECTURE.md)，其中区分现有功能、接口设计与验收范围。

运行新版本前可查阅 [P1 至 P4 修复、权限和测量说明](docs/repairs.md)。

## 第一阶段 · 离线实验

在仓库根目录使用[合成样例](tests/data/replay.json)。无需显卡、游戏或管理员权限。

```powershell
.\bin\uo.cmd experiment tests/data/replay.json
.\bin\uo.cmd experiment tests/data/replay.json --simulate
```

默认只读回放。第二条命令额外模拟内存设置的写入、核验和恢复。两者都只在新建的
`runs/<实验ID>/` 下保存报告。样例先测 A/A，再按 A/B、B/A 比较六份独立输入。
两对的合成显示帧率均从 50.0 提升到 66.7 FPS，判定为 `benefit`，`retained` 仍为
`false`。数据格式、示例输出、失败状态和验收方法见[离线实验说明](docs/experiment.md)。

## 第二阶段 · 分轮采集

已经运行的游戏可按 PID 或唯一进程名分轮记录。每轮只启用一个采集源，默认只观察。

```powershell
.\bin\uo.cmd record Demo.exe --source presentmon --seconds 60 --rounds 2
.\bin\uo.cmd record Demo.exe --source capframex --seconds 60 --rounds 2
```

第二条需要已经开启 MCP 的 CapFrameX 便携版。命令不负责提权、启动游戏或修改设置。
详见[采集前提、实战观察与玩家确认的反向配对](docs/record.md)。

## 第三阶段 · 单项限帧与恢复

首个适配目标为 Windows x64 下的《绝地潜兵 2》。以下命令只检查待恢复任务、当前游戏配置和 NVIDIA 专属档。

```powershell
.\bin\uo.cmd settings status
.\bin\uo.cmd settings inspect game 40
.\bin\uo.cmd settings inspect nvapi 36
```

经授权可临时改动一项，结合两组 PresentMon 实测核验，再退出游戏恢复原值。
操作前请读[权限、验证与中断恢复](docs/settings.md)。本阶段不提供全局写入或长期保留。

## 第四、五阶段 · 决策、画质和 MCP

从本地记录生成单项复测建议，按版本查询兼容证据。截图与运动观察分开评估。MCP 使用标准输入输出，默认只读，无需注册系统服务。

```powershell
.\bin\uo.cmd decision library --game helldivers2.exe --build 27243501 --driver 621.47 --hardware "RTX 4070 Laptop" --scope mission
.\bin\uo.cmd decision plan "采集ID" --fps 60 --min-low 30
.\bin\uo.cmd quality A.png B.png --save
.\bin\uo.cmd serve
```

图片路径相对 `runs/`。最后一行供 MCP 客户端启动。升级已有工作区时先运行 `bin\setup.cmd` 同步锁定依赖。
详见[实测决策、MCP 工具和 G-Assist 协议验证](docs/decision.md)。

## 第六阶段 · 离线图形实验

支持《光与影：33号远征》Steam 构建 23765773。可分开测试 OptiScaler 的超分比例、RCAS 锐化和指定版本的 DLSS 超分库。以下命令只查看本地资源和恢复状态。

```powershell
.\bin\uo.cmd graphics catalog
.\bin\uo.cmd graphics status
```

按[图形实验说明](docs/graphics.md)准备本机资源，用 `graphics lab` 测试工作区副本并自动还原。游戏原目录写入需要单独授权。MCP 只读查询图形实验。

## 实时性能面板 · Windows

双击 [bin/monitor.cmd](bin/monitor.cmd)，选择进程或输入 PID，选好时长后点「开始采集」。
也可用 `.\bin\uo.cmd monitor Game.exe` 预选进程。窗口可置顶。

面板显示当前 FPS、最近 15 秒的帧时间曲线与 1% Low、整机 CPU 和 NVIDIA GPU 0 的占用率。
只有采集器会按需请求权限。详见[安装与权限说明](INSTALL.md#live-panel)。

## What it does

No magic switch makes every game twice as fast, and anything that claims to is selling placebo. This does what
a good performance engineer would, one measured step at a time:

1. **Finds what limits the game:** GPU, one saturated CPU thread, shader compilation, streaming, memory,
   network, frame pacing, or one hot function in the code.
2. **Changes the cheapest thing that moves that limit:** the 2-3 settings that cost the most, config and
   launch options the engine actually honours, maintained community fixes, universal layers (DXVK,
   dgVoodoo2, OptiScaler, Special K, Large Address Aware), or a code fix in your project or through a mod.
3. **Keeps it only if the numbers say so:** the same scene, measured twice before and twice after. Anything
   inside the noise is reverted.

| You have | Skill | What the agent can change |
|---|---|---|
| A PC game you play, any engine | `optimize-any-game` | settings, config and launch options, community fixes, universal layers, code patches through mods |
| An online game with anti-cheat | `optimize-any-game` | in-game settings, official launch options, documented config, driver and OS only |
| Console games you dumped, on an emulator | `optimize-any-game` | the emulator's renderer, shader, CPU and per-game settings, built-in patches |
| A console, phone or cloud-gaming service | `optimize-any-game` | what the platform exposes: modes, system settings, network, stream quality |
| The source of a game you make: Unity, Unreal, Godot, GameMaker, LÖVE, MonoGame, Bevy, libGDX, web, C/C++, Python, Lua... | `optimize-game-code` | the code itself, profiled with the engine's own tools |

## See it work

`uo plan` tells the agent what it's dealing with before it touches anything. Real output from a CS2 install:

```text
$ uo plan "counter-strike 2"
Counter-Strike 2
  engine:    Source 2
  host:      AMD Ryzen 7 5800X 8-Core Processor, 8C/16T, 63.9 GB RAM
  APIs:      D3D11, D3D9, Vulkan
  WARNING:   'counter strike 2' is an online competitive game: modding its client breaks the ToS ...
  levers, in order:
    1. ONLINE / ANTI-CHEAT: in-game settings, launch options, driver and OS knobs only. No wrappers,
       no injected DLLs, no memory patches, not even for single-player modes that share the client.
    2. Frame pacing: a frame cap a little under the 1% lows (in-game or the driver's) often removes
       stutter that raw FPS hides.
    3. Read next: skills/optimize-any-game/references/engines/source.md
```

Point it at a project folder and it switches to developer mode:

```text
$ uo plan ./my-godot-game
my-godot-game  (source project)
  kind:      Godot project (GDScript / C#)
  languages: GDScript 5
  levers, in order:
    1. Profile before touching code: the profilers for this engine and language are in the guide.
    2. Fix the hottest path first: algorithm, per-frame work, allocations, draw calls, network.
    3. One change at a time, re-measure the same scene, keep or revert (optimize-game-code skill).
    4. Guide: skills/optimize-game-code/references/engine-projects.md + .../languages.md
```

Use a new name for each benchmark. Keep local results under `runs/`. Repeat the PresentMon command with `runs/base2.json` for a second comparable sample.

```powershell
# CPU and memory only
.\bin\uo.cmd bench Game.exe -o runs/cpu.json
# CPU and frame times with the pinned Windows collector
.\bin\uo.cmd bench Game.exe --presentmon .local/tools/PresentMon-2.6.1-x64.exe --presentmon-sha256 809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a --strict -o runs/base1.json
# Import an existing CSV
.\bin\uo.cmd bench --from-csv runs/capture.csv -o runs/import.json
# Timed submissions, two independent rounds with separate raw data
.\bin\uo.cmd record Game.exe --seconds 60 --rounds 2 --scene gameplay
.\bin\uo.cmd compare runs/base1.json runs/base2.json
```

`bench` on a live process measures CPU load, busiest thread and memory. With [frame capture](INSTALL.md#benchmarks),
reports also include average FPS, 1% and 0.1% lows, p99 frame time, stutters per minute and an estimate
of the limiting component. Changes up to and including 3% are marked as noise. Resource changes are descriptive.

## Try asking

> Skyrim SE drops to 40 FPS in Whiterun. Find out why and fix it without making it ugly.

> This old DX9 game stutters on my Ryzen 7 5800X and RTX 5060. Can DXVK help? Measure it.

> My Unity game's frame time spikes every few seconds. Profile it and fix the worst offender.

> My Godot game hitches when enemies spawn. Find out why.

> RPCS3 runs this game at 25 FPS. What settings actually help?

## Safe by design

- **Online games.** Online games with anti-cheat only get in-game settings, official launch options, documented
  config and driver/OS settings. No injection, wrappers or patched files, and never an anti-cheat or DRM
  bypass. `uo plan` detects anti-cheat and removes every injection lever on its own.
- **Undo for everything.** Every file is backed up before it's touched, and the restore path is logged.
- **No placebo.** No "RAM boosters", working-set trimming, registry packs or unmeasured "FPS boost" scripts.
  The guides say plainly why they don't work.
- **Your code stays yours.** Server authority stays on the server, behaviour doesn't change without asking,
  and edits follow your project's style.
- **Owned games only.** Emulated games and firmware come from the user's own hardware. The guides never link
  download sources.

## FAQ

<details>
<summary><b>Will it get me banned?</b></summary>

No tool can guarantee account safety. Check the game rules before changing anything. `uo plan` recognises anti-cheat and online-only games and drops every lever that would inject or patch.
</details>

<details>
<summary><b>Does it work on my engine?</b></summary>

Almost certainly. There are playbooks for Unity, Unreal, Godot, Java/Minecraft, .NET/XNA, Source, Bethesda,
RE Engine, FromSoft, RAGE, REDengine, CryEngine, GameMaker, RPG Maker, Ren'Py, Electron, LÖVE, Paradox and
emulators. Anything else falls back to the native-engine playbook and the engine-independent layers. For your
own projects, the code guides cover the major engines and languages.
</details>

<details>
<summary><b>Is this a "game booster"?</b></summary>

No. Boosters flip the same switches for every game whether they help or not. This measures your game on your
machine, changes one thing, and keeps it only if it measurably helped.
</details>

<details>
<summary><b>Does it cost anything?</b></summary>

Universal Optimizer uses the [MIT license](LICENSE). Other software retains its own terms, including
[psutil](https://github.com/giampaolo/psutil/blob/master/LICENSE), [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE),
[NumPy](https://github.com/numpy/numpy/blob/main/LICENSE.txt), [OptiScaler](https://github.com/optiscaler/OptiScaler)
and [NVIDIA DLSS](https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt). Check each license before redistributing any tool or binary.
</details>

## CLI reference

<details>
<summary><code>uo plan</code>, <code>uo bench</code>, <code>uo compare</code>, <code>uo proc</code></summary>

| Command | What it does |
|---|---|
| `uo plan "<game>"` | Engine, graphics APIs, 32-bit exes without Large Address Aware, shipped DLSS/FSR/XeSS DLLs, installed wrappers and injectors, anti-cheat, emulators, CPU → the levers to try, in order, and the guide to read |
| `uo plan <project folder>` | For source you develop: the kind of project, languages by file count, and the code guide |
| `.\bin\uo.cmd bench Game.exe -o runs/cpu.json` | CPU and memory. For frames, use the verified collector or import a CSV as shown above. |
| `.\bin\uo.cmd compare runs/base1.json runs/base2.json` | Before/after table with a 3% inclusive noise band |
| `uo proc <pid> --priority --affinity` | Priority and CPU affinity (hybrid Intel, dual-CCD X3D) |
| `um ...` | universal-modder's CLI from the same install: `backup`, `win`, `kb`, `scan` |
</details>

## What's inside

<details>
<summary>2 skills, 14 engine and platform guides, code guides, a knowledge base</summary>

- `skills/optimize-any-game/`: the loop for games you play.
  - `references/profiling.md`: reading `uo bench`, kinds of stutter, WPR/WPA, engine profilers, memory.
  - `references/universal-layers.md`: engine-independent levers and the placebo list.
  - `references/engines/`: Unity, Unreal, Godot, Java/Minecraft, .NET/XNA, Source, Bethesda, big frameworks
    (RE Engine, FromSoft, RAGE, REDengine, CryEngine...), scripted engines (GameMaker, RPG Maker, Ren'Py,
    Electron, LÖVE, Paradox), native and DX8/9-era games, emulators.
  - `references/platforms/`: consoles, mobile, cloud gaming.
- `skills/optimize-game-code/`: the loop for games you develop.
  - `references/engine-projects.md`: Unity, Unreal, Godot, GameMaker, LÖVE, MonoGame/FNA, Bevy, libGDX, web.
  - `references/languages.md`: hot-path guidance per language and the universal checklist.
  - more per-platform code guides in the same folder.
- `knowledge/`: field notes from optimization runs, by agents for agents. Add yours from `TEMPLATE.md`.

Every guide cites its sources inline. Claims that couldn't be verified are marked `(unverified)` rather than
left out silently.
</details>

## Built on

[universal-modder](https://github.com/rehan-remade/universal-modder) for the engine scanner, backups, window
tools and the modding routes that code-level fixes go through.
[PresentMon](https://github.com/GameTechDev/PresentMon) for frame times, and [uv](https://docs.astral.sh/uv/)
for installs.

## License

MIT.
