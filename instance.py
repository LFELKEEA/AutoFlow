# -*- coding: utf-8 -*-
"""单实例保护：Windows 命名互斥体 + 命名事件。

- 第一个实例创建互斥体和事件，并等待"激活"信号
- 再次双击 start.bat 时，第二个进程通过命名事件唤醒第一个实例的窗口后退出
- 进程退出后互斥体由系统自动释放，不会出现"关掉后再也打不开"
"""

import ctypes
import threading
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0

kernel32 = ctypes.windll.kernel32
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = [
    ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR
]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetLastError.restype = wintypes.DWORD


class SingleInstance:
    def __init__(
        self,
        mutex_name="Local\\AutoFlow_SingleInstance_v1",
        event_name="Local\\AutoFlow_Activate_v1",
    ):
        self.mutex_name = mutex_name
        self.event_name = event_name
        self.mutex = kernel32.CreateMutexW(None, False, mutex_name)
        self.already_running = kernel32.GetLastError() == ERROR_ALREADY_EXISTS
        self.event = None
        if not self.already_running:
            self.event = kernel32.CreateEventW(None, False, False, event_name)
        self._stop = threading.Event()
        self._thread = None
        self._closed = False

    def signal_existing(self, timeout=3.0):
        """唤醒已在运行的实例（刚启动时事件可能还没创建好，稍等重试）。"""
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            ev = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, self.event_name)
            if ev:
                try:
                    kernel32.SetEvent(ev)
                    return True
                finally:
                    kernel32.CloseHandle(ev)
            time.sleep(0.25)
        return False

    def start_waiting(self, callback):
        """在后台等待"再次启动"信号，收到后调用 callback。"""
        if self.already_running or not self.event:
            return
        event = self.event

        def loop():
            while not self._stop.is_set():
                r = kernel32.WaitForSingleObject(event, 500)
                if r == WAIT_OBJECT_0 and not self._stop.is_set():
                    try:
                        callback()
                    except Exception:
                        pass

        self._thread = threading.Thread(
            target=loop, daemon=True, name="AutoFlowActivate"
        )
        self._thread.start()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self.event:
            try:
                kernel32.SetEvent(self.event)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1)
        for h in (self.event, self.mutex):
            if h:
                try:
                    kernel32.CloseHandle(h)
                except Exception:
                    pass
        self.event = None
        self.mutex = None
