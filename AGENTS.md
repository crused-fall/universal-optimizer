# universal-optimizer

## 项目最高优先级准则（两条同等重要）

1. **优先使用项目工作区，工作区外的修改经用户同意后可长期保留。** 为加快测试和部署，可以选择在工作区外安装工具、配置依赖或修改游戏和系统设置。事先说明涉及的位置、影响、保留期限和回退方式，征得用户同意后按授权范围执行。已有明确授权的同一范围无需重复询问。仅获临时授权的修改在测试后恢复并核验，转为长期保留前另行征得同意。
2. **基于原项目持续修改，优先复用成熟方案。** 在 [GameRipper665/universal-optimizer](https://github.com/GameRipper665/universal-optimizer/) 的既有代码和 Git 历史上增量开发，保留上游来源。任何大改动前必须先搜索相关的成熟、稳定、安全的已有项目，核实维护状态、安全性、许可证和兼容性，记录比较结果、来源及取舍，优先复用并尽量避免重复造轮子。
   - 每次搜索或评估候选项目时，都要同时调查**社区口碑与使用规模**。区分作者宣传、独立实测和用户反馈，核对常见问题及维护者响应。结合发布包下载量、活跃度、Star、Fork 等公开数据判断规模，注明来源、统计日期、口径和不确定性。分别评估上游与分支，不把下载次数或 Star 当作用户数，也不把热度当作安全或稳定性的证明。证据不足时明确说明。

## 回答要求

- 简短回答，直接说明结论和必要依据，不使用防御性说辞。
- 仅在提出方案、做出判断或给出建议时，在回答末尾用一句话反驳自己，指出最有力的反例、相反证据或可能改变结论的条件。简单的事实性回答无需反驳。

## Workspace setup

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
  - `compare`: before/after table, changes up to and including 3% marked as noise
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
