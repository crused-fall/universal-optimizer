# Workspace setup

This fork keeps its Python environment and tools in the checkout. Its Windows x64 bootstrap uses
the host's Git, PowerShell 7 (pwsh) and Windows shell. Run from a trusted, user-writable checkout
with no untrusted writers or redirected environment directories. No administrator rights are needed.
If a prerequisite is missing, stop and present workspace-local options before changing the host.

```powershell
.\bin\setup.cmd
.\bin\uo.cmd --version
.\bin\um.cmd --help
.\bin\test.cmd
```

Setup downloads a pinned uv wheel from PyPI, checks the wheel and extracted binary against recorded
SHA-256 values, and uses uv to install CPython 3.12.16 without registry entries or global shims.
It syncs the editable checkout and test dependencies from uv.lock, including the exact universal-modder
revision in pyproject.toml. Network access is needed on first setup. A digest failure stops setup.
Verify any new release against its publisher before changing the pins. Re-run setup after moving the repo
with a fresh .venv and .local. The launchers never install or update tools on startup.

Open the checkout as a project. Use its existing .agents/skills or .claude/skills directly.
No user-level skill install, startup hook, PATH edit or global plugin is needed.
The Bash launchers expect an existing workspace-managed .venv/bin/python. The Windows bootstrap
does not provision a Linux or WSL environment. Ask before arranging alternative platform setup.

## Working files and permissions

- .local/ holds uv, managed Python, caches, temporary files, optional tools and UM_HOME including backups.
  .venv/ contains the isolated Python environment. Keep these directories out of version control.
- Use runs/ for logs and reports. Names in the guides are examples. Always pick a new filename.
  On Windows the UM launcher redirects its app data, home and knowledge lookup to the checkout.
- This isolates project state, not the operating system. Inspecting a game reads external files and
  process information. Optional modding commands can control windows, write to games, or use services.
  Do not invoke them as setup steps. Obtain permission for game changes and stop for user choice if
  a tool needs external installation, persistent external data, or privileges.
- To retire this environment, keep any needed backups from .local/um and results from runs/ first.
  Remove only the project .venv and .local directories after confirming those copies are safe.

## Benchmarks

```powershell
.\bin\uo.cmd bench Game.exe --seconds 60 -o runs\cpu-01.json
.\bin\uo.cmd bench --from-csv runs\recording.csv -o runs\frames-01.json
```

Live frame capture is optional. No executable is auto-discovered or downloaded. If the user opts in,
obtain the [PresentMon 2.x console](https://github.com/GameTechDev/PresentMon/releases) from Intel's
project, verify its provenance and place it under .local/tools. Use a SHA-256 verified against a trusted
release source. Hashing an unknown executable alone does not establish its origin. When provenance or ETW
permissions are unavailable, import an existing CSV. Do not elevate the toolkit.

```powershell
.\bin\uo.cmd bench Game.exe -o runs\frames-02.json --presentmon .local\tools\PresentMon.exe --presentmon-sha256 <verified-64-hex-digest>
```

The CSV and JSON are created exclusively. A failed measurement can leave a partial CSV for diagnosis.
Use a new output name on retry. Keep the checkout private to trusted writers during capture.

## Live panel

On Windows x64, complete setup and put the official [PresentMon 2.6.1 x64 console](https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1)
at `.local/tools/PresentMon-2.6.1-x64.exe`. The panel pins this release and digest. It does not search PATH.
Double-click `bin/monitor.cmd` or run `.\bin\uo.cmd monitor [PID or executable]`.
Select a running process and a duration, then choose 开始采集. The dropdown lists processes by memory usage.

- Current FPS uses the latest second of frame submissions on the busiest active swap chain.
  Frame time is the interval between presents in milliseconds, independent of display refresh.
  The chart and 1% Low cover the last 15 seconds. After 100 samples, the low uses the mean duration
  of the slowest 1% of frames, as in `uo bench`. Stale readings clear while waiting for new frames.
- The window repaints every 200 ms. PresentMon buffers rows before writing to a local named pipe,
  typically about once a second at 60 FPS. CPU and GPU load are sampled every 500 ms independently.
  CPU covers the whole machine. GPU is physical NVIDIA device 0, otherwise shown as unavailable.
- The panel always starts with ordinary permissions. Checking 单次 UAC explicitly requests
  elevation for one pinned PresentMon launch and clears the checkbox. Early stop always targets
  that unique session without elevation. On failure, retry or let the timer or target exit stop it.
  Closing the panel leaves the timer in effect. No permanent service is installed.
- The [Performance Log Users group](https://learn.microsoft.com/en-us/windows/win32/etw/controlling-event-tracing-sessions)
  can allow ordinary ETW capture. Granting membership is a separate,
  persistent Windows account permission that affects other programs as well. This project never changes it.
  [PresentMon guidance](https://github.com/GameTechDev/PresentMon#user-access-denied) recommends signing
  out and back in after a membership change.

## Implementation choices

The panel reuses the pinned [PresentMon console](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md)
and its CSV output via a local-only Windows pipe to avoid polling an exclusively locked file.
[Tkinter](https://docs.python.org/3/library/tkinter.html) ships with the managed Windows runtime.
[psutil](https://psutil.readthedocs.io/) (BSD) is already locked. The [NVML API](https://docs.nvidia.com/deploy/nvml-api/)
ships with the NVIDIA driver and is loaded from System32. These maintained interfaces cover the Windows
target without a new GUI framework, remote server, driver install or game injection.

- [Astral uv](https://docs.astral.sh/uv/configuration/environment/) (MIT or Apache-2.0) already supports
  managed Python, local cache paths and [locked sync](https://docs.astral.sh/uv/concepts/projects/sync/).
  The maintained Windows x64 distribution works with the upstream Hatchling project. Reusing uv avoids
  a custom dependency resolver, a global installer and an unpinned remote PowerShell script.
- [Intel PresentMon](https://github.com/GameTechDev/PresentMon/blob/main/PresentMon/CommandLine.cpp)
  (MIT) is the upstream Windows capture backend. Its console supports --output_stdout and named sessions.
  We reuse those options with Python exclusive file handles and a unique session per run, avoiding a
  custom ETW collector, deletion of old captures and interruption of other recording sessions.
