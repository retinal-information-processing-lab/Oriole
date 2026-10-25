"""Programs on this PC (Windows): which run and from which folder, whether they show their window; starting one.

Through the Win32 API (ctypes). Elsewhere nothing is found running (SUPPORTED False): Wavefront is started by hand.
"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SUPPORTED = sys.platform == "win32"


@dataclass(frozen=True)
class Process:
    pid: int
    folder: Path | None             # the folder of its executable (None: not readable)


def running(names) -> dict[str, Process]:
    """The running processes of the executables ``names`` (as "wfdIVCore.dll"), by lower-case name."""
    if not SUPPORTED:
        return {}
    import ctypes
    from ctypes import wintypes as wt

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", wt.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.OpenProcess.restype = wt.HANDLE
    wanted = {name.lower() for name in names}
    found = {}
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)                 # TH32CS_SNAPPROCESS
    try:
        entry = Entry(dwSize=ctypes.sizeof(Entry))
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            name = entry.szExeFile.lower()
            if name in wanted:
                found[name] = Process(entry.th32ProcessID, _process_folder(k32, entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return found


def _process_folder(k32, pid: int) -> Path | None:
    import ctypes
    from ctypes import wintypes as wt
    handle = k32.OpenProcess(0x1000, False, pid)                # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        return Path(buf.value).parent if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else None
    finally:
        k32.CloseHandle(handle)


def window_open(pid: int, title: str) -> bool:
    """The process ``pid`` shows a window whose title starts with ``title``."""
    if not SUPPORTED:
        return False
    import ctypes
    from ctypes import wintypes as wt
    user32 = ctypes.WinDLL("user32")
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def visit(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, text, 256)
            if text.value.startswith(title):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(visit, 0)
    return bool(found)


def launch(exe):
    """Start ``exe`` from its folder, detached: it outlives Oriole."""
    exe = Path(exe)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if SUPPORTED else 0
    subprocess.Popen([str(exe)], cwd=exe.parent, creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
