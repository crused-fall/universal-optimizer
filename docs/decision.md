# 从实测记录到下一轮测试

当前范围是 Windows 工作区。已具备基线重算、兼容查询、单变量复测计划、画质证据和本地 MCP。MCP 的设置写入仍限定[第三阶段验证过的两项限帧](settings.md)。[第六阶段的图形实验](graphics.md)仅开放只读查询，部署和恢复由本地 CLI 处理。升级时用 `bin\setup.cmd` 同步 [uv.lock](../uv.lock)，不需要系统 Python。

## 1. 决策与兼容证据

```powershell
.\bin\uo.cmd decision library
.\bin\uo.cmd decision library --game helldivers2.exe --build 27243501 --driver 621.47 --hardware "RTX 4070 Laptop" --scope mission
.\bin\uo.cmd decision analyze "采集ID" --basis displayed
.\bin\uo.cmd decision plan "采集ID" --fps 60 --min-low 30 --cap 80 --min-gain 5 --max-latency 40
.\bin\uo.cmd decision learn "已恢复试验ID" --observation "实测采集ID"
```

- 采集 ID 来自 [record](record.md) 输出的 `runs/<ID>/observation.json`。只接受工作区 32 位十六进制目录名。分析重新检查源文件和标准化 CSV 的 SHA-256，核算帧间隔，检查进程、时序、重复内容及交换链。机器负载来自原记录的系统遥测。实际渲染帧率缺少可靠帧类型时保持未知。
- [兼容索引](../knowledge/compatibility.json)中的每条记录都链接到知识笔记。按游戏名或 EXE 先选目标，再逐项比较构建、驱动、硬件、场景范围。`exact` 仅匹配该个案的已知维度，`partial` 代表信息不全，`different` 列出冲突字段。实战、菜单和纯采集的证据不能混用。查询参数由调用者确认，不能从文件名推定硬件。
- `learn` 要求已成功核验限帧并恢复。重读原始试验链后在对应工作区目录生成 `finding.json`，重复录入同一结果安全。私有个案在 `local` 单列，保留“收益未知”。不会自动写入公共笔记。
- 缺少重复测量、未标注场景、混合不同条件、主要指标缺失，或目标超过已知帧帽时，返回 `insufficient_evidence`。只有各轮达到 FPS 与低帧目标，且没有未核实的延迟上限时才返回 `goal_met`。`constraints` 区分基线要求和候选对比要求。其他情况下最多给出一项 `candidate`。两轮整卡负载都至少 95% 时优先试渲染比例，1% Low 未达标时可试降低效果质量，其余情况可试阴影。它们是一般性假设，需玩家确认游戏菜单实际提供该项，不能依整卡负载推定瓶颈。
- 候选实验门槛取 3%、各轮最高平均 FPS 相对最低值的差距、用户要求三者的最大值。计划包含预期、代价和停止条件。它不能直接写设置。实战中场景变化较大时应另选可复现路线。
- 准备一个与 [series.json](../tests/data/series.json) 同结构的工作区副本，填入确认过的游戏、场景、画质设置名称和两个具体值。`change.key`、场景、帧帽必须符合基线与建议。只接受可确认的下调方向，生成后变更条件须重新生成。给 `decision plan` 增加 `--series-template runs/my-series.json` 会生成新的 `runs/<ID>/series.json`。再用 `record --series`，由玩家逐轮操作，按 A/A、A/B、B/A 六轮评估。[实验控制器](experiment.md)仍要求两对收益超过门槛，底线未核实就保留未知。没有可信延迟数据时 `--max-latency` 会阻止收益判定。

## 2. 画质

```powershell
.\bin\uo.cmd quality A.png B.png --save
.\bin\uo.cmd quality A.png B.png --same-view --sharpness pass --hud pass --ghosting unknown --flicker unknown --save
```

输入为相对 `runs/` 的本地单帧 PNG/JPEG。每张最多 48 MiB、1200 万像素，按 8 位亮度分析。要求相同分辨率。拒绝重复图、近乎无细节的图、未确认机位或缩略图 SSIM 低于 0.85 的组合。阈值是本项目筛查规则，无法自动确认同机位。只对通过筛查的图报告原分辨率亮度 SSIM 和 Sobel 边缘强度。更高的边缘强度也可能来自噪点或过度锐化。

