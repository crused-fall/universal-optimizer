"""Windows backends for the live panel. Only the pinned PresentMon can request UAC."""
from __future__ import annotations

import _winapi as win
import ctypes as c
import subprocess
import time
import uuid
from ctypes import wintypes as w

import psutil

from uo.bench import PM, SHA256, presentmon_exe


class ExecuteInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("mask", w.ULONG), ("hwnd", w.HWND),
        ("verb", w.LPCWSTR), ("file", w.LPCWSTR), ("params", w.LPCWSTR),
        ("cwd", w.LPCWSTR), ("show", c.c_int), ("instance", w.HINSTANCE),
        ("item", c.c_void_p), ("class_name", w.LPCWSTR), ("key", w.HKEY),
        ("hotkey", w.DWORD), ("icon", w.HANDLE), ("process", w.HANDLE),
    ]


def launch(args, elevate):
    exe = presentmon_exe(str(PM), SHA256)
    # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI
    info = ExecuteInfo(c.sizeof(ExecuteInfo), 0x540, None, "runas" if elevate else "open",
                       str(exe), subprocess.list2cmdline(args), str(exe.parent), 0)
    if not c.WinDLL("shell32", use_last_error=True).ShellExecuteExW(c.byref(info)):
        raise c.WinError(c.get_last_error())
    if not info.process:
        raise OSError("无法取得 PresentMon 进程句柄")
    return info.process


def _stop_session(session):
    """Stop only this stream. A helper must never trigger another UAC prompt."""
    handle = launch(["--session_name", session, "--terminate_existing_session"], False)
    try:
        return (win.WaitForSingleObject(handle, 4000) == win.WAIT_OBJECT_0
                and win.GetExitCodeProcess(handle) == 0)
    finally:
        win.CloseHandle(handle)


def stream(pid, seconds, elevate, stop, events):
    """Use a unique local inbound pipe. Never elevate the UI or a shell."""
    session = "uo_" + uuid.uuid4().hex
    name = rf"\\.\pipe\{session}.csv"
    pipe = proc = None
    try:
        # PIPE_ACCESS_INBOUND, FIRST_PIPE_INSTANCE, REJECT_REMOTE_CLIENTS, NOWAIT
        pipe = win.CreateNamedPipe(name, 0x80001, 0x9, 1, 0, 262144, 0, 0)
        proc = launch(["--process_id", str(int(pid)), "--output_file", name, "--qpc_time_ms",
                       "--no_track_display", "--no_track_gpu", "--no_track_input", "--no_console_stats",
                       "--terminate_on_proc_exit", "--session_name", session, "--timed", str(int(seconds)),
                       "--terminate_after_timed"], elevate)
        events.put(("started", time.monotonic()))
        deadline = None
        while True:
            exited = win.WaitForSingleObject(proc, 0) == win.WAIT_OBJECT_0
            try:
                block, _ = win.ReadFile(pipe, 65536)
            except OSError as exc:
                if exc.winerror not in (536, 232, 109):  # listening, no data, closed
                    raise
                block = b""
            if block:
                events.put(("data", block))
            if exited and not block:
                code = win.GetExitCodeProcess(proc)
                if code:
                    events.put(("error", "ETW 启动失败，请检查会话和权限，必要时勾选单次 UAC" if code == 6 else f"PresentMon 退出码 {code}"))
                break
            if exited:
                continue
            if deadline is not None and time.monotonic() >= deadline:
                deadline = None
                events.put(("stop_failed", "采集器未及时退出，可重试或等待计时结束"))
            if stop.wait(0 if block else .035):
                stop.clear()
                try:
                    requested = _stop_session(session)
                except (OSError, SystemExit):
                    requested = False
                # Drain the pipe while the original process flushes its last frames.
                if requested:
                    deadline = time.monotonic() + 4
                elif win.WaitForSingleObject(proc, 0) != win.WAIT_OBJECT_0:
                    events.put(("stop_failed", "提前停止未成功，可重试或等待计时结束"))
    except SystemExit:
        events.put(("error", "请检查工作区内的 PresentMon 2.6.1 文件及版本"))
    except OSError as exc:
        events.put(("error", "已取消授权" if getattr(exc, 'winerror', None) == 1223 else str(exc)))
    finally:
        for handle in (proc, pipe):
            if handle is not None:
                win.CloseHandle(handle)
        events.put(("done", None))


def utilization(done, events):
    """Sample the whole CPU and physical NVIDIA GPU 0, never infer load from frame times."""
    lib = None
    device = c.c_void_p()
    name = c.create_string_buffer(128)
    rates = (c.c_uint * 2)()  # nvmlUtilization_t: GPU, memory
    try:
        try:
            nv = c.WinDLL("nvml.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            if nv.nvmlInit_v2() == 0:
                lib = nv
                if nv.nvmlDeviceGetHandleByIndex_v2(0, c.byref(device)) == 0:
                    nv.nvmlDeviceGetName(device, name, len(name))
        except (OSError, AttributeError):
            device = c.c_void_p()
        psutil.cpu_percent()
        while not done.wait(.5):
            gpu = None
            if device and lib.nvmlDeviceGetUtilizationRates(device, c.byref(rates)) == 0:
                gpu = rates[0]
            events.put(("load", (psutil.cpu_percent(), gpu, name.value.decode(errors="replace"))))
    finally:
        if lib:
            lib.nvmlShutdown()
