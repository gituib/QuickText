"""目录变更监听：Windows ReadDirectoryChangesW 递归监听多个根目录。

只在后台线程收到系统通知，不主动遍历磁盘；变更以信号交给 FileIndex 增量更新。
"""
import ctypes
import os
import sys
from ctypes import wintypes

from PySide6.QtCore import QThread, Signal

_WIN = sys.platform == "win32"
if _WIN:
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    FILE_LIST_DIRECTORY = 0x0001
    FILE_SHARE_ALL = 0x0001 | 0x0002 | 0x0004
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_FLAG_OVERLAPPED = 0x40000000
    FILE_NOTIFY_CHANGE_FILE_NAME = 0x001
    FILE_NOTIFY_CHANGE_DIR_NAME = 0x002
    FILE_NOTIFY_CHANGE_SIZE = 0x008
    FILE_NOTIFY_CHANGE_LAST_WRITE = 0x010
    FILE_SHARE_FILTER = (FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_DIR_NAME
                         | FILE_NOTIFY_CHANGE_SIZE | FILE_NOTIFY_CHANGE_LAST_WRITE)
    WAIT_OBJECT_0 = 0
    WAIT_TIMEOUT = 0x102
    WAIT_FAILED = 0xFFFFFFFF
    ERROR_OPERATION_ABORTED = 995
    ERROR_ACCESS_DENIED = 5
    ERROR_MORE_DATA = 234
    INVALID_HANDLE = wintypes.HANDLE(-1).value

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_void_p),
                    ("InternalHigh", ctypes.c_void_p),
                    ("Offset", wintypes.DWORD),
                    ("OffsetHigh", wintypes.DWORD),
                    ("hEvent", wintypes.HANDLE)]

    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL,
                                       wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.ReadDirectoryChangesW.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
        ctypes.c_void_p, ctypes.POINTER(OVERLAPPED), ctypes.c_void_p]
    _kernel32.ReadDirectoryChangesW.restype = wintypes.BOOL
    _kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED),
                                              ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    _kernel32.GetOverlappedResult.restype = wintypes.BOOL
    _kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                                 wintypes.BOOL, wintypes.DWORD]
    _kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
    _kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.CancelIoEx.restype = wintypes.BOOL
    _kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.ResetEvent.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _BUF_SIZE = 64 * 1024
    _ACTIONS = {1: "added", 2: "removed", 3: "modified", 4: "renamed_old", 5: "renamed_new"}


class DirWatchThread(QThread):
    """递归监听根目录，changes 信号内容为 [(action, 绝对路径), ...]。"""

    changes = Signal(object)
    overflow = Signal()

    def __init__(self, roots, parent=None):
        super().__init__(parent)
        self.roots = list(roots)
        self._stop = False
        self._handles = []
        self._events = []
        self._overlaps = []
        self._buffers = []

    def stop(self):
        self._stop = True
        if _WIN:
            for handle in self._handles:
                _kernel32.CancelIoEx(handle, None)
        self.requestInterruption()

    def _cleanup(self):
        if not _WIN:
            return
        for event in self._events:
            if event and event != INVALID_HANDLE:
                _kernel32.CloseHandle(event)
        for handle in self._handles:
            if handle and handle != INVALID_HANDLE:
                _kernel32.CloseHandle(handle)
        self._handles = []
        self._events = []
        self._overlaps = []
        self._buffers = []

    def _open(self, root):
        handle = _kernel32.CreateFileW(
            root, FILE_LIST_DIRECTORY, FILE_SHARE_ALL, None, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED, None)
        if handle is None or handle in (INVALID_HANDLE, 0, -1):
            return None
        event = _kernel32.CreateEventW(None, True, False, None)
        if event is None or event in (INVALID_HANDLE, 0, -1):
            _kernel32.CloseHandle(handle)
            return None
        overlap = OVERLAPPED()
        overlap.hEvent = event
        buf = ctypes.create_string_buffer(_BUF_SIZE)
        if not _kernel32.ReadDirectoryChangesW(
                handle, buf, _BUF_SIZE, True, FILE_SHARE_FILTER, None,
                ctypes.byref(overlap), None):
            _kernel32.CloseHandle(event)
            _kernel32.CloseHandle(handle)
            return None
        return handle, event, overlap, buf

    def _parse(self, root, buf, size):
        result = []
        offset = 0
        data = buf.raw
        while offset + 12 <= size:
            next_offset = int.from_bytes(data[offset:offset + 4], "little")
            action = int.from_bytes(data[offset + 4:offset + 8], "little")
            name_len = int.from_bytes(data[offset + 8:offset + 12], "little")
            if name_len:
                name = data[offset + 12:offset + 12 + name_len].decode("utf-16-le", "ignore")
                result.append((_ACTIONS.get(action, "modified"),
                               os.path.join(root, name)))
            if not next_offset:
                break
            offset += next_offset
        return result

    def run(self):
        if not _WIN:
            return
        for root in self.roots:
            opened = self._open(root)
            if opened:
                handle, event, overlap, buf = opened
                self._handles.append(handle)
                self._events.append(event)
                self._overlaps.append(overlap)
                self._buffers.append(buf)
        if not self._handles:
            return
        count = len(self._handles)
        handles_array = (wintypes.HANDLE * count)(*self._events)
        while not self._stop and not self.isInterruptionRequested():
            wait = _kernel32.WaitForMultipleObjects(count, handles_array, False, 1000)
            if wait == WAIT_TIMEOUT:
                continue
            if wait == WAIT_FAILED:
                break
            idx = wait - WAIT_OBJECT_0
            if idx < 0 or idx >= count:
                break
            handle = self._handles[idx]
            overlap = self._overlaps[idx]
            buf = self._buffers[idx]
            bytes_returned = wintypes.DWORD(0)
            ok = _kernel32.GetOverlappedResult(handle, ctypes.byref(overlap),
                                               ctypes.byref(bytes_returned), True)
            err = ctypes.get_last_error() if not ok else 0
            if err == ERROR_OPERATION_ABORTED:
                break
            if ok or err == ERROR_MORE_DATA:
                # ERROR_MORE_DATA = 缓冲区溢出：缓冲里的部分数据仍有效，照常解析；
                # 溢出期间丢失的变更由 FileIndex 的定时重扫兜底。
                if not bytes_returned.value:
                    self.overflow.emit()
                    break
                changes = self._parse(self.roots[idx], buf, bytes_returned.value)
                if changes:
                    self.changes.emit(changes)
            # 事件是 manual-reset 且全程不复位：必须在重挂前复位，
            # 否则旧信号会让 WaitForMultipleObjects 立即返回、
            # GetOverlappedResult 反复返回已完成的操作 → 紧密空转 100% CPU。
            _kernel32.ResetEvent(self._events[idx])
            if not _kernel32.ReadDirectoryChangesW(
                    handle, buf, _BUF_SIZE, True, FILE_SHARE_FILTER, None,
                    ctypes.byref(overlap), None):
                # 重挂失败（如目录被删除、句柄失效）：退出线程，绝不能空转
                break
        self._cleanup()
