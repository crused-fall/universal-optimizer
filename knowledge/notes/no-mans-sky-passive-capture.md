---
title: No Man's Sky passive frame capture with PresentMon and CapFrameX
game: No Man's Sky
engine: Native
kind: shipped
hardware: RTX 4070 Laptop, Windows 11, 1080p
status: verified
date: 2026-12-14
---

## Complaint and target

Validate passive capture of a running Steam build 27085133 with the player in control. The graphics file listed 1080p, a 60 FPS cap, FSR 2 Balanced and DLSS frame generation off. Runtime settings were not independently verified. No setting was changed.

## Baseline

Two timed PresentMon 2.6.1 runs and two separate CapFrameX 1.9.2.4 runs. Each ran for 55 seconds with the first and last second excluded. Player movement and scenes varied.

| Source | Display FPS | Display 1% Low | Longest interval (ms) | Intervals over 50 ms |
|---|---:|---:|---:|---:|
| PresentMon 1 | 59.4 | 30.4 | 91.13 | 3 |
| PresentMon 2 | 56.8 | 14.3 | 355.09 | 15 |
| CapFrameX 1 | 56.6 | 27.2 | 266.81 | 3 |
| CapFrameX 2 | 58.2 | 22.3 | 328.36 | 2 |

## Bottleneck

Uncontrolled scenes and a configured frame cap limit attribution. No performance verdict was requested. All reported frame types were Application, so the underlying render rate remains unknown.

## What worked

[PresentMon](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/README-ConsoleApplication.md) could read frame events without game changes. [CapFrameX](https://github.com/CXWorld/CapFrameX/blob/v1.9.2/source/CapFrameX.Mcp/Tools/CaptureLifecycleTools.cs) returned a matching PID and unique comment for each timed capture. Both complete untrimmed JSON files reproduced the native average submission rate to one decimal place. No Vulkan layer was registered.

## What didn't

The portable application re-enabled its hook preference at startup during an isolated calibration with the hook files absent. Selecting renderer Off and reading back both hook flags before starting the game prevented this. The original portable preferences were restored and checked after exit.

## Gotchas

The [PC version](https://www.nomanssky.com/beyond-update/) supports Vulkan. Do not infer the active graphics API from a capture provider label or the active upscaler from installed libraries. Native CapFrameX JSON lacks an explicit swap-chain address. Keep its process receipt and report that limitation.
