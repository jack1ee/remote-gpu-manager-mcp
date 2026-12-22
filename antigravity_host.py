"""Recognize the installed desktop's stdio launcher, not an MCP-supplied client name."""

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYTHON = BASE / ".venv/Scripts/python.exe"
APP = Path.home() / "AppData/Local/Programs/antigravity"
LANGUAGE_SERVER = APP / "resources/bin/language_server.exe"


def process_info(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))  # QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        times = (ctypes.c_uint64 * 4)()
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(times, i * 8) for i in range(4))):
            raise ctypes.WinError(ctypes.get_last_error())
        # PROCESS_BASIC_INFORMATION, including InheritedFromUniqueProcessId.
        info = (ctypes.c_void_p * 6)()
        if ctypes.WinDLL("ntdll").NtQueryInformationProcess(handle, 0, info, ctypes.sizeof(info), None):
            raise OSError("Parent process unavailable")
        return Path(path.value), info[5], times[0]
    finally:
        kernel.CloseHandle(handle)


def desktop_launcher():
    if os.name != "nt" or Path(sys.executable) != PYTHON or not sys.flags.isolated:
        return False
    try:
        _, pid, child_start = process_info(os.getpid())
        for expected in (PYTHON, LANGUAGE_SERVER, APP / "Antigravity.exe"):
            if not pid:
                return False
            path, pid, started = process_info(pid)
            if path != expected or started > child_start:
                return False
            child_start = started
        return True
    except (OSError, ValueError, AttributeError, OverflowError):
        return False
