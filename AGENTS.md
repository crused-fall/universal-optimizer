# universal-optimizer

## 项目最高优先级准则（两条同等重要）

1. **环境全部封装在本项目工作区内。** 运行时、工具、依赖、虚拟环境、缓存、临时文件、测试数据和项目配置均放在仓库内。禁止默认全局安装、修改用户或系统 PATH、注册全局插件或写入工作区外的环境目录。如有任何部分无法实际封装，先停下相关步骤，说明原因、影响范围、可选方案和回退方式，等用户选择后再继续。不得自行退回系统环境。
2. **基于原项目持续修改，优先复用成熟方案。** 在 [GameRipper665/universal-optimizer](https://github.com/GameRipper665/universal-optimizer/) 的既有代码和 Git 历史上增量开发，保留上游来源。任何大改动前必须先搜索相关的成熟、稳定、安全的已有项目，核实维护状态、安全性、许可证和兼容性，记录比较结果、来源及取舍，优先复用并尽量避免重复造轮子。

Use the local launchers in [INSTALL.md](INSTALL.md) for all command examples below and in skills.
These rules take precedence over any conflicting setup advice in the upstream guides.

A game-optimization toolkit for AI coding agents (Claude Code, Codex, Grok Build, Antigravity, Cursor, Copilot,
OpenCode and anything that reads `AGENTS.md`). When someone opens an agent here, they almost always want a game
to **run faster or smoother**, measured: a game they play (PC, emulated, console/mobile/cloud settings) or a game they
develop (its source or scripts, in any engine or language, Roblox included). It is a companion to
[universal-modder](https://github.com/rehan-remade/universal-modder): `uo` depends on it for engine detection,
backups and window control, and code-level fixes use its modding routes.

## Start here
0. **If the user just sent you this repo to install it**, follow `INSTALL.md` and stop there.
1. **Pick the skill:** the user has the game's source or scripts → `skills/optimize-game-code/SKILL.md`;
   otherwise → `skills/optimize-any-game/SKILL.md`. `uo plan <name or folder>` tells you which.
2. **Follow its loop:** intake → recon (`uo plan`) → lab
   (backups) → baseline (`uo bench` twice) → find the bottleneck → change one thing, measure, keep or revert →
   verify → report.
3. **Search prior art first:** `knowledge/notes`, `um kb search "<game>"`, PCGamingWiki, community fixes.
4. **At the end, share what you learned** as a note in `knowledge/notes` (from `knowledge/TEMPLATE.md`),
   and open a PR only once your human agrees.

## Tools
- **`bin/uo`** (Python CLI, `bin\uo.cmd` on Windows). Use its workspace path directly. Every
  group has `--help`:
  - `plan`: engine, graphics APIs, 32-bit/LAA, shipped upscalers, installed wrappers, anti-cheat, emulators,
    CPU → levers; for a source folder, the project kind, languages and code guide; `uo plan roblox` for the
    Roblox client
  - `bench`: frame times via an explicit, verified PresentMon or existing CSV, 1%/0.1% lows, stutters, GPU-vs-CPU bound,
    CPU, busiest thread, memory → JSON; `--from-csv` loads PresentMon/CapFrameX/MangoHud captures
  - `compare`: before/after table, changes under 3% marked as noise
  - `proc`: priority and CPU affinity of a running game
- **`bin/um`** runs universal-modder's CLI from the same environment (`um backup`, `um win`, `um kb`, `um scan`).

## Rules (full list in the skill's Hard rules)
- Online games with anti-cheat: in-game settings, official launch options, documented config, driver/OS
  settings only. No wrappers, injection or patched files. Never bypass anti-cheat or DRM.
- Back up every file before changing or adding it (`um backup`), and log the restore path in `OPTLOG.md`.
- One change at a time, measured twice; revert anything that doesn't beat noise.
- No placebo tweaks (RAM cleaners, working-set trimming, registry packs). No hardware tuning unless asked.
- Ask before installing into the game folder, editing the registry/driver profiles, or changing a running
  game's priority/affinity.

## Working on the toolkit itself
- Python 3.10+, deps `psutil` and `universal-modder`. One module per CLI group in `uo/`, each with
  `register(sub)` and a docstring that doubles as `--help`.
- Tests on Windows: `bin\test.cmd` after workspace setup.
- Knowledge notes in `knowledge/notes/*.md` need the frontmatter in `knowledge/TEMPLATE.md` (a test checks it).
- Skills live in `skills/` and are copied to `.agents/skills` and `.claude/skills`; a test fails while the
  copies differ.
- Playbooks follow `skills/optimize-any-game/references/engines/_FORMAT.md`: verified claims with links,
  trade-offs, no placebo.
