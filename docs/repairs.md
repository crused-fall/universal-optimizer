# P1 至 P4 修复与验收

2026 年 12 月 14 日，基线 `bef1d6b`。编号沿用本地 70 项审查清单。修复在现有 CLI、采集器和回放模块内完成，未引入运行依赖。

## 采集与权限

在项目目录运行。第一条打开面板，第二条使用普通权限分轮测提交帧率。需要显示帧和帧类型时单独运行第三条。将示例进程名换成实际渲染进程或其 PID。

```powershell
.\bin\uo.cmd monitor
.\bin\uo.cmd record Demo.exe --seconds 35 --rounds 2 --scene gameplay
.\bin\uo.cmd record Demo.exe --track-display --seconds 35 --rounds 2 --scene gameplay
```

- 面板默认普通权限。遇到 ETW 启动错误时，先检查会话占用、权限和版本。勾选“单次 UAC”只影响下一次启动的固定版本 PresentMon。提前停止只针对本轮随机会话，以普通权限请求并检查退出结果。无法停止时可重试或等待到时退出。关闭面板时采集器仍有计时限制。
- [Windows ETW 说明](https://learn.microsoft.com/en-us/windows/win32/etw/controlling-event-tracing-sessions)列出可管理会话的账户和组。本机性能日志用户组在当前令牌中已生效。项目未更改 UAC、账户、注册表、服务或计划任务。CapFrameX 仅连接已有实例，便携版冷启动仍可能要求 UAC。
- 分轮采集默认使用 `timed_submitted`。NVML 负载独立采集。显示目标自动要求完整模式 `timed`。对照实验和限帧验证要求模式一致。显示跟踪有部分显示间隔缺失时保留数值，暂停严格判定。缺少显示数据时不推算显示帧率，不从倍率折算基础帧率。
- [设置](settings.md)和[图形](graphics.md)方案的 `plan_sha256` 用于复核内容，`fingerprint` 是只可消费一次的 10 分钟票据。操作者仍需明确授权。过期或更改方案后重新检查。证据文件保留在本地，摘要能发现不一致，无法鉴别同时重写原件和全部凭据的本机写入者。

## 本机测量

Windows x64、普通权限、隐藏 D3D11 测试窗口，程序用高精度计时器独立记录每次提交。先用原默认完整跟踪跑两轮，每轮 6 秒，截取中间 4 秒。程序自计约 60 FPS，采集值为 49.2 和 49.0 FPS。随后同进程顺序运行四种配置，再反序复测，每轮 5 秒，比较中间 3 秒。各轮程序自计为 60.00 至 60.01 FPS。

| PresentMon 2.6.1 选项 | 正序提交 FPS | 反序提交 FPS |
|---|---:|---:|
| 保留显示和帧类型，关闭逐帧 GPU 跟踪 | 55.33 | 53.99 |
| 关闭显示、逐帧 GPU 和帧类型跟踪 | 60.01 | 60.00 |
| 保留显示，关闭逐帧 GPU 和帧类型跟踪 | 54.27 | 51.34 |
| 保留显示、逐帧 GPU 和帧类型跟踪 | 53.93 | 56.00 |

新默认模式经正式采集和 MCP 结果读取，两轮各 6 秒均为 60.0 FPS。另两轮面板后端提前停止耗时从启动算起分别为 2.38 秒和 2.42 秒，均早于 10 秒上限，未提权。隐藏窗口的合成与显示行为可能影响这些结果，尚无法确定事件缺失的底层原因。此结果不能用于校正游戏 FPS 或判断之前游戏记录普遍少报。

## 修复对照

| 编号 | 检查和处理 |
|---|---|
| P1 01、02 | 独占发布后记录文件身份及摘要，限帧写入成功后记录提交凭据。失败时保留同内容的外部文件或设置，归属不明标记冲突。 |
| P1 03、04 | 目录身份一致时，更新后可清理本次新增文件。阻止旧 SR 写回新构建。恢复记录已保存但标记未清除时重新核对槽位。 |
| P1 05、06 | 验证窗口两端、跨界间隔、样本量和累计间隔的双向偏差。显示间隔允许端点延迟变化，无可比时钟时降级。 |
| P1 07、08 | 采集时和回放时共用来源核验与收益规则。发生换链时不判收益。基线逐项列出达标、未达标和未知，延迟缺证时不宣告全部完成。 |
| P1 09 | 从原始 CSV 或 JSON 重新生成规范化摘要并核对，复算指标。保留设置和学习记录也经过核验。 |
| P1 10、11 | 修改进程前检查唯一匹配、创建时间和全部参数。组合操作中途失败时，仅回退仍匹配本次写入的字段，报告残留冲突。 |
| P2 12、13 | INI 冲突时保留玩家修改，允许经单独授权移除可证明归属的代理。临时文件独占创建并在写入、刷新失败时清理。 |
| P2 14、15 | 设置与图形操作绑定单次票据。明确关闭的游戏限帧器不阻塞驱动试验，未知配置仍拒绝。 |
| P2 16、17 | 限帧验证只采纳同条件观测。核对原始及规范化摘要、版本、实际时长、未来时间、进程身份。 |
| P2 18、19、20 | 重算 GPU 采样平均值并检查覆盖、设备与间隙。传统 CSV 导入拒绝混合进程，报告所选链和排除量。GPU 忙碌率要求至少 30 个有效配对且覆盖 80%。 |
| P2 21、22、23 | 未报告交换链时限制结论。中断后清理自有采集器，CapFrameX 查询状态并提示残留。按请求、回执、完成和帧跨度估计首帧范围，误差大时禁用负载建议。 |
| P2 24、25、26 | 检查帧帽矛盾和调整方向，绑定基线、场景、模式与模板。采集时固定计划摘要，拒绝改动后的严格回放，独立复算另行标记。 |
| P2 27、28、29 | 已确认失败与未知项并列报告。详细画质证据核对两张截图摘要、相似度与轮次。A/A 噪声按高低值之比计算，与顺序无关。 |
| P2 30、31、32 | B 轮结束后询问动态画质、延迟及其来源。OptiScaler 成功调用须覆盖各采集窗口，历史持续调用与实机核验分开。 |
| P2 33、34、35 | MCP 区分保存摘要、只读回放、失败记录和未运行模板。面板按最近一秒选活动链，持续有数据时也检查停止请求，处理辅助程序非零退出和超时。 |
| P2 36、37 | wheel 包含只读索引、演示数据和插件脚本，已安装版本以启动目录作可写工作区。CI 配置 Windows、Ubuntu、锁文件、全组帮助、已安装 wheel 回放检查。 |

## 0.2.0 后续修复

| 编号 | 验收要点 |
|---|---|
| P3 38–41 | CSV 表头按列解析，兼容引号、空白和前导行。空文件与非有限统计拒绝写入。新增严格退出模式，进程退出保留阶段结果。 |
| P3 42–45 | 资源变化只显示方向，来源或场景不一致会提示。P99 使用最近秩，旧记录按旧索引核验。3% 属于噪声，空场景不用于判定。 |
| P3 46–49 | 公共与私有案例使用相同的环境匹配等级，旧案例缺项标为部分匹配。系列预检查目标和策略，MCP 报告脱敏失败原因并可初始化空工作区。 |
| P3 50–52 | 恢复清单分类型，图形结果保留冲突与核验摘要。未知场景、混合条件不能证明稳定性。日志逐次记录初始化配置、分辨率及调用数，矛盾设置标为未知。 |
| P3 53–57 | 面板为消息记录到达时间，队列最多 128 条，每次刷新按 64 条或约 12 毫秒分批。系统负载超 2 秒清空。CapFrameX 先查协议和应用版本。状态拒绝重复键或非有限数，丢失工作副本仍报告待恢复。 |
| P3 58–60 | 源码和可执行文件并存时同时展示线索，扫描截断、目录不可读或冲突时限制操作。发现超分库仅说明存在。 |
| P3 61–64 | 区分第三方许可。技能及帮助明确 CPU、帧时间、CSV 和定时采集入口，结果位于 runs。副本试验预估空间，清理先预览。 |
| P4 65–70 | CPU 列表采用完整语法匹配，能力区分可请求和可计算的指标。CI 检查未使用导入与变量。插件及 Python 版本、仓库入口、[数据格式](experiment.md)和帮助恢复提醒保持一致。 |

[新增回归用例](../tests/test_followup.py)与原用例都使用工作区临时文件或模拟接口。CapFrameX 本轮核过便携版文件版本及历史 MCP 初始化记录，拦截路径使用模拟响应，尚未重新启动管理员实例验证 Windows 端口归属查询。

- 统计口径按 [NumPy 百分位定义](https://numpy.org/doc/stable/reference/generated/numpy.percentile.html)中经验分布的逆函数选取最近秩，使用整数索引计算。读取表头采用 [Python CSV 标准库](https://docs.python.org/3/library/csv.html)。
- CI 单独使用 MIT 许可的 [Ruff 上游](https://api.github.com/repos/astral-sh/ruff) 0.17.7。2026 年 12 月 14 日该仓库有 51,962 Star、2,850 Fork，当日有推送。[近五个 Release](https://api.github.com/repos/astral-sh/ruff/releases?per_page=5)的 Windows x64 MSVC ZIP 合计 205,436 次下载。此数不含其他平台与 PyPI，不能折算为用户数。[规则选择反馈](https://github.com/astral-sh/ruff/issues/29849)有贡献者跟进，未取得本工具链上的独立准确率数据。本地仅运行 [F401](https://docs.astral.sh/ruff/rules/unused-import/) 和 F841，不自动更改源码，不增加应用运行依赖。

## 复用依据

以下均为上游，统计于 2026 年 12 月 14 日。Star 和 Fork 来自仓库 API，附件量为最近 5 个 GitHub Release 中扩展名为 exe、zip、msi、7z 的附件 download_count 之和，含更新及重复下载。不能据此估算独立用户或认定安全性。社区样本不足以代表整体口碑。

| 上游 | Star / Fork、最近推送和附件量 | 维护反馈、许可和取舍 |
|---|---|---|
| [PresentMon](https://api.github.com/repos/GameTechDev/PresentMon) | 2,750 / 214，12 月 11 日，[12 个附件共 409,670 次](https://api.github.com/repos/GameTechDev/PresentMon/releases?per_page=5) | MIT。沿用固定摘要的 [2.6.1 控制台](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md)。[用户报告 #758](https://github.com/GameTechDev/PresentMon/issues/758)涉及 D3D12 换链后停写，后续称主分支有改善，未见稳定版修复确认。与本机隐藏 D3D11 窗口情形有别。 |
| [CapFrameX](https://api.github.com/repos/CXWorld/CapFrameX) | 1,441 / 62，12 月 13 日，[10 个附件共 60,402 次](https://api.github.com/repos/CXWorld/CapFrameX/releases?per_page=5) | [启动失败 #489](https://github.com/CXWorld/CapFrameX/issues/489)有协作者追问日志。仓库许可未由 API 识别为单一 SPDX，依赖另计。沿用 1.9.2.4 接口，不随包分发。[上游停止接口](https://github.com/CXWorld/CapFrameX/blob/v1.9.2/source/CapFrameX.Mcp/Tools/CaptureLifecycleTools.cs)无独立会话 ID，避免误停他人采集。 |
| [psutil](https://api.github.com/repos/giampaolo/psutil) | 11,358 / 1,547，12 月 13 日，[缺少可比附件量](https://api.github.com/repos/giampaolo/psutil/releases?per_page=5) | BSD-3-Clause。复用已锁定 7.2.2 的[进程 API](https://psutil.readthedocs.io/en/latest/)。[类型支持讨论 #3114](https://github.com/giampaolo/psutil/issues/3114)不足以评价进程回滚可靠性。未取得相关独立测评或维护者保证，组合回退用模拟进程验证。 |

本机历史复核涉及 9 份 PresentMon、2 份 CapFrameX 已完成观测，共 18 轮，原件重新生成的 CSV 和指标均与原记录一致。另有 1 份失败观测、18 份变更记录、6 份独立实验、1 份画质评审和 1 份待运行模板，共 38 份可经 MCP 查询。实机图形、游戏设置、驱动写入与管理员模式均未在本轮重测，相关回归使用临时副本和模拟接口。

## 验证入口

```powershell
.\bin\test.cmd --tb=short
.\bin\uo.cmd decision library
.\bin\uo.cmd record --help
.\bin\uo.cmd graphics restore --help
```

[回归用例](../tests/test_regressions.py)和[六轮采集测试](../tests/test_record.py)覆盖上述关键失败路径。Windows 本机另在空白工作目录验证安装包的 13 组命令帮助、索引、演示和只读插件模拟器。插件未安装到系统，GitHub Actions 与 Ubuntu 结果需在推送后核实。
