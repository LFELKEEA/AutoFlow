# -*- coding: utf-8 -*-
"""系统托盘图标：零第三方依赖（ctypes 调用 Shell_NotifyIconW）。

提供：
- 托盘图标 + 悬停提示
- 左键/双击图标：打开界面
- 右键菜单：打开界面 / 退出程序
- 气泡通知（例如"已转入后台运行"）

全部在独立线程里完成，窗口消息循环也跑在该线程。
"""

import ctypes
import os
import threading
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x1
NIF_ICON = 0x2
NIF_TIP = 0x4
NIF_INFO = 0x10
NIF_GUID = 0x20
NIIF_INFO = 0x1
NIIF_NOSOUND = 0x10

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
LR_DEFAULTSIZE = 0x40

MF_STRING = 0x0
MF_SEPARATOR = 0x800
TPM_RIGHTBUTTON = 0x2
TPM_RETURNCMD = 0x100

IDI_APPLICATION = 32512

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def guid_from_string(s):
    """'{XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}' -> GUID 结构。"""
    t = (s or "").strip().strip("{}")
    a, b, c, d, e = t.split("-")
    g = GUID()
    g.Data1 = int(a, 16)
    g.Data2 = int(b, 16)
    g.Data3 = int(c, 16)
    tail = bytes.fromhex(d + e)
    for i, v in enumerate(tail):
        g.Data4[i] = v
    return g


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


# 固定 GUID：让本应用的托盘图标独立于 pythonw.exe 的公共身份，
# 避免与同样用 pythonw 启动的其他程序（例如 Darkitten Launcher）共用图标。
TRAY_GUID = "{D3A7B6C2-5E41-4F8A-9C3D-2B7E1A5F0C64}"


def _setup():
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.WORD
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadIconW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR
    ]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = ctypes.c_uint
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    shell32.Shell_NotifyIconW.argtypes = [
        wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)
    ]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    shell32.ExtractIconW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT
    ]
    shell32.ExtractIconW.restype = wintypes.HANDLE


_setup()

_kernel32 = kernel32
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HANDLE


class TrayIcon:
    """在独立线程中维护一个托盘图标。"""

    def __init__(
        self, tooltip="AutoFlow", edge_path=None, on_show=None, on_quit=None, guid=None
    ):
        self.tooltip = (tooltip or "AutoFlow")[:120]
        self.edge_path = edge_path
        self.on_show = on_show
        self.on_quit = on_quit
        self._guid = guid_from_string(guid or TRAY_GUID)
        self._use_guid = True
        self.hwnd = None
        self.hicon = None
        self._owns_icon = False
        self.ready = threading.Event()
        self.failed = None
        self._thread = None
        self._wndproc_ref = None
        self._wm_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self._nid = None
        self._lock = threading.Lock()

    # ---------- 对外 ----------

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="AutoFlowTray")
        self._thread.start()
        return self

    def wait_ready(self, timeout=2.0):
        return self.ready.wait(timeout)

    def notify(self, title, text):
        """弹一个气泡通知（失败时静默忽略）。"""
        if not self.ready.is_set() or self._nid is None:
            return False
        with self._lock:
            nid = self._nid
            nid.uFlags = self._base_flags() | NIF_INFO
            nid.szInfoTitle = (title or "")[:63]
            nid.szInfo = (text or "")[:255]
            nid.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND
            try:
                ok = bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
            except Exception:
                ok = False
            nid.uFlags = self._base_flags()
            return ok

    def set_tooltip(self, text):
        if self._nid is None:
            return
        with self._lock:
            self._nid.szTip = (text or "")[:120]
            try:
                shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid))
            except Exception:
                pass

    def stop(self):
        if self.hwnd:
            try:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)

    # ---------- 内部 ----------

    def _load_icon(self):
        # 优先使用本应用自己的图标，避免被 pythonw.exe 的公共图标缓存带偏
        own = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "autoflow.ico")
        if os.path.exists(own):
            try:
                icon = user32.LoadImageW(
                    None, own, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
                )
                if icon:
                    self._owns_icon = True
                    return icon
            except Exception:
                pass
        if self.edge_path and os.path.exists(self.edge_path):
            try:
                icon = shell32.ExtractIconW(None, self.edge_path, 0)
                if icon and icon != 1:
                    return icon
            except Exception:
                pass
        try:
            return user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        except Exception:
            return None

    def _base_flags(self):
        flags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        if self._use_guid:
            flags |= NIF_GUID
        return flags

    def _make_nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = self._base_flags()
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon
        nid.szTip = self.tooltip
        nid.guidItem = self._guid
        return nid

    def _run(self):
        try:
            hinst = _kernel32.GetModuleHandleW(None)
            cls_name = "AutoFlowTrayWindow"
            wc = WNDCLASSW()
            wc.style = 0
            self._wndproc_ref = WNDPROC(self._wndproc)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.hIcon = self._load_icon()
            wc.lpszClassName = cls_name
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(
                0, cls_name, "AutoFlow", 0, 0, 0, 0, 0,
                None, None, hinst, None,
            )
            if not hwnd:
                raise OSError("CreateWindowExW 失败")
            self.hwnd = hwnd
            self.hicon = wc.hIcon
            self._nid = self._make_nid()
            added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
            if not added:
                # 通知区域可能刚随 explorer 启动，稍等重试一次
                time.sleep(0.4)
                added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
            if not added:
                # 个别环境不接受 GUID 方式，退回普通方式保证图标能出现
                self._use_guid = False
                self._nid = self._make_nid()
                added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
            if not added:
                raise OSError("Shell_NotifyIconW(NIM_ADD) 失败")
            self.ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self.failed = e
            self.ready.clear()
        finally:
            try:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            self._nid = None
            if self._owns_icon and self.hicon:
                try:
                    user32.DestroyIcon(self.hicon)
                except Exception:
                    pass
                self._owns_icon = False

    def _fire(self, cb):
        if cb is None:
            return
        try:
            cb()
        except Exception:
            pass

    def _show_menu(self):
        hwnd = self.hwnd
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        cmd = 0
        try:
            user32.AppendMenuW(menu, MF_STRING, 1, "打开界面")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, 2, "退出程序")
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None
            )
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(menu)
        if cmd == 1:
            self._fire(self.on_show)
        elif cmd == 2:
            self._fire(self.on_quit)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == self._wm_taskbar_created:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
                return 0
            if msg == WM_TRAYICON:
                low = int(lparam) & 0xFFFF
                if low in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._fire(self.on_show)
                    return 0
                if low == WM_RBUTTONUP:
                    self._show_menu()
                    return 0
                return 0
            if msg == WM_CLOSE:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    self._nid = None
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