`--same-view` 由玩家确认场景、机位与曝光。四项观察可填 pass、fail、unknown，拖影和闪烁必须来自运动观察。任一项失败即为 fail，四项均有玩家通过证据才可 pass。静态截图单独只能得到 unknown。保存结果含哈希，无图片内容。非演示详细评审用 `--round-id <B轮ID>` 记录对应轮次，需两张不同的图片摘要和相似度指标。将一对结果放入对应离线 B 轮的 `evidence.quality_review` 时，实验控制器重新判定，未知结果不能被普通 pass 标记覆盖。未附详细检查时仍兼容先前玩家反馈格式。

## 3. MCP 与权限

MCP 客户端可直接启动工作区 `.venv\Scripts\python.exe`，参数数组为 `["-I","-B","-m","uo","serve"]`，工作目录为仓库根目录，设置 `UM_HOME` 为工作区 `.local\um` 的绝对路径，TEMP 和 TMP 指向 `.local\tmp`。Windows 用户也可让可信本地客户端按固定参数调用 `bin\uo.cmd serve` 以继承项目隔离环境。仅使用 stdio，标准输出保留给协议，无端口或系统服务。没有修改用户 MCP 配置。通用客户端请只使用默认入口。

| 接口 | 用法 |
|---|---|
| uo_discover_game | 可选 game，只查询索引游戏及运行进程，未运行不代表未安装 |
| uo_get_capabilities | game，返回实现范围。写入前另做实时预检 |
| uo_query_compatibility | 可选 game、build、driver、hardware、scope |
| uo_analyze_performance | record_id，可选 basis 为 submitted、displayed、rendered |
| uo_create_plan | record_id、fps，可选 min_low、min_gain_pct、require_quality、max_latency_ms、cap 和兼容维度 |
| uo_run_experiment | record_id 用已记录的 series 目录 ID 或 demo。默认离线重算。action 为 verify 时另传 baseline 和 observation，需单次授权 |
| uo_get_results | record_id，支持采集、画质、已有试验和配对结果 |
| uo_graphics_catalog | 查询图形资源的 SHA-256 校验结果、支持的构建与方案、待恢复状态 |
| uo_recovery_status | 查询限帧与图形试验，图形状态见 graphics |
| uo_capture | pid、seconds、scene，普通权限 PresentMon 定时两轮 |
| uo_apply_limit | scope、fps，仅调用既有 HELLDIVERS 2 限帧适配器 |
| uo_commit_changes | trial、baseline、observation，明确保留已实测的单项上限，无 Git 操作 |
| uo_restore | trial，仅限帧试验。退出游戏后核对当前值并恢复，冲突时停止 |

只有本地操作者能在**已获明确授权**后通过启动参数发放一个单次权限。服务启动后 600 秒内有效，一旦使用就失效。模型不能在会话中给自己发权限。文件锁只防止本工作区内的并发操作。工作区必须可信，外部程序不得并发修改设置。

| `serve` 的可选启动参数 | 授权范围 |
|---|---|
| `--allow-capture PID SECONDS SCENE` | 绑定进程创建时间，12–300 秒每轮 |
| `--allow-apply SCOPE FPS FINGERPRINT` | 使用 `settings inspect` 的十分钟单次票据 `fingerprint`，游戏须关闭 |
| `--allow-verify TRIAL BASELINE OBSERVATION` | 复算两组证据并写入该试验验证记录 |
| `--allow-restore TRIAL` | 仅还原指定试验，CLI 也可用 `settings restore` 恢复 |
| `--allow-keep TRIAL BASELINE OBSERVATION` | 仅在用户选择长期保留该帧帽后使用，要求退出游戏并重新核验通过，记录 retention.json，保留原快照和撤销能力 |

退出 MCP 会话不会撤销游戏运行期间的临时设置。临时授权到期、实验取消、验证失败或中断后，先退出游戏再按[恢复说明](settings.md)还原。保留只代表玩家选择了已验证的限制值，不构成优化收益结论。不能自动保留普通画质建议。

## 4. G-Assist 互操作

```powershell
.\bin\uo.cmd gassist probe
.\bin\uo.cmd gassist prepare-sdk
.\bin\uo.cmd gassist plugin-test "采集ID"
```

