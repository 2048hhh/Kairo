"""灵动日历岛 (Dynamic Study Island) — Windows 11 Native Rounded Transparent Calendar & Launcher.

Features:
- True Windows 11 hardware-anti-aliased rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND)
  + pure per-pixel DWM transparency (DwmExtendFrameIntoClientArea + black WinForms backdrop).
- Zero-lag 120fps CSS color & 0%-100% opacity slider (0% = crystal-clear desktop behind floating text,
  1%-99% = smooth translucent tinted glass, 100% = solid opaque color).
- Mouse-wheel scrolling on All-Events strip (horizontal), Calendar (day-by-day), and Daily Tasks (vertical).
- Per-task Postpone (+1/+2/+7 days or free arbitrary date picker) preserving all web & local links.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import gc
import json
import os
import sys
import threading
import time
import webbrowser
import winreg
from pathlib import Path
from typing import Any

# Low-memory WebView2 profile (must be set BEFORE importing/starting webview):
# Disables unnecessary Chromium GPU/WebGL/audio/sync/extensions, cutting ~43% private RAM
# and ~52% threads while keeping smooth Win11 native rounded glass 100% intact.
os.environ.setdefault(
    "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
    " ".join([
        "--disable-gpu",
        "--disable-gpu-compositing",
        "--disable-software-rasterizer",
        "--disable-webgl",
        "--disable-accelerated-2d-canvas",
        "--mute-audio",
        "--disable-speech-api",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-component-update",
        "--no-first-run",
        "--renderer-process-limit=1",
        "--js-flags=--max-old-space-size=24",
        "--disable-features=msSmartScreenProtection,Translate,AutofillServerCommunication,OptimizationHints,MediaRouter",
    ]),
)

import webview

import kairo_store as store
import kairo_sync
import install as kairo_installer

APP_DIR = Path(__file__).resolve().parent
DATA_FILE = APP_DIR / "schedule_data.json"
UI_FILE = APP_DIR / "ui.html"
ICON_FILE = APP_DIR / "kairo.ico"
WINDOW_TITLE = "Kairo"

PILL_W, PILL_H = 336, 40
PANEL_W, PANEL_H = 456, 624
MIN_PANEL_W, MIN_PANEL_H = 340, 380
TOP_MARGIN = 8

DEFAULT_GLASS_COLOR = "#141826"
DEFAULT_GLASS_OPACITY = 35  # percent (0 .. 100)
DEFAULT_FROST_BLUR = False  # False = pure smooth 0%-100% linear glass (no Win11 Acrylic 65% dark jump)
DEFAULT_LANGUAGE = "zh-CN"
DEFAULT_CLOSE_ACTION = "ask"  # "ask" | "exit" | "collapse"
DEFAULT_ALWAYS_ON_TOP = True

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_REG_NAME = "Kairo"
LEGACY_STARTUP_REG_NAME = "DynamicStudyIsland"

SUPPORTED_LANGUAGES = {"zh-CN", "zh-TW", "en", "ja", "ko"}

TRAY_STRINGS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "tooltip": "Kairo",
        "expand": "展开日程面板",
        "collapse": "收起到灵动岛",
        "settings": "设置...",
        "snap": "回到顶部居中",
        "exit": "退出 Kairo",
    },
    "zh-TW": {
        "tooltip": "Kairo",
        "expand": "展開日程面板",
        "collapse": "收合到靈動島",
        "settings": "設定...",
        "snap": "回到頂部置中",
        "exit": "結束 Kairo",
    },
    "en": {
        "tooltip": "Kairo",
        "expand": "Expand Panel",
        "collapse": "Collapse to Island",
        "settings": "Settings...",
        "snap": "Snap to Top Center",
        "exit": "Exit Kairo",
    },
    "ja": {
        "tooltip": "Kairo",
        "expand": "パネルを展開",
        "collapse": "アイランドに収納",
        "settings": "設定...",
        "snap": "上部中央に戻す",
        "exit": "Kairo を終了",
    },
    "ko": {
        "tooltip": "Kairo",
        "expand": "패널 펼치기",
        "collapse": "아일랜드로 접기",
        "settings": "설정...",
        "snap": "상단 가운데로 이동",
        "exit": "Kairo 종료",
    },
}


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
psapi = ctypes.windll.psapi
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
psapi.EmptyWorkingSet.restype = wintypes.BOOL


def trim_process_tree_memory() -> None:
    """Gently trim cold initialization pages from this process and its WebView2 child tree."""
    try:
        gc.collect()
    except Exception:
        pass
    my_pid = os.getpid()
    tree: set[int] = {my_pid}
    pairs: list[tuple[int, int]] = []
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap and int(snap) != -1:
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    pairs.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
                    if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                        break
        finally:
            kernel32.CloseHandle(snap)
    changed = True
    while changed:
        changed = False
        for pid, ppid in pairs:
            if ppid in tree and pid not in tree:
                tree.add(pid)
                changed = True
    for pid in tree:
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA, False, pid)
        if hproc:
            try:
                psapi.EmptyWorkingSet(hproc)
            finally:
                kernel32.CloseHandle(hproc)

SINGLE_INSTANCE_MUTEX = "Local\\DynamicStudyIsland_SingleInstance_Mutex"
WAKE_EVENT_NAME = "Local\\DynamicStudyIsland_WakeEvent"
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000

kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def acquire_single_instance_mutex() -> int | None:
    """Acquire Windows named mutex. Returns handle if primary instance, or None if already running."""
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    last_err = ctypes.get_last_error()
    if not handle:
        return None
    if last_err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def signal_existing_instance() -> None:
    """Wake up and expand the already-running Dynamic Island instance."""
    try:
        ev = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, WAKE_EVENT_NAME)
        if ev:
            kernel32.SetEvent(ev)
            kernel32.CloseHandle(ev)
            return
    except Exception:
        pass
    try:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(wintypes.HWND(hwnd), 5)  # SW_SHOW
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
    except Exception:
        pass

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
MONITOR_DEFAULTTONEAREST = 2
VK_LBUTTON = 0x01


def get_work_area_for_point(px: int, py: int) -> tuple[int, int, int, int]:
    """Return desktop working area (left, top, right, bottom) in physical pixels, excluding taskbar."""
    try:
        user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        hmon = user32.MonitorFromPoint(POINT(int(px), int(py)), MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                return int(r.left), int(r.top), int(r.right), int(r.bottom)
    except Exception:
        pass
    try:
        r = RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
            return int(r.left), int(r.top), int(r.right), int(r.bottom)
    except Exception:
        pass
    return 0, 0, 1920, 1040


def get_work_area_for_hwnd(hwnd: int) -> tuple[int, int, int, int]:
    """Return desktop working area (left, top, right, bottom) in physical pixels for the window's monitor."""
    try:
        if hwnd:
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = wintypes.HMONITOR
            hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return int(r.left), int(r.top), int(r.right), int(r.bottom)
    except Exception:
        pass
    return get_work_area_for_point(0, 0)


