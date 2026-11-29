"""窗口定位 / 截屏 / 点击。"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np

_dpi_ready = False


def enable_dpi_awareness():
    """不做这一步，Windows 150% 缩放下窗口坐标会是逻辑像素，与截图的物理像素错位。"""
    global _dpi_ready
    if _dpi_ready:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _dpi_ready = True


def find_hwnd(title_part: str) -> int | None:
    """按标题子串找窗口句柄。"""
    enable_dpi_awareness()
    import win32gui

    hits: list[int] = []

    def _cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title and title_part.lower() in title.lower():
            hits.append(hwnd)

    win32gui.EnumWindows(_cb, None)
    return hits[0] if hits else None


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """窗口的真实边界（物理像素，已扣掉阴影边框）。"""
    import win32gui

    rect = wintypes.RECT()
    try:
        DWMWA_EXTENDED_FRAME_BOUNDS = 9
        status = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect), ctypes.sizeof(rect),
        )
        x, y = rect.left, rect.top
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if status != 0 or w <= 0 or h <= 0:
            raise OSError("DWM 未返回有效窗口边界")
    except Exception:
        l, t, r, b = win32gui.GetClientRect(hwnd)
        x, y = win32gui.ClientToScreen(hwnd, (l, t))
        w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def find_window(title_part: str) -> tuple[int, int, int, int] | None:
    """按标题子串找窗口，返回 (x, y, w, h)。"""
    hwnd = find_hwnd(title_part)
    if hwnd is None:
        return None
    return window_rect(hwnd)


def exe_of_pid(pid: int) -> str:
    """进程的 exe 全路径（拿不到就返回空串）。"""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                             wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        k32.CloseHandle(h)


def find_hwnd_by_exe(exe_name: str) -> int | None:
    """按进程 exe 名找主窗口（比按标题可靠：启动器和游戏都叫「蓝色星原」）。"""
    enable_dpi_awareness()
    import win32gui
    import win32process

    target = exe_name.lower().strip()
    if not target:
        return None
    best: list[tuple[int, int]] = []

    def _cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        if not win32gui.GetWindowText(hwnd):
            return
        if win32gui.GetWindow(hwnd, 4):        # GW_OWNER：跳过对话框/子窗口
            return
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if (r - l) < 800 or (b - t) < 600:     # 跳过工具窗口
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        path = exe_of_pid(pid)
        if path and path.lower().endswith("\\" + target):
            best.append((hwnd, (r - l) * (b - t)))

    win32gui.EnumWindows(_cb, None)
    if not best:
        return None
    return max(best, key=lambda x: x[1])[0]


def window_info(hwnd: int) -> dict:
    """标题 / PID / 进程名，用来在日志里确认「抓的是不是游戏那个窗口」。"""
    import win32gui
    import win32process

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    path = exe_of_pid(pid)
    return {
        "hwnd": hwnd,
        "title": win32gui.GetWindowText(hwnd),
        "pid": pid,
        "exe": Path(path).name if path else "",
        "path": path,
    }


def focus_window(hwnd: int) -> bool:
    """把窗口提到前台。Windows 有前台锁，SetForegroundWindow 常被拒，这里做兜底。"""
    enable_dpi_awareness()
    import win32api
    import win32con
    import win32gui
    import win32process

    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        if win32gui.GetForegroundWindow() == hwnd:
            return True
    except Exception:
        pass

    # AttachThreadInput 把当前线程挂到前台线程的输入队列，绕过前台锁
    try:
        fg = win32gui.GetForegroundWindow()
        tid_fg = win32process.GetWindowThreadProcessId(fg)[0]
        tid_me = win32api.GetCurrentThreadId()
        if tid_fg and tid_fg != tid_me:
            win32process.AttachThreadInput(tid_me, tid_fg, True)
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            finally:
                win32process.AttachThreadInput(tid_me, tid_fg, False)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False


def _token_elevated(hproc) -> bool:
    # pywin32 正确处理 64 位 HANDLE，尤其是 GetCurrentProcess 的 (HANDLE)-1。
    # 不把查询失败当成“非管理员”，否则管理员进程也可能被误报。
    import win32security

    token = win32security.OpenProcessToken(hproc, 0x0008)
    try:
        return bool(win32security.GetTokenInformation(token, win32security.TokenElevation))
    finally:
        token.Close()


def process_elevated(pid: int) -> bool:
    """目标进程是否管理员权限。"""
    import win32api

    h = win32api.OpenProcess(0x1000, False, int(pid))
    try:
        return _token_elevated(h)
    finally:
        h.Close()


def self_elevated() -> bool:
    """本进程是否管理员权限。"""
    import win32api

    return _token_elevated(win32api.GetCurrentProcess())


def is_foreground(hwnd: int) -> bool:
    """窗口是否在前台。模拟点击前必须确认，否则点的是你自己正在看的窗口。"""
    try:
        import win32gui

        return win32gui.GetForegroundWindow() == int(hwnd)
    except Exception:
        return False


def require_input_access(hwnd: int) -> None:
    """截图权限不等于输入权限，自动模式在点击前明确报告权限不匹配。"""
    import win32process

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        blocked = process_elevated(pid) and not self_elevated()
    except Exception as exc:
        raise RuntimeError(f"无法读取输入权限状态：{exc}。请重新启动工具。") from exc
    if blocked:
        raise RuntimeError("游戏以管理员权限运行，当前工具无法发送点击。"
                           "请退出工具，右键 AP-Url.exe 选择「以管理员身份运行」，"
                           "或使用手动切页模式。")


def is_fullscreen(hwnd: int) -> bool:
    """窗口是否铺满它所在的那块屏（全屏 / 无边框全屏都算）。"""
    import win32api
    import win32gui

    try:
        rect = win32gui.GetWindowRect(hwnd)
        mon = win32api.MonitorFromWindow(hwnd)
        mi = win32api.GetMonitorInfo(mon)["Monitor"]
        return (rect[0] <= mi[0] + 2 and rect[1] <= mi[1] + 2
                and rect[2] >= mi[2] - 2 and rect[3] >= mi[3] - 2)
    except Exception:
        return False


def frame_is_black(img: np.ndarray, threshold: float = 8.0) -> bool:
    """独占全屏时截屏会拿到纯黑，用这个判定并提示用户改窗口化。"""
    return float(img.mean()) < threshold


def grab(region: tuple[int, int, int, int] | None = None) -> np.ndarray:
    """截屏返回 BGR，优先 DirectX，兼容全屏；资源在每个采集线程内复用。"""
    from .screen import grab as capture_frame

    return capture_frame(region)


def click(x: int, y: int, delay: float = 0.0):
    import pyautogui

    pyautogui.moveTo(x, y, duration=0.05, _pause=False)
    # 保持按下跨过数个游戏帧，避免同一帧内的按下/抬起被游戏轮询漏掉。
    pyautogui.mouseDown(_pause=False)
    try:
        time.sleep(0.06)
    finally:
        pyautogui.mouseUp(_pause=False)
    if delay:
        time.sleep(delay)
