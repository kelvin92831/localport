"""Win32 TCP owner tables and cooperative window close requests."""

import ctypes
from contextlib import contextmanager
import socket
import struct

from .backends import Listener, LocalportError


def parse_table(data, family):
    count, = struct.unpack_from("<I", data)
    ipv4 = family == socket.AF_INET
    row = struct.Struct("<I4sIIII" if ipv4 else "<16sII16sIIII")
    for index in range(count):
        fields = row.unpack_from(data, 4 + index * row.size)
        if ipv4:
            _, address, port, _, _, pid = fields
            scope = 0
        else:
            address, scope, port, _, _, _, _, pid = fields
        host = socket.inet_ntop(family, address)
        if scope:
            host += f"%{socket.ntohl(scope)}"
        yield Listener(host, socket.ntohs(port & 0xffff), pid or None)


def listeners():
    from ctypes import wintypes as w

    get_table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    get_table.argtypes = [w.LPVOID, ctypes.POINTER(w.DWORD), w.BOOL, w.ULONG, ctypes.c_int, w.ULONG]
    get_table.restype = w.DWORD
    for family in (socket.AF_INET, socket.AF_INET6):
        size = w.DWORD()
        buffer = None
        for _ in range(5):
            status = get_table(buffer, ctypes.byref(size), False, family, 3, 0)
            if status == 0:
                yield from parse_table(buffer, family)
                break
            if status != 122:  # ERROR_INSUFFICIENT_BUFFER
                raise ctypes.WinError(status)
            buffer = ctypes.create_string_buffer(size.value)
        else:
            raise LocalportError("The Windows TCP table changed too quickly. Try again.")


@contextmanager
def stop_request(pid):
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.WaitForSingleObject.restype = w.DWORD
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())

    def verify_alive():
        status = kernel.WaitForSingleObject(handle, 0)
        if status == 0:
            raise ProcessLookupError(f"PID {pid} has exited.")
        if status != 258:  # WAIT_TIMEOUT means the process is still running.
            raise ctypes.WinError(ctypes.get_last_error())

    def request():
        verify_alive()
        close_windows(pid, verify_alive)

    try:
        verify_alive()
        yield request
    finally:
        kernel.CloseHandle(handle)


def close_windows(pid, verify_alive):
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [callback_type, w.LPARAM]
    user.EnumWindows.restype = w.BOOL
    user.IsWindowVisible.argtypes = [w.HWND]
    user.IsWindowVisible.restype = w.BOOL
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    user.GetWindowThreadProcessId.restype = w.DWORD
    user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user.PostMessageW.restype = w.BOOL
    windows = []

    def belongs_to_target(window):
        owner = w.DWORD()
        return user.GetWindowThreadProcessId(window, ctypes.byref(owner)) and owner.value == pid

    @callback_type
    def collect(window, _):
        if user.IsWindowVisible(window) and belongs_to_target(window):
            windows.append(window)
        return True

    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    sent = 0
    for window in windows:
        verify_alive()
        if belongs_to_target(window):
            if not user.PostMessageW(window, 0x0010, 0, 0):  # WM_CLOSE
                raise ctypes.WinError(ctypes.get_last_error())
            sent += 1
    if not sent:
        raise LocalportError(
            f"PID {pid} has no visible window on this desktop. "
            "Use Ctrl+C in its own terminal or the application's shutdown command."
        )
