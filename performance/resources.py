"""Cross-platform process resource snapshots without optional dependencies."""

import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time

from .models import ResourceSnapshot


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _rss_bytes() -> int:
    if os.name == "nt":
        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        current_process = ctypes.windll.kernel32.GetCurrentProcess
        current_process.restype = wintypes.HANDLE
        get_memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        )
        get_memory_info.restype = wintypes.BOOL
        handle = current_process()
        if get_memory_info(handle, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return 0
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return value if sys.platform == "darwin" else value * 1024
    except Exception:
        return 0


class ProcessResourceSampler:
    def __init__(self, *, wall_clock=time.perf_counter, process_clock=time.process_time):
        self._wall_clock = wall_clock
        self._process_clock = process_clock
        self._last_wall = wall_clock()
        self._last_process = process_clock()
        self._lock = threading.Lock()

    def snapshot(self) -> ResourceSnapshot:
        wall = self._wall_clock()
        process = self._process_clock()
        with self._lock:
            wall_delta = max(0.0, wall - self._last_wall)
            process_delta = max(0.0, process - self._last_process)
            self._last_wall = wall
            self._last_process = process
        cpu = 0.0 if wall_delta == 0 else process_delta / wall_delta * 100
        return ResourceSnapshot(cpu, _rss_bytes(), threading.active_count())
