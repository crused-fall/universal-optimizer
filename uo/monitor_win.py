"""Windows backends for the live panel. Only the pinned PresentMon can request UAC."""
from __future__ import annotations

import _winapi as win
import ctypes as c
import subprocess
import time
import uuid
from ctypes import wintypes as w

import psutil

from uo.bench import WORKSPACE, presentmon_exe

PM = WORKSPACE / ".local" / "tools" / "PresentMon-2.6.1-x64.exe"
SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"


def has_trace_group():
    """Check effective token membership, independent of Windows display language."""
    adv = c.WinDLL("advapi32", use_last_error=True)
    sid, member = c.c_void_p(), w.BOOL()
    if not adv.ConvertStringSidToSidW("S-1-5-32-559", c.byref(sid)):
        return False
    try:
        return bool(adv.CheckTokenMembership(None, sid, c.byref(member)) and member.value)
    finally:
        c.windll.kernel32.LocalFree(sid)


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
                continue
            if exited:
                code = win.GetExitCodeProcess(proc)
                if code:
                    events.put(("error", "ETW 权限不足，请勾选 UAC" if code == 6 else f"PresentMon 退出码 {code}"))
                break
            if stop.wait(0.035):
                stop.clear()
                try:
                    other = launch(["--session_name", session, "--terminate_existing_session"], elevate)
                    try:
                        win.WaitForSingleObject(other, 4000)
                    finally:
                        win.CloseHandle(other)
                except (OSError, SystemExit):
                    events.put(("stop_failed", None))
    except SystemExit:
        events.put(("error", "请检查工作区内的 PresentMon 2.6.1 文件及版本"))
    except OSError as exc:
        events.put(("error", "已取消授权" if exc.winerror == 1223 else str(exc)))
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
