"""Typed ctypes bindings for the Win32 calls used by the Erebus native engine (no third-party modules).

Every function gets explicit argtypes/restype so 64-bit handles and addresses are never truncated.
On non-Windows platforms the module imports fine and `AVAILABLE` is False (unit tests use fakes).
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

AVAILABLE = sys.platform == "win32"

# access rights
PROCESS_TERMINATE = 0x0001
PROCESS_CREATE_THREAD = 0x0002
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
PROCESS_ENGINE_RIGHTS = (PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE
                         | PROCESS_QUERY_INFORMATION | SYNCHRONIZE)

# memory
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
MEM_FREE = 0x10000
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE = 0x10
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100
READABLE_PROTECTIONS = (PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY, PAGE_EXECUTE_READ,
                        PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY)
EXECUTABLE_PROTECTIONS = (PAGE_EXECUTE, PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY)

STILL_ACTIVE = 259
INFINITE = 0xFFFFFFFF
LIST_MODULES_ALL = 0x03
WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_HOTKEY = 0x0100, 0x0101, 0x0102, 0x0312


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("PartitionId", wintypes.WORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


class MODULEINFO(ctypes.Structure):
    _fields_ = [("lpBaseOfDll", ctypes.c_void_p), ("SizeOfImage", wintypes.DWORD), ("EntryPoint", ctypes.c_void_p)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM) if AVAILABLE else None


def _bind(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


if AVAILABLE:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    SIZE_T = ctypes.c_size_t
    LPVOID = ctypes.c_void_p
    OpenProcess = _bind(kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    CloseHandle = _bind(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    ReadProcessMemory = _bind(kernel32, "ReadProcessMemory", wintypes.BOOL, wintypes.HANDLE, LPVOID, LPVOID, SIZE_T,
                              ctypes.POINTER(SIZE_T))
    WriteProcessMemory = _bind(kernel32, "WriteProcessMemory", wintypes.BOOL, wintypes.HANDLE, LPVOID, LPVOID, SIZE_T,
                               ctypes.POINTER(SIZE_T))
    VirtualAllocEx = _bind(kernel32, "VirtualAllocEx", LPVOID, wintypes.HANDLE, LPVOID, SIZE_T, wintypes.DWORD,
                           wintypes.DWORD)
    VirtualFreeEx = _bind(kernel32, "VirtualFreeEx", wintypes.BOOL, wintypes.HANDLE, LPVOID, SIZE_T, wintypes.DWORD)
    VirtualProtectEx = _bind(kernel32, "VirtualProtectEx", wintypes.BOOL, wintypes.HANDLE, LPVOID, SIZE_T,
                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    VirtualQueryEx = _bind(kernel32, "VirtualQueryEx", SIZE_T, wintypes.HANDLE, LPVOID,
                           ctypes.POINTER(MEMORY_BASIC_INFORMATION), SIZE_T)
    FlushInstructionCache = _bind(kernel32, "FlushInstructionCache", wintypes.BOOL, wintypes.HANDLE, LPVOID, SIZE_T)
    GetExitCodeProcess = _bind(kernel32, "GetExitCodeProcess", wintypes.BOOL, wintypes.HANDLE,
                               ctypes.POINTER(wintypes.DWORD))
    GetProcessTimes = _bind(kernel32, "GetProcessTimes", wintypes.BOOL, wintypes.HANDLE,
                            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME))
    CreateRemoteThread = _bind(kernel32, "CreateRemoteThread", wintypes.HANDLE, wintypes.HANDLE, LPVOID, SIZE_T,
                               LPVOID, LPVOID, wintypes.DWORD, LPVOID)
    WaitForSingleObject = _bind(kernel32, "WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    QueryFullProcessImageNameW = _bind(kernel32, "QueryFullProcessImageNameW", wintypes.BOOL, wintypes.HANDLE,
                                       wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))

    EnumProcessModulesEx = _bind(psapi, "EnumProcessModulesEx", wintypes.BOOL, wintypes.HANDLE,
                                 ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                 wintypes.DWORD)
    GetModuleBaseNameW = _bind(psapi, "GetModuleBaseNameW", wintypes.DWORD, wintypes.HANDLE, wintypes.HMODULE,
                               wintypes.LPWSTR, wintypes.DWORD)
    GetModuleFileNameExW = _bind(psapi, "GetModuleFileNameExW", wintypes.DWORD, wintypes.HANDLE, wintypes.HMODULE,
                                 wintypes.LPWSTR, wintypes.DWORD)
    GetModuleInformation = _bind(psapi, "GetModuleInformation", wintypes.BOOL, wintypes.HANDLE, wintypes.HMODULE,
                                 ctypes.POINTER(MODULEINFO), wintypes.DWORD)

    EnumWindows = _bind(user32, "EnumWindows", wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
    GetClassNameW = _bind(user32, "GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    GetWindowThreadProcessId = _bind(user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND,
                                     ctypes.POINTER(wintypes.DWORD))
    GetForegroundWindow = _bind(user32, "GetForegroundWindow", wintypes.HWND)
    IsWindow = _bind(user32, "IsWindow", wintypes.BOOL, wintypes.HWND)
    PostMessageW = _bind(user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                         wintypes.LPARAM)
    SendMessageW = _bind(user32, "SendMessageW", wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                         wintypes.LPARAM)
    RegisterHotKey = _bind(user32, "RegisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT,
                           wintypes.UINT)
    UnregisterHotKey = _bind(user32, "UnregisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    PeekMessageW = _bind(user32, "PeekMessageW", wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                         wintypes.UINT, wintypes.UINT, wintypes.UINT)
    GetMessageW = _bind(user32, "GetMessageW", wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                        wintypes.UINT, wintypes.UINT)
    PostThreadMessageW = _bind(user32, "PostThreadMessageW", wintypes.BOOL, wintypes.DWORD, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPARAM)
    GetCurrentThreadId = _bind(kernel32, "GetCurrentThreadId", wintypes.DWORD)
else:  # pragma: no cover - non-Windows import guard
    kernel32 = user32 = psapi = None


def last_error() -> int:
    return ctypes.get_last_error() if AVAILABLE else 0


def enum_windows(class_name: str | None = None) -> list[int]:
    """Top-level window handles, optionally filtered by window class."""
    if not AVAILABLE:
        return []
    found: list[int] = []
    buf = ctypes.create_unicode_buffer(256)

    def _cb(hwnd, _lparam):
        if class_name is None:
            found.append(hwnd)
        elif GetClassNameW(hwnd, buf, 256) and buf.value == class_name:
            found.append(hwnd)
        return True

    EnumWindows(WNDENUMPROC(_cb), 0)
    return found


def pid_of_window(hwnd: int) -> int:
    if not AVAILABLE:
        return 0
    pid = wintypes.DWORD()
    GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value