def clamp_rect_to_work_area(
    x: int, y: int, w: int, h: int, wa: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    wa_l, wa_t, wa_r, wa_b = wa
    max_w = max(120, wa_r - wa_l)
    max_h = max(36, wa_b - wa_t)
    w = min(int(w), max_w)
    h = min(int(h), max_h)
    x = max(wa_l, min(wa_r - w, int(x)))
    y = max(wa_t, min(wa_b - h, int(y)))
    return x, y, w, h


def _get_startup_command() -> str:
    py_exe = Path(sys.executable)
    pythonw = py_exe.with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else py_exe)
    script = str(APP_DIR / "app.py")
    return f'"{exe}" "{script}"'


def get_auto_start_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_READ) as key:
            for name in (STARTUP_REG_NAME, LEGACY_STARTUP_REG_NAME):
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    if str(val).strip():
                        return True
                except FileNotFoundError:
                    continue
            return False
    except Exception:
        return False


def set_auto_start_enabled(enabled: bool) -> tuple[bool, str]:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            STARTUP_REG_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            try:
                winreg.DeleteValue(key, LEGACY_STARTUP_REG_NAME)
            except FileNotFoundError:
                pass
            if enabled:
                winreg.SetValueEx(key, STARTUP_REG_NAME, 0, winreg.REG_SZ, _get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, STARTUP_REG_NAME)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as exc:
        return False, str(exc)


