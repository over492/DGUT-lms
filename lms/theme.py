"""配色 / 字体 / 小工具。整体走纸质暖灰、直角、1px 描边的路数。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime as dt

BG = "#e8e3d9"        # 纸底
PANEL = "#f3efe6"     # 卡片
PANEL_ALT = "#eae4d8"  # 斑马纹
INK = "#2e2a25"
MUTED = "#7c7264"
LINE = "#c6bcab"
ACCENT = "#8d3b2c"    # 砖红
OK = "#4c6353"
WARN = "#a1731f"

FONT = ("Microsoft YaHei UI", 9)
FONT_B = ("Microsoft YaHei UI", 9, "bold")
FONT_S = ("Microsoft YaHei UI", 8)
FONT_T = ("Microsoft YaHei UI", 14, "bold")
FONT_MONO = ("Consolas", 9)


def rss_mb() -> float:
    """当前进程工作集，单位 MB。"""
    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD),
            ("PageFaultCount", wt.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wt.HANDLE
        func = kernel32.K32GetProcessMemoryInfo
        func.argtypes = [wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD]
        func.restype = wt.BOOL
        info = PMC()
        info.cb = ctypes.sizeof(PMC)
        if not func(kernel32.GetCurrentProcess(), ctypes.byref(info), info.cb):
            return 0.0
        return info.WorkingSetSize / 1048576
    except Exception:
        return 0.0


def from_ms(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(int(value) / 1000)
    except (TypeError, ValueError, OSError):
        return None


def human_left(deadline: dt.datetime | None, now: dt.datetime | None = None) -> tuple[str, str]:
    """返回 (剩余文字, 等级)。等级用于着色：done / overdue / today / soon / normal。"""
    if deadline is None:
        return "不限时", "normal"
    now = now or dt.datetime.now()
    delta = deadline - now
    seconds = delta.total_seconds()
    if seconds < 0:
        days = int(-seconds // 86400)
        return ("逾期 %d 天" % days) if days else "刚刚逾期", "overdue"
    if seconds < 3600:
        return "剩 %d 分钟" % max(1, int(seconds // 60)), "today"
    if seconds < 86400:
        return "剩 %d 小时" % int(seconds // 3600), "today"
    days = int(seconds // 86400)
    return ("剩 %d 天" % days), ("soon" if days <= 3 else "normal")


def flat_button(parent, text, command, fg=None, bg=None, padx=12, pady=4, font=None):
    import tkinter as tk

    btn = tk.Button(
        parent,
        text=text,
        command=command,
        font=font or FONT,
        fg=fg or INK,
        bg=bg or PANEL,
        activeforeground=INK,
        activebackground=PANEL_ALT,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=LINE,
        highlightcolor=LINE,
        padx=padx,
        pady=pady,
        cursor="hand2",
    )
    return btn