1. 官方后端探测只允许本机已核对签名和 SHA-256 的 rise_mcp.exe。客户端用 stdio 枚举工具，只调用 `gassist_query_feature_status` 查询限帧与 DLSS。它不能指定目标游戏，回答不参与逐游戏生效判定。二进制更新后必须先检查新版发布者、摘要和接口再更新允许值。
2. `prepare-sdk` 只下载[固定提交](https://github.com/NVIDIA/G-Assist/tree/2f8b3b623b7cafe8e6e65ba76d0a544f1cb32add/plugins/sdk/python)的 5 个 Python 文件和 SDK 许可，按 Git blob ID 校验后存入 `.local/tools`。插件每次启动先复核。SDK 日志在工作区临时目录。
3. 本地测试模拟宿主的 V2 帧，发送 initialize、ping、execute 和 shutdown。[只读插件](../integrations/gassist/plugin.py)通过 NVIDIA SDK 的 MCP 客户端启动默认只读 UO 服务，按 ID 读取提交 FPS 和 1% Low，测试程序与本地复算对照。此路径限工作区使用，未安装进系统，未验证英文指令理解、游戏内唤醒或真实插件宿主发现。

## 5. 项目选择和验证依据

2026-12-14 查询上游 GitHub 仓库、最近推送和 Releases，PyPI Stats 的 last_month 为查询时的滚动月下载数。下表的 Star / Fork、下载次数包含自动化和重复请求，均不能换算为用户人数。没有合并分支数字。未发现所选 MCP 和 scikit-image 版本在此次 PyPI 版本元数据中列有漏洞，未做完整依赖安全审计。

| 选型 | 使用规模、维护和社区反馈 | 取舍 |
|---|---|---|
| [MCP 官方 Python SDK](https://api.github.com/repos/modelcontextprotocol/python-sdk) | 25,151 / 4,243，12 月 12 日推送。[73 个 Release 无附件](https://api.github.com/repos/modelcontextprotocol/python-sdk/releases?per_page=100)，[PyPI 月下载](https://pypistats.org/api/packages/mcp/recent) 371,214,039。[Windows 环境传递 #3335](https://github.com/modelcontextprotocol/python-sdk/issues/3335)有独立复现，[stdio 关闭 #1933](https://github.com/modelcontextprotocol/python-sdk/issues/1933)也已关闭，仅据评论无法确认所有版本修复 | MIT，使用 [2.3.0](https://pypi.org/project/mcp/2.3.0/) 的 MCPServer 与 Client，避免自写协议服务。只启用 stdio，测试默认拒绝写操作、进程退出和兼容握手 |
| [scikit-image](https://api.github.com/repos/scikit-image/scikit-image) | 6,655 / 2,484，12 月 4 日推送。[44 个 Release 无附件](https://api.github.com/repos/scikit-image/scikit-image/releases?per_page=100)，[PyPI 月下载](https://pypistats.org/api/packages/scikit-image/recent) 34,412,680。[SSIM 批次维度 #6388](https://github.com/scikit-image/scikit-image/issues/6388) 有成员解释和用户反馈。缺乏针对本游戏与动态 DLSS 观感的独立准确率测试 | [BSD 为主的许可](https://scikit-image.org/docs/stable/license.html)，当前工作区采用稳定版 0.26.0。采用[官方 SSIM](https://scikit-image.org/docs/stable/api/skimage.metrics.html#skimage.metrics.structural_similarity)，逐张亮度分析，显式指定 data_range，保留玩家判断。Python 3.10 由锁文件选择 0.25.2，未在本机复测 |
| [NVIDIA G-Assist](https://api.github.com/repos/NVIDIA/G-Assist) | 255 / 44，9 月 30 日推送，[无独立 Release](https://api.github.com/repos/NVIDIA/G-Assist/releases)，官方产品装机量未知。[低代码文档问题 #4](https://github.com/NVIDIA/G-Assist/issues/4) 由用户自行找到解决办法，未见维护者响应。[独立早期体验](https://www.pcgamer.com/software/ai/i-tested-nvidias-ai-gaming-assistant-it-advised-me-to-update-to-old-drivers-and-told-me-i-wasnt-playing-a-game-but-maybe-i-shouldve-expected-that-from-version-0-1/)记录游戏识别失误，不能外推当前版本 | [插件 SDK 为 Apache-2.0](https://github.com/NVIDIA/G-Assist/blob/main/plugins/sdk/LICENSE)，随驱动程序另受厂商许可。采用[官方 V2 协议](https://github.com/NVIDIA/G-Assist/blob/main/plugins/sdk/python/PROTOCOL_V2.md)与[官方后端](https://github.com/NVIDIA/skills/blob/main/skills/g-assist-mcp-skill/SKILL.md)，分别验证，不把插件模拟器视作游戏内实测 |

本地验收采用 `bin\test.cmd`。自动化测试用合成帧流、临时文件、内存驱动和真实 MCP stdio 子进程，不需要 GPU 或本机私有录制。官方后端和 NVIDIA 插件测试按上节在装有对应组件的机器上单独执行。