def hide_from_taskbar_win32(hwnd: int) -> None:
    """Hide window from Windows taskbar without recreating the WinForms/WebView2 HWND."""
    if not hwnd:
        return
    try:
        get_wl = user32.GetWindowLongPtrW if hasattr(user32, "GetWindowLongPtrW") else user32.GetWindowLongW
        set_wl = user32.SetWindowLongPtrW if hasattr(user32, "SetWindowLongPtrW") else user32.SetWindowLongW
        get_wl.argtypes = [wintypes.HWND, ctypes.c_int]
        get_wl.restype = ctypes.c_ssize_t
        set_wl.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_wl.restype = ctypes.c_ssize_t
        h = wintypes.HWND(hwnd)
        ex = int(get_wl(h, GWL_EXSTYLE))
        new_ex = (ex | WS_EX_TOOLWINDOW) & (~WS_EX_APPWINDOW)
        if new_ex != ex:
            SW_HIDE = 0
            SW_SHOWNOACTIVATE = 4
            user32.ShowWindow(h, SW_HIDE)
            set_wl(h, GWL_EXSTYLE, new_ex)
            user32.SetWindowPos(
                h, 0, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
            user32.ShowWindow(h, SW_SHOWNOACTIVATE)
    except Exception as exc:
        print(f"[tray/taskbar] hide_from_taskbar_win32 error: {exc}", file=sys.stderr)


def init_win11_transparent_rounded(hwnd: int, opacity_pct: int = 35, frost_blur: bool = False) -> None:
    """Official Windows 11 hardware-rounded corners + documented DWMWA_SYSTEMBACKDROP_TYPE."""
    if not hwnd:
        return
    h = wintypes.HWND(hwnd)

    # 1. Native Windows 11 hardware-anti-aliased rounded corners (DWMWCP_ROUND = 2)
    try:
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(h, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass

    # 2. Dark immersive mode so Win11 Acrylic (when opted in) uses dark glass instead of white light-mode frost
    try:
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(h, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    except Exception:
        pass

    # 3. Remove harsh system gray border (DWMWA_BORDER_COLOR = 34, DWMWA_COLOR_NONE = 0xFFFFFFFE)
    try:
        border_none = ctypes.c_uint32(0xFFFFFFFE)
        dwmapi.DwmSetWindowAttribute(h, 34, ctypes.byref(border_none), ctypes.sizeof(border_none))
    except Exception:
        pass

    # 4. Extend transparent DWM glass sheet across full client area (with WinForms BackColor = Black)
    try:
        margins = MARGINS(-1, -1, -1, -1)
        dwmapi.DwmExtendFrameIntoClientArea(h, ctypes.byref(margins))
    except Exception:
        pass

    # 5. Official Win11 System Backdrop (DWMWA_SYSTEMBACKDROP_TYPE = 38):
    #    1 = DWMSBT_NONE (pure smooth 0%-100% per-pixel alpha glass — zero 0%->1% jump & zero color tint shift!)
    #    3 = DWMSBT_TRANSIENTWINDOW (Win11 native Acrylic frost, ONLY when user explicitly toggles frost_blur ON)
    try:
        backdrop = 3 if (frost_blur and 0 < int(opacity_pct) < 100) else 1
        sb = ctypes.c_int(backdrop)
        dwmapi.DwmSetWindowAttribute(h, 38, ctypes.byref(sb), ctypes.sizeof(sb))
    except Exception:
        pass


def load_data() -> dict[str, Any]:
    data = store.read_data(DATA_FILE, create_if_missing=True)
    data.setdefault("meta", {})["auto_start"] = get_auto_start_enabled()
    return data


def save_data(data: dict[str, Any]) -> int:
    return store.write_data(data, DATA_FILE)


class IslandAPI:
    """NOTE: All internal state/helpers MUST start with '_' so pywebview does NOT
    recursively introspect WinForms/.NET window objects into the JS bridge!
    """

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._lock = threading.Lock()
        self._data = load_data()
        self._last_saved_revision = int(self._data.get("meta", {}).get("revision") or 0)
        self._last_file_sig = self._stat_data_file()
        self._watch_stop = threading.Event()
        self._watcher_started = False
        self._syncer = kairo_sync.KairoSyncWatcher(
            data_file=DATA_FILE,
            on_change=self._on_sync_data_changed,
            inbox_interval=2.0,
            source_interval=30.0,
        )
        self._expanded = False
        self._picking_dialog = False
        self._interacting = False
        self._trim_timer: threading.Timer | None = None
        self._dwm_initialized = False
        self._last_backdrop: int | None = None
        self._tray_icon = None
        self._tray_menu = None
        self._tray_hicon = None
        self._tray_items: dict[str, Any] = {}
        self._screen_w, self._screen_h = self._detect_screen_size()

    def _stat_data_file(self) -> tuple[int, int] | None:
        try:
            st = DATA_FILE.stat()
            return (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            return None

    def _sync_memory_from_disk_locked(self, data: dict[str, Any], rev: int) -> None:
        data.setdefault("meta", {})["auto_start"] = get_auto_start_enabled()
        self._data = data
        self._last_saved_revision = int(rev)
        self._last_file_sig = self._stat_data_file()

    def _start_file_watcher(self) -> None:
        if self._watcher_started:
            return
        self._watcher_started = True

        def _watch_loop() -> None:
            while not self._watch_stop.wait(1.0):
                sig = self._stat_data_file()
                if sig is None or sig == self._last_file_sig:
                    continue
                self._last_file_sig = sig
                try:
                    fresh = store.read_data(DATA_FILE, create_if_missing=False)
                except Exception:
                    continue
                fresh_rev = int(fresh.get("meta", {}).get("revision") or 0)
                with self._lock:
                    if fresh_rev == self._last_saved_revision:
                        continue
                    self._sync_memory_from_disk_locked(fresh, fresh_rev)
                    payload = fresh
                if self._window is not None:
                    try:
                        js_arg = json.dumps(payload, ensure_ascii=False)
                        self._window.evaluate_js(
                            f"window.__islandOnExternalData && window.__islandOnExternalData({js_arg})"
                        )
                    except Exception:
                        pass

        threading.Thread(target=_watch_loop, daemon=True).start()

    def _stop_file_watcher(self) -> None:
        self._watch_stop.set()
        try:
            self._syncer.stop()
        except Exception:
            pass

    def _on_sync_data_changed(self, fresh: dict[str, Any]) -> None:
        fresh_rev = int(fresh.get("meta", {}).get("revision") or 0)
        with self._lock:
            self._sync_memory_from_disk_locked(fresh, fresh_rev)
            payload = self._data
        if self._window is not None:
            try:
                js_arg = json.dumps(payload, ensure_ascii=False)
                self._window.evaluate_js(
                    f"window.__islandOnExternalData && window.__islandOnExternalData({js_arg})"
                )
            except Exception:
                pass

    def _detect_screen_size(self) -> tuple[int, int]:
        try:
            screens = webview.screens
            if screens:
                return int(screens[0].width), int(screens[0].height)
        except Exception:
            pass
        return 1920, 1080

    def _get_winforms_form(self):
        if self._window is not None:
            try:
                from webview.platforms import winforms
                return winforms.BrowserView.instances.get(self._window.uid)
            except Exception:
                pass
        return None

    def _get_hwnd(self) -> int:
        form = self._get_winforms_form()
        if form is not None and hasattr(form, "Handle"):
            try:
                return int(form.Handle.ToInt32())
            except Exception:
                pass
        try:
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                return int(hwnd)
        except Exception:
            pass
        return 0

    def _set_form_black_for_dwm_alpha(self) -> None:
        """Under DwmExtendFrameIntoClientArea(-1), pure RGB(0,0,0) on WinForms Form becomes
        alpha=0 crystal-clear transparent glass instead of opaque default #F0F0F0 white/grey!
        """
        form = self._get_winforms_form()
        if form is None:
            return
        try:
            from System import Action  # type: ignore
            from System.Drawing import Color  # type: ignore

            def _apply_black() -> None:
                form.BackColor = Color.FromArgb(0, 0, 0)
                form.TransparencyKey = Color.Empty
                try:
                    for ctrl in form.Controls:
                        ctrl.BackColor = Color.FromArgb(0, 0, 0)
                except Exception:
                    pass
                form.Invalidate(True)

            if form.InvokeRequired:
                form.Invoke(Action(_apply_black))
            else:
                _apply_black()
        except Exception:
            pass

    def _create_tray_icon_drawing(self):
        """Load high-res multi-size Kairo.ico for tray & window icon, with procedural fallback."""
        from System.Drawing import Icon  # type: ignore

        if ICON_FILE.exists():
            try:
                return Icon(str(ICON_FILE))
            except Exception:
                pass

        from System.Drawing import Bitmap, Color, Graphics, Pen, SolidBrush, Point  # type: ignore
        from System.Drawing.Drawing2D import GraphicsPath, LinearGradientBrush, SmoothingMode  # type: ignore

        bmp = Bitmap(32, 32)
        g = Graphics.FromImage(bmp)
        g.SmoothingMode = SmoothingMode.AntiAlias
        g.Clear(Color.Transparent)

        path = GraphicsPath()
        r = 10
        path.AddArc(2, 2, r, r, 180, 90)
        path.AddArc(30 - r, 2, r, r, 270, 90)
        path.AddArc(30 - r, 30 - r, r, r, 0, 90)
        path.AddArc(2, 30 - r, r, r, 90, 90)
        path.CloseFigure()

        bg_brush = LinearGradientBrush(
            Point(2, 2), Point(30, 30),
            Color.FromArgb(255, 24, 30, 56),
            Color.FromArgb(255, 48, 34, 92),
        )
        g.FillPath(bg_brush, path)
        g.DrawPath(Pen(Color.FromArgb(220, 145, 200, 255), 1.6), path)
        g.FillEllipse(SolidBrush(Color.FromArgb(245, 108, 212, 255)), 7, 9, 6, 6)
        g.FillRectangle(SolidBrush(Color.FromArgb(235, 238, 244, 255)), 15, 10, 10, 4)
        g.Dispose()
        hicon = bmp.GetHicon()
        self._tray_hicon = hicon
        icon = Icon.FromHandle(hicon)
        bmp.Dispose()
        return icon

    def _run_async(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _tray_strings(self) -> dict[str, str]:
        lang = str(self._data.get("meta", {}).get("language", DEFAULT_LANGUAGE))
        return TRAY_STRINGS.get(lang, TRAY_STRINGS[DEFAULT_LANGUAGE])

    def _init_tray_icon(self) -> None:
        """Create native Windows Notification Area (system tray) icon on the WinForms UI thread."""
        if self._tray_icon is not None:
            return
        form = self._get_winforms_form()
        if form is None:
            return
        try:
            from System import Action  # type: ignore
            from System.Windows.Forms import (  # type: ignore
                ContextMenuStrip,
                MouseButtons,
                NotifyIcon,
                ToolStripMenuItem,
                ToolStripSeparator,
            )

            def _setup_tray() -> None:
                if self._tray_icon is not None:
                    return
                strings = self._tray_strings()
                ni = NotifyIcon()
                kairo_icon = self._create_tray_icon_drawing()
                ni.Icon = kairo_icon
                try:
                    form.Icon = kairo_icon
                except Exception:
                    pass
                ni.Text = strings["tooltip"]
                ni.Visible = True

                menu = ContextMenuStrip()

                mi_expand = ToolStripMenuItem(strings["expand"])
                mi_collapse = ToolStripMenuItem(strings["collapse"])
                mi_settings = ToolStripMenuItem(strings["settings"])
                mi_snap = ToolStripMenuItem(strings["snap"])
                mi_exit = ToolStripMenuItem(strings["exit"])

                def _on_expand(sender, args):
                    def _go():
                        self._bring_to_front()
                        if self._window:
                            try:
                                self._window.evaluate_js("window.__islandSetExpanded && window.__islandSetExpanded(true)")
                            except Exception:
                                pass
                    self._run_async(_go)

                def _on_collapse(sender, args):
                    def _go():
                        if self._window:
                            try:
                                self._window.evaluate_js("window.__islandSetExpanded && window.__islandSetExpanded(false)")
                            except Exception:
                                pass
                    self._run_async(_go)

                def _on_settings(sender, args):
                    def _go():
                        self._bring_to_front()
                        if self._window:
                            try:
                                self._window.evaluate_js("window.__islandOpenSettings && window.__islandOpenSettings()")
                            except Exception:
                                pass
                    self._run_async(_go)

                def _on_snap(sender, args):
                    self._run_async(self.snap_top_center)

                def _on_exit(sender, args):
                    self._run_async(self.close_app)

                def _on_mouse_click(sender, args):
                    if args.Button == MouseButtons.Left:
                        def _toggle():
                            self._bring_to_front()
                            if self._window:
                                try:
                                    self._window.evaluate_js("window.__islandToggleExpanded && window.__islandToggleExpanded()")
                                except Exception:
                                    pass
                        self._run_async(_toggle)

                mi_expand.Click += _on_expand
                mi_collapse.Click += _on_collapse
                mi_settings.Click += _on_settings
                mi_snap.Click += _on_snap
                mi_exit.Click += _on_exit
                ni.MouseClick += _on_mouse_click

                menu.Items.Add(mi_expand)
                menu.Items.Add(mi_collapse)
                menu.Items.Add(mi_settings)
                menu.Items.Add(mi_snap)
                menu.Items.Add(ToolStripSeparator())
                menu.Items.Add(mi_exit)

                ni.ContextMenuStrip = menu
                self._tray_icon = ni
                self._tray_menu = menu
                self._tray_items = {
                    "expand": mi_expand,
                    "collapse": mi_collapse,
                    "settings": mi_settings,
                    "snap": mi_snap,
                    "exit": mi_exit,
                }

            if form.InvokeRequired:
                form.Invoke(Action(_setup_tray))
            else:
                _setup_tray()
        except Exception as exc:
            print(f"[tray] init error: {exc}", file=sys.stderr)

    def _update_tray_language(self) -> None:
        if self._tray_icon is None:
            return
        form = self._get_winforms_form()
        if form is None:
            return
        try:
            from System import Action  # type: ignore

            strings = self._tray_strings()

            def _apply_lang() -> None:
                if self._tray_icon is not None:
                    self._tray_icon.Text = strings["tooltip"]
                for k, item in self._tray_items.items():
                    if k in strings:
                        item.Text = strings[k]

            if form.InvokeRequired:
                form.Invoke(Action(_apply_lang))
            else:
                _apply_lang()
        except Exception:
            pass

    def _apply_always_on_top(self, on_top: bool) -> None:
        on_top = bool(on_top)
        form = self._get_winforms_form()
        if form is not None:
            try:
                from System import Action  # type: ignore

                def _set_top() -> None:
                    form.TopMost = on_top

                if form.InvokeRequired:
                    form.Invoke(Action(_set_top))
                else:
                    _set_top()
            except Exception:
                pass
        hwnd = self._get_hwnd()
        if hwnd:
            try:
                HWND_TOPMOST = ctypes.c_void_p(-1)
                HWND_NOTOPMOST = ctypes.c_void_p(-2)
                user32.SetWindowPos(
                    wintypes.HWND(hwnd),
                    HWND_TOPMOST if on_top else HWND_NOTOPMOST,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
            except Exception:
                pass

    def _bring_to_front(self) -> None:
        form = self._get_winforms_form()
        if form is None:
            return
        want_top = bool(self._data.get("meta", {}).get("always_on_top", DEFAULT_ALWAYS_ON_TOP))
        try:
            from System import Action  # type: ignore

            def _activate() -> None:
                form.Show()
                form.TopMost = True
                form.Activate()
                if not want_top:
                    form.TopMost = False

            if form.InvokeRequired:
                form.Invoke(Action(_activate))
            else:
                _activate()
        except Exception:
            pass

    def _dispose_tray(self) -> None:
        ni = self._tray_icon
        self._tray_icon = None
        if ni is not None:
            form = self._get_winforms_form()
            try:
                from System import Action  # type: ignore

                def _cleanup() -> None:
                    try:
                        ni.Visible = False
                        ni.Dispose()
                    except Exception:
                        pass

                if form is not None and form.InvokeRequired:
                    form.Invoke(Action(_cleanup))
                else:
                    _cleanup()
            except Exception:
                try:
                    ni.Visible = False
                    ni.Dispose()
                except Exception:
                    pass
        if self._tray_hicon is not None:
            try:
                user32.DestroyIcon(wintypes.HANDLE(int(self._tray_hicon.ToInt64())))
            except Exception:
                pass
            self._tray_hicon = None

    def _init_native_window_once(self) -> None:
        if self._dwm_initialized:
            return
        hwnd = self._get_hwnd()
        if not hwnd:
            return
        self._dwm_initialized = True
        self._set_form_black_for_dwm_alpha()
        hide_from_taskbar_win32(hwnd)
        meta = self._data.get("meta", {})
        op = int(meta.get("glass_opacity", DEFAULT_GLASS_OPACITY))
        frost = bool(meta.get("frost_blur", DEFAULT_FROST_BLUR))
        on_top = bool(meta.get("always_on_top", DEFAULT_ALWAYS_ON_TOP))
        self._last_backdrop = 3 if (frost and 0 < op < 100) else 1
        init_win11_transparent_rounded(hwnd, op, frost)
        self._apply_always_on_top(on_top)
        self._clamp_current_window()
        self._init_tray_icon()

    def _get_scale(self) -> float:
        form = self._get_winforms_form()
        if form is not None:
            try:
                sc = float(getattr(form, "_scale", 1.0) or 1.0)
                if sc > 0:
                    return sc
            except Exception:
                pass
        return 1.0

    def _get_window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        if not hwnd:
            return None
        r = RECT()
        if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
            return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)
        return None

    def _set_window_rect_clamped(
        self,
        hwnd: int,
        x: int,
        y: int,
        w: int,
        h: int,
        wa: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int, int, int]:
        if wa is None:
            wa = get_work_area_for_hwnd(hwnd)
        cx, cy, cw, ch = clamp_rect_to_work_area(x, y, w, h, wa)
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            0,
            int(cx),
            int(cy),
            int(cw),
            int(ch),
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
        return cx, cy, cw, ch

    def _clamp_current_window(self) -> None:
        hwnd = self._get_hwnd()
        if not hwnd:
            return
        cur = self._get_window_rect(hwnd)
        if not cur:
            return
        x, y, w, h = cur
        wa = get_work_area_for_hwnd(hwnd)
        cx, cy, cw, ch = clamp_rect_to_work_area(x, y, w, h, wa)
        if (cx, cy, cw, ch) != (x, y, w, h):
            user32.SetWindowPos(
                wintypes.HWND(hwnd), 0, cx, cy, cw, ch, SWP_NOZORDER | SWP_NOACTIVATE
            )

    def _update_backdrop_if_needed(self, opacity_pct: int, frost_blur: bool) -> None:
        """Safe, non-blocking Win11 official DWMWA_SYSTEMBACKDROP_TYPE switch (no form.Invoke!)."""
        target = 3 if (frost_blur and 0 < int(opacity_pct) < 100) else 1
        if target == self._last_backdrop:
            return
        hwnd = self._get_hwnd()
        if not hwnd:
            return
        self._last_backdrop = target
        try:
            sb = ctypes.c_int(target)
            dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 38, ctypes.byref(sb), ctypes.sizeof(sb))
        except Exception:
            pass

    def _schedule_memory_trim(self, delay_sec: float = 2.5) -> None:
        if self._trim_timer is not None:
            try:
                self._trim_timer.cancel()
            except Exception:
                pass
            self._trim_timer = None

        def _do_trim() -> None:
            if not self._expanded and not self._interacting:
                trim_process_tree_memory()

        t = threading.Timer(delay_sec, _do_trim)
        t.daemon = True
        self._trim_timer = t
        t.start()

    def _schedule_initial_dwm(self) -> None:
        def _worker() -> None:
            time.sleep(0.05)
            self._init_native_window_once()
            try:
                py_exe = Path(sys.executable)
                console_py = py_exe.with_name("python.exe")
                kairo_sync.write_runtime_pointer(
                    data_file=DATA_FILE,
                    app_dir=APP_DIR,
                    python_exe=str(console_py if console_py.exists() else py_exe),
                )
            except Exception:
                pass
            self._start_file_watcher()
            self._syncer.start()
            self._schedule_memory_trim(4.0)
        threading.Thread(target=_worker, daemon=True).start()

    def _attach_window(self, window: webview.Window) -> None:
        self._window = window

    # ---------------- Public JS-Bridge Methods ----------------

    def get_data(self) -> dict[str, Any]:
        with self._lock:
            self._data.setdefault("meta", {})["auto_start"] = get_auto_start_enabled()
            return self._data

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Persist settings (language, auto_start, always_on_top, close_action) and apply native Windows hooks."""
        if not isinstance(patch, dict):
            return {"ok": False, "message": "Invalid settings"}
        err_msg = ""
        lang_changed = False
        top_changed = False
        want_top = DEFAULT_ALWAYS_ON_TOP
        with self._lock:
            meta = self._data.setdefault("meta", {})
            if "language" in patch:
                lang = str(patch["language"])
                if lang in SUPPORTED_LANGUAGES:
                    if meta.get("language") != lang:
                        lang_changed = True
                    meta["language"] = lang
            if "close_action" in patch:
                ca = str(patch["close_action"])
                if ca in ("ask", "exit", "collapse"):
                    meta["close_action"] = ca
            if "always_on_top" in patch:
                want_top = bool(patch["always_on_top"])
                meta["always_on_top"] = want_top
                top_changed = True
            if "auto_start" in patch:
                want = bool(patch["auto_start"])
                ok, err = set_auto_start_enabled(want)
                if not ok:
                    err_msg = err
                meta["auto_start"] = get_auto_start_enabled()
            if "sync_sources" in patch and isinstance(patch["sync_sources"], dict):
                cur_sync = meta.get("sync_sources")
                if not isinstance(cur_sync, dict):
                    cur_sync = dict(store.DEFAULT_SYNC_SOURCES)
                for sk in ("antigravity", "dsh", "inbox"):
                    if sk in patch["sync_sources"]:
                        cur_sync[sk] = bool(patch["sync_sources"][sk])
                meta["sync_sources"] = cur_sync
            merged, new_rev = store.save_ui_snapshot(
                self._data, DATA_FILE, base_revision=self._last_saved_revision
            )
            self._sync_memory_from_disk_locked(merged, new_rev)
            meta = self._data.get("meta", {})
            res_meta = {
                "language": meta.get("language", DEFAULT_LANGUAGE),
                "close_action": meta.get("close_action", DEFAULT_CLOSE_ACTION),
                "always_on_top": bool(meta.get("always_on_top", DEFAULT_ALWAYS_ON_TOP)),
                "auto_start": bool(meta.get("auto_start", False)),
                "sync_sources": dict(meta.get("sync_sources") or store.DEFAULT_SYNC_SOURCES),
                "revision": new_rev,
            }
        if top_changed:
            self._apply_always_on_top(want_top)
        if lang_changed:
            self._update_tray_language()
        sync_info = None
        fresh_data = None
        if "sync_sources" in patch:
            try:
                sync_info = self._syncer.sync_now()
                fresh = store.read_data(DATA_FILE, create_if_missing=False)
                fresh_rev = int(fresh.get("meta", {}).get("revision") or 0)
                with self._lock:
                    self._sync_memory_from_disk_locked(fresh, fresh_rev)
                    fresh_data = self._data
            except Exception:
                pass
        res: dict[str, Any] = {"ok": not bool(err_msg), "error": err_msg, **res_meta}
        if sync_info is not None:
            res["sync"] = sync_info
        if fresh_data is not None:
            res["data"] = fresh_data
        return res

    def save_all(self, new_data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged, new_rev = store.save_ui_snapshot(
                new_data, DATA_FILE, base_revision=self._last_saved_revision
            )
            self._sync_memory_from_disk_locked(merged, new_rev)
            return {"ok": True, "revision": new_rev, "data": merged}

    def set_appearance(
        self,
        hex_color: str,
        opacity_pct: int,
        persist_now: bool = True,
        frost_blur: bool | None = None,
    ) -> dict[str, Any]:
        opacity_pct = max(0, min(100, int(opacity_pct)))
        hex_color = (hex_color or DEFAULT_GLASS_COLOR).strip()
        if not hex_color.startswith("#") or len(hex_color) != 7:
            hex_color = DEFAULT_GLASS_COLOR
        with self._lock:
            meta = self._data.setdefault("meta", {})
            meta["glass_color"] = hex_color
            meta["glass_opacity"] = opacity_pct
            if frost_blur is not None:
                meta["frost_blur"] = bool(frost_blur)
            cur_frost = bool(meta.get("frost_blur", DEFAULT_FROST_BLUR))
            if persist_now:
                merged, new_rev = store.save_ui_snapshot(
                    self._data, DATA_FILE, base_revision=self._last_saved_revision
                )
                self._sync_memory_from_disk_locked(merged, new_rev)
        self._update_backdrop_if_needed(opacity_pct, cur_frost)
        return {
            "ok": True,
            "glass_color": hex_color,
            "glass_opacity": opacity_pct,
            "frost_blur": cur_frost,
        }

    def start_window_action(self, mode: str = "move") -> dict[str, Any]:
        """Native 125Hz Win32 move or 8-edge resize strictly clamped inside desktop working area."""
        mode = (mode or "move").strip().lower()
        valid_modes = {"move", "n", "s", "e", "w", "ne", "nw", "se", "sw"}
        if mode not in valid_modes:
            return {"ok": False}
        if mode != "move" and not self._expanded:
            return {"ok": False}
        if self._interacting:
            return {"ok": False}

        hwnd = self._get_hwnd()
        if not hwnd:
            return {"ok": False}
        rect = self._get_window_rect(hwnd)
        if not rect:
            return {"ok": False}

        pt0 = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt0)):
            return {"ok": False}

        start_x, start_y, start_w, start_h = rect
        start_cx, start_cy = int(pt0.x), int(pt0.y)
        scale = self._get_scale()
        min_w = max(240, int(round(MIN_PANEL_W * scale)))
        min_h = max(280, int(round(MIN_PANEL_H * scale)))
        start_wa = get_work_area_for_hwnd(hwnd)

        self._interacting = True

        def _loop() -> None:
            last_pt = (start_cx, start_cy)
            final_w, final_h = start_w, start_h
            try:
                while (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0:
                    pt = POINT()
                    if not user32.GetCursorPos(ctypes.byref(pt)):
                        break
                    cur_pt = (int(pt.x), int(pt.y))
                    if cur_pt != last_pt:
                        last_pt = cur_pt
                        dx = cur_pt[0] - start_cx
                        dy = cur_pt[1] - start_cy

                        if mode == "move":
                            wa = get_work_area_for_point(cur_pt[0], cur_pt[1])
                            nx, ny, nw, nh = clamp_rect_to_work_area(
                                start_x + dx, start_y + dy, start_w, start_h, wa
                            )
                        else:
                            wa_l, wa_t, wa_r, wa_b = start_wa
                            nx, ny, nw, nh = start_x, start_y, start_w, start_h

                            if "e" in mode:
                                max_w = max(min_w, wa_r - start_x)
                                nw = max(min_w, min(max_w, start_w + dx))
                            elif "w" in mode:
                                right = start_x + start_w
                                nx = max(wa_l, min(right - min_w, start_x + dx))
                                nw = right - nx

                            if "s" in mode:
                                max_h = max(min_h, wa_b - start_y)
                                nh = max(min_h, min(max_h, start_h + dy))
                            elif "n" in mode:
                                bottom = start_y + start_h
                                ny = max(wa_t, min(bottom - min_h, start_y + dy))
                                nh = bottom - ny

                            nx, ny, nw, nh = clamp_rect_to_work_area(nx, ny, nw, nh, start_wa)

                        final_w, final_h = nw, nh
                        user32.SetWindowPos(
                            wintypes.HWND(hwnd),
                            0,
                            int(nx),
                            int(ny),
                            int(nw),
                            int(nh),
                            SWP_NOZORDER | SWP_NOACTIVATE,
                        )
                    time.sleep(0.008)
            finally:
                self._interacting = False
                if mode != "move" and self._expanded and (final_w != start_w or final_h != start_h):
                    log_w = max(MIN_PANEL_W, int(round(final_w / scale)))
                    log_h = max(MIN_PANEL_H, int(round(final_h / scale)))
                    with self._lock:
                        meta = self._data.setdefault("meta", {})
                        meta["panel_width"] = log_w
                        meta["panel_height"] = log_h
                        merged, new_rev = store.save_ui_snapshot(
                            self._data, DATA_FILE, base_revision=self._last_saved_revision
                        )
                        self._sync_memory_from_disk_locked(merged, new_rev)

        threading.Thread(target=_loop, daemon=True).start()
        return {"ok": True}

    def set_expanded(self, expand: bool) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        expand = bool(expand)
        if expand == self._expanded:
            return {"ok": True, "expanded": self._expanded}

        hwnd = self._get_hwnd()
        scale = self._get_scale()
        with self._lock:
            meta = self._data.get("meta", {})
            saved_pw = max(MIN_PANEL_W, int(meta.get("panel_width", PANEL_W)))
            saved_ph = max(MIN_PANEL_H, int(meta.get("panel_height", PANEL_H)))

        target_log_w, target_log_h = (saved_pw, saved_ph) if expand else (PILL_W, PILL_H)
        target_phys_w = int(round(target_log_w * scale))
        target_phys_h = int(round(target_log_h * scale))

        self._expanded = expand
        if expand and self._trim_timer is not None:
            try:
                self._trim_timer.cancel()
            except Exception:
                pass
            self._trim_timer = None
        try:
            if hwnd:
                wa = get_work_area_for_hwnd(hwnd)
                cur = self._get_window_rect(hwnd)
                if cur:
                    cur_x, cur_y, cur_w, _ = cur
                    center_x = cur_x + cur_w // 2
                    new_x = center_x - target_phys_w // 2
                    new_y = cur_y
                else:
                    new_x = (wa[0] + wa[2] - target_phys_w) // 2
                    new_y = wa[1] + int(round(TOP_MARGIN * scale))
                self._set_window_rect_clamped(hwnd, new_x, new_y, target_phys_w, target_phys_h, wa)
            else:
                self._window.resize(target_log_w, target_log_h)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not expand:
            self._schedule_memory_trim(2.5)
        return {"ok": True, "expanded": self._expanded}

    def snap_top_center(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        hwnd = self._get_hwnd()
        scale = self._get_scale()
        if hwnd:
            wa = get_work_area_for_hwnd(hwnd)
            cur = self._get_window_rect(hwnd)
            w = cur[2] if cur else int(round((PANEL_W if self._expanded else PILL_W) * scale))
            h = cur[3] if cur else int(round((PANEL_H if self._expanded else PILL_H) * scale))
            nx = (wa[0] + wa[2] - w) // 2
            ny = wa[1] + int(round(TOP_MARGIN * scale))
            self._set_window_rect_clamped(hwnd, nx, ny, w, h, wa)
            return {"ok": True}
        self._screen_w, _ = self._detect_screen_size()
        w = PANEL_W if self._expanded else PILL_W
        self._window.move((self._screen_w - w) // 2, TOP_MARGIN)
        return {"ok": True}

    def open_link(self, target: str, link_type: str = "auto") -> dict[str, Any]:
        target = (target or "").strip()
        if not target:
            return {"ok": False, "message": "链接为空"}
        try:
            is_web = link_type == "url" or target.lower().startswith(("http://", "https://"))
            if is_web:
                webbrowser.open(target)
                return {"ok": True, "message": "已在浏览器打开"}

            path_str = target[8:] if target.lower().startswith("file:///") else target
            p = Path(os.path.expandvars(path_str)).expanduser()
            if not p.exists():
                return {"ok": False, "message": f"找不到本地路径：{p.name}"}
            os.startfile(str(p))  # type: ignore[attr-defined]
            return {"ok": True, "message": f"已打开：{p.name}"}
        except Exception as exc:
            return {"ok": False, "message": f"打开失败：{exc}"}

    def pick_local_path(self, mode: str = "file") -> dict[str, Any]:
        if not self._window:
            return {"ok": False, "path": ""}
        self._picking_dialog = True
        try:
            dlg_type = webview.FileDialog.FOLDER if mode == "folder" else webview.FileDialog.OPEN
            res = self._window.create_file_dialog(dlg_type)
            if not res:
                return {"ok": False, "path": ""}
            chosen = res[0] if isinstance(res, (list, tuple)) else str(res)
            p = Path(chosen)
            return {"ok": True, "path": str(p), "label": p.name or str(p)}
        except Exception as exc:
            return {"ok": False, "path": "", "message": str(exc)}
        finally:
            self._picking_dialog = False

    def open_data_folder(self) -> dict[str, Any]:
        try:
            os.startfile(str(APP_DIR))  # type: ignore[attr-defined]
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def set_task_status(
        self, task_id: str, status: str, date_str: str = "", summary: str = ""
    ) -> dict[str, Any]:
        try:
            res = store.set_task_status(
                data_file=DATA_FILE,
                task_id=str(task_id),
                status=str(status),
                date_str=str(date_str) or None,
                summary=summary if summary else None,
            )
            fresh = store.read_data(DATA_FILE, create_if_missing=False)
            with self._lock:
                self._sync_memory_from_disk_locked(fresh, res["revision"])
            return {"ok": True, "data": fresh, "revision": res["revision"]}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def request_task_retry(self, task_id: str, date_str: str = "") -> dict[str, Any]:
        try:
            res = store.request_retry(
                data_file=DATA_FILE,
                task_id=str(task_id),
                date_str=str(date_str) or None,
            )
            fresh = store.read_data(DATA_FILE, create_if_missing=False)
            with self._lock:
                self._sync_memory_from_disk_locked(fresh, res["revision"])
            return {"ok": True, "mode": "retry_queued", "data": fresh, "revision": res["revision"]}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def sync_sources_now(self) -> dict[str, Any]:
        """Manually rescan local Agent schedule sources and ingest any pending inbox reports."""
        try:
            info = self._syncer.sync_now()
            fresh = store.read_data(DATA_FILE, create_if_missing=False)
            fresh_rev = int(fresh.get("meta", {}).get("revision") or 0)
            with self._lock:
                self._sync_memory_from_disk_locked(fresh, fresh_rev)
                payload = self._data
            return {"ok": True, "sync": info, "data": payload, "revision": fresh_rev}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_inbox_folder(self) -> dict[str, Any]:
        try:
            idir = kairo_sync.global_inbox_dir()
            idir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(idir))  # type: ignore[attr-defined]
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_skill_folder(self) -> dict[str, Any]:
        try:
            sdir = APP_DIR / "skills" / "kairo-report"
            target = sdir if sdir.exists() else APP_DIR
            os.startfile(str(target))  # type: ignore[attr-defined]
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def install_agent_skill(self) -> dict[str, Any]:
        try:
            res = kairo_installer.install_kairo_skill()
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc), "installed_to": [], "targets": []}

    def uninstall_agent_skill(self) -> dict[str, Any]:
        try:
            res = kairo_installer.uninstall_kairo_skill()
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc), "removed_from": [], "targets": []}

    def open_task_log(self, log_file: str) -> dict[str, Any]:
        try:
            p = store.resolve_log_path(str(log_file or ""), DATA_FILE)
            if p is None or not p.exists():
                return {"ok": False, "message": "Log file not found"}
            os.startfile(str(p))  # type: ignore[attr-defined]
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def get_sync_board_info(self) -> dict[str, Any]:
        py_exe = Path(sys.executable)
        console_py = py_exe.with_name("python.exe")
        py_cmd = str(console_py if console_py.exists() else py_exe)
        report_script = str(APP_DIR / "kairo_report.py")
        inbox_dir = str(kairo_sync.global_inbox_dir())
        skill_dir = str(APP_DIR / "skills" / "kairo-report")
        sync_info = self._syncer.get_last_sync_info()

        cli_example = (
            f'"{py_cmd}" "{report_script}" '
            '--title "每日自动备份" --tool Antigravity --status done --summary "备份完成"'
        )
        inbox_json_example = json.dumps(
            {
                "title": "每日自动备份",
                "tool": "Antigravity",
                "status": "done",
                "summary": "备份完成，共 42 条会话",
            },
            ensure_ascii=False,
            indent=2,
        )
        prompt_templates = {
            "zh-CN": (
                f"任务执行结束后，请向 Kairo 桌面看板汇报本次结果（无需 MCP）：\n"
                f"运行命令：\"{py_cmd}\" \"{report_script}\" --title \"<任务名称>\" --tool \"<工具名>\" "
                f"--status <done|failed> --summary \"<一句话结果摘要>\"\n"
                f"或直接往目录 \"{inbox_dir}\" 写入一个 .json 文件，包含 title、tool、status、summary 字段。"
            ),
            "zh-TW": (
                f"任務執行結束後，請向 Kairo 桌面看板回報本次結果（無需 MCP）：\n"
                f"執行指令：\"{py_cmd}\" \"{report_script}\" --title \"<任務名稱>\" --tool \"<工具名>\" "
                f"--status <done|failed> --summary \"<一句話結果摘要>\"\n"
                f"或直接往目錄 \"{inbox_dir}\" 寫入一個 .json 檔，包含 title、tool、status、summary 欄位。"
            ),
            "en": (
                f"After finishing this scheduled task, report the outcome to my Kairo desktop board (no MCP needed):\n"
                f"Run: \"{py_cmd}\" \"{report_script}\" --title \"<task title>\" --tool \"<agent name>\" "
                f"--status <done|failed> --summary \"<one-line summary>\"\n"
                f"Or drop a .json file into \"{inbox_dir}\" with title, tool, status, and summary fields."
            ),
            "ja": (
                f"この定期タスク完了後、Kairo デスクトップボードへ結果を報告してください（MCP 不要）：\n"
                f"実行: \"{py_cmd}\" \"{report_script}\" --title \"<タスク名>\" --tool \"<ツール名>\" "
                f"--status <done|failed> --summary \"<結果の一言要約>\"\n"
                f"または \"{inbox_dir}\" に title・tool・status・summary を含む .json ファイルを保存してください。"
            ),
            "ko": (
                f"이 예약 작업이 끝나면 Kairo 데스크톱 보드에 결과를 보고해 주세요 (MCP 불필요):\n"
                f"실행: \"{py_cmd}\" \"{report_script}\" --title \"<작업 이름>\" --tool \"<도구 이름>\" "
                f"--status <done|failed> --summary \"<한 줄 요약>\"\n"
                f"또는 \"{inbox_dir}\" 폴더에 title, tool, status, summary가 담긴 .json 파일을 저장하세요."
            ),
        }
        return {
            "ok": True,
            "sync": sync_info,
            "skill_targets": kairo_installer.detect_agent_skill_targets(),
            "inbox_dir": inbox_dir,
            "skill_dir": skill_dir,
            "report_script": report_script,
            "cli_example": cli_example,
            "inbox_json_example": inbox_json_example,
            "prompt_templates": prompt_templates,
        }

    def close_app(self) -> None:
        self._stop_file_watcher()
        self._dispose_tray()
        if self._window:
            self._window.destroy()


def main() -> None:
    mutex_handle = acquire_single_instance_mutex()
    if mutex_handle is None:
        signal_existing_instance()
        return

    wake_event = kernel32.CreateEventW(None, False, False, WAKE_EVENT_NAME)
    stop_wake = threading.Event()

    api = IslandAPI()
    start_x = max(8, (api._screen_w - PILL_W) // 2)

    window = webview.create_window(
        title=WINDOW_TITLE,
        url=UI_FILE.as_uri(),
        js_api=api,
        width=PILL_W,
        height=PILL_H,
        x=start_x,
        y=TOP_MARGIN,
        min_size=(220, 36),
        resizable=False,
        frameless=True,
        easy_drag=False,
        shadow=False,
        on_top=bool(api._data.get("meta", {}).get("always_on_top", DEFAULT_ALWAYS_ON_TOP)),
        transparent=True,
        background_color="#000000",
        text_select=True,
    )
    api._attach_window(window)

    def _wake_listener() -> None:
        if not wake_event:
            return
        while not stop_wake.is_set():
            res = kernel32.WaitForSingleObject(wake_event, 400)
            if stop_wake.is_set():
                break
            if res == WAIT_OBJECT_0:
                api._bring_to_front()
                try:
                    window.evaluate_js("window.__islandSetExpanded && window.__islandSetExpanded(true)")
                except Exception:
                    pass

    threading.Thread(target=_wake_listener, daemon=True).start()

    def on_loaded() -> None:
        api._schedule_initial_dwm()

    def on_deactivated() -> None:
        if api._picking_dialog:
            return
        pinned = bool(api._data.get("meta", {}).get("pin_expanded", False))
        if api._expanded and not pinned:
            try:
                window.evaluate_js("window.__islandAutoCollapse && window.__islandAutoCollapse()")
            except Exception:
                pass

    def on_closing() -> None:
        stop_wake.set()
        api._stop_file_watcher()
        api._dispose_tray()

    window.events.loaded += on_loaded
    try:
        window.events.closing += on_closing
    except Exception:
        pass
    try:
        window.events.deactivated += on_deactivated
    except Exception:
        pass

    try:
        webview.start(gui="edgechromium", debug=("--debug" in sys.argv))
    finally:
        stop_wake.set()
        api._stop_file_watcher()
        api._dispose_tray()
        if wake_event:
            kernel32.CloseHandle(wake_event)
        kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    main()
