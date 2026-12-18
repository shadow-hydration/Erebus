"""Process & memory engine: typed, pointer-validated reads/writes over Win32 (ctypes only).

`MemoryView` holds every typed reader (ints, floats, vec3, MSVC x64 std::string / std::wstring / std::vector /
std::map) on top of one primitive, `read_bytes`. `Process` implements it with ReadProcessMemory & co.;
`BufferMemory` implements it over in-memory regions (unit tests, offline images).

Pointer hygiene: every pointer that is *followed* goes through `is_user_ptr` first
(0x10000 <= ptr <= 0x7FFFFFFFFFFF). A dirty pointer raises `InvalidPointer` (a MemoryReadError) before any
syscall, and the `try_*` helpers turn it into a default value, so garbage never reaches ReadProcessMemory.
"""
from __future__ import annotations

import ctypes
import struct
from dataclasses import dataclass
from typing import Callable, Iterator, Optional, TypeVar

from . import win32
from .errors import ClientClosedError, MemoryReadError, MemoryWriteError

USER_MIN = 0x10000
USER_MAX = 0x7FFFFFFFFFFF
MAX_STRING = 0x4000            # sanity cap for std::string lengths (characters)
MAX_VECTOR = 0x10000           # sanity cap for std::vector element counts
MAX_MAP_NODES = 0x10000        # sanity cap for std::map traversals

T = TypeVar("T")


def is_user_ptr(ptr) -> bool:
    """True when `ptr` can be a valid user-space address of a 64-bit Windows process."""
    return isinstance(ptr, int) and USER_MIN <= ptr <= USER_MAX


class InvalidPointer(MemoryReadError):
    def __init__(self, address, what: str = "pointer"):
        Exception.__init__(self, f"invalid {what} {address!r} (outside user space)")
        self.address = address


class ProcessReadError(MemoryReadError):
    def __init__(self, address: int, size: int = 0, winerror: int = 0):
        Exception.__init__(self, f"ReadProcessMemory failed at {address:#x} (+{size}), WinError {winerror}")
        self.address, self.size, self.winerror = address, size, winerror


class ProcessWriteError(MemoryWriteError):
    def __init__(self, address: int, size: int = 0, winerror: int = 0):
        Exception.__init__(self, f"WriteProcessMemory failed at {address:#x} (+{size}), WinError {winerror}")
        self.address, self.size, self.winerror = address, size, winerror


# kept for call sites that used to import pymem.exception.MemoryReadError
MemoryReadFailure = ProcessReadError


@dataclass(frozen=True)
class Vec3:
    x: float
    y: float
    z: float

    def __iter__(self):
        return iter((self.x, self.y, self.z))


@dataclass(frozen=True)
class ModuleInfo:
    name: str
    lpBaseOfDll: int
    SizeOfImage: int
    path: str = ""

    @property
    def base(self) -> int:
        return self.lpBaseOfDll

    @property
    def end(self) -> int:
        return self.lpBaseOfDll + self.SizeOfImage


@dataclass(frozen=True)
class MemoryRegion:
    BaseAddress: int
    RegionSize: int
    State: int
    Protect: int
    Type: int = 0

    @property
    def readable(self) -> bool:
        return self.State == win32.MEM_COMMIT and self.Protect in win32.READABLE_PROTECTIONS \
            and not self.Protect & win32.PAGE_GUARD

    @property
    def executable(self) -> bool:
        return self.State == win32.MEM_COMMIT and self.Protect in win32.EXECUTABLE_PROTECTIONS

    # pymem-style aliases (ported scanners)
    state = property(lambda self: self.State)
    protect = property(lambda self: self.Protect)


_S = {name: struct.Struct(fmt) for name, fmt in (
    ("u8", "<B"), ("i8", "<b"), ("u16", "<H"), ("i16", "<h"), ("u32", "<I"), ("i32", "<i"),
    ("u64", "<Q"), ("i64", "<q"), ("f32", "<f"), ("f64", "<d"), ("bool", "<?"), ("vec3", "<fff"))}


class MemoryView:
    """Typed reads/writes over `read_bytes` / `write_bytes` (implemented by subclasses)."""

    # ---- primitives (subclasses implement) ----
    def read_bytes(self, address: int, size: int) -> bytes:          # pragma: no cover - abstract
        raise NotImplementedError

    def write_bytes(self, address: int, data: bytes, size: int | None = None) -> None:  # pragma: no cover
        raise NotImplementedError

    # ---- validation ----
    @staticmethod
    def check_ptr(address, what: str = "address") -> int:
        if not is_user_ptr(address):
            raise InvalidPointer(address, what)
        return address

    def _read(self, fmt: str, address: int):
        s = _S[fmt]
        return s.unpack(self.read_bytes(self.check_ptr(address), s.size))[0]

    def _write(self, fmt: str, address: int, value) -> None:
        self.write_bytes(self.check_ptr(address), _S[fmt].pack(value))

    # ---- typed readers ----
    def read_u8(self, a): return self._read("u8", a)
    def read_i8(self, a): return self._read("i8", a)
    def read_u16(self, a): return self._read("u16", a)
    def read_i16(self, a): return self._read("i16", a)
    def read_u32(self, a): return self._read("u32", a)
    def read_i32(self, a): return self._read("i32", a)
    def read_u64(self, a): return self._read("u64", a)
    def read_i64(self, a): return self._read("i64", a)
    def read_f32(self, a): return self._read("f32", a)
    def read_f64(self, a): return self._read("f64", a)
    def read_bool(self, a): return self._read("bool", a)

    def write_u8(self, a, v): self._write("u8", a, v)
    def write_i32(self, a, v): self._write("i32", a, v)
    def write_u32(self, a, v): self._write("u32", a, v)
    def write_u64(self, a, v): self._write("u64", a, v)
    def write_f32(self, a, v): self._write("f32", a, v)
    def write_f64(self, a, v): self._write("f64", a, v)
    def write_bool(self, a, v): self._write("bool", a, bool(v))

    def read_ptr(self, address: int, *, allow_null: bool = False) -> int:
        """Read a pointer and validate it. NULL is returned as 0 only with allow_null."""
        p = self.read_u64(address)
        if p == 0 and allow_null:
            return 0
        if not is_user_ptr(p):
            raise InvalidPointer(p, f"pointer read at {address:#x}")
        return p

    def try_read_ptr(self, address: int) -> int:
        """0 instead of an exception for NULL / dirty pointers or unreadable memory."""
        try:
            return self.read_ptr(address)
        except MemoryReadError:
            return 0

    def read_chain(self, base: int, offsets: list[int]) -> int:
        """Follow `[[base+o0]+o1]...`; returns the final address (not dereferenced). Every hop is validated."""
        addr = self.check_ptr(base)
        for off in offsets[:-1]:
            addr = self.read_ptr(addr + off)
        return addr + (offsets[-1] if offsets else 0)

    def read_vec3(self, address: int) -> Vec3:
        return Vec3(*_S["vec3"].unpack(self.read_bytes(self.check_ptr(address), 12)))

    def write_vec3(self, address: int, v) -> None:
        x, y, z = v
        self.write_bytes(self.check_ptr(address), _S["vec3"].pack(float(x), float(y), float(z)))

    def read_cstring(self, address: int, max_size: int = 256, encoding: str = "utf-8") -> str:
        raw = self.read_bytes(self.check_ptr(address), max_size)
        end = raw.find(b"\x00")
        return raw[: end if end >= 0 else max_size].decode(encoding, errors="replace")

    # ---- MSVC x64 std containers ----
    def read_std_string(self, address: int, encoding: str = "utf-8") -> str:
        """std::string: 16-byte SSO buffer | heap pointer, size @+0x10, capacity @+0x18."""
        self.check_ptr(address)
        size, cap = self.read_u64(address + 0x10), self.read_u64(address + 0x18)
        if size > MAX_STRING or cap < size:
            raise MemoryReadError(f"implausible std::string at {address:#x} (size {size}, cap {cap})")
        if size == 0:
            return ""
        data_addr = address if cap < 16 else self.read_ptr(address)
        return self.read_bytes(data_addr, size).decode(encoding, errors="replace")

    def read_std_wstring(self, address: int) -> str:
        """std::wstring: 8-wchar SSO buffer | heap pointer, size @+0x10 (chars), capacity @+0x18."""
        self.check_ptr(address)
        size, cap = self.read_u64(address + 0x10), self.read_u64(address + 0x18)
        if size > MAX_STRING or cap < size:
            raise MemoryReadError(f"implausible std::wstring at {address:#x} (size {size}, cap {cap})")
        if size == 0:
            return ""
        data_addr = address if cap < 8 else self.read_ptr(address)
        return self.read_bytes(data_addr, size * 2).decode("utf-16-le", errors="replace")

    def read_std_vector(self, address: int, elem_size: int = 8,
                        reader: Optional[Callable[[int], T]] = None, max_items: int = MAX_VECTOR) -> list:
        """std::vector: begin/end/capacity pointers. Without `reader` returns element addresses
        (for elem_size 8 the stored qwords), otherwise reader(element_address) for every element."""
        self.check_ptr(address)
        begin, end = self.read_u64(address), self.read_u64(address + 8)
        if begin == 0 and end == 0:
            return []
        self.check_ptr(begin, "vector begin")
        if end < begin or (end - begin) % elem_size:
            raise MemoryReadError(f"implausible std::vector at {address:#x}")
        count = (end - begin) // elem_size
        if count > max_items:
            raise MemoryReadError(f"std::vector at {address:#x} has {count} items (cap {max_items})")
        if reader is not None:
            return [reader(begin + i * elem_size) for i in range(count)]
        if elem_size == 8:
            raw = self.read_bytes(begin, count * 8)
            return list(struct.unpack(f"<{count}Q", raw))
        return [begin + i * elem_size for i in range(count)]

    def read_std_map(self, address: int, key_reader: Callable[[int], object],
                     value_reader: Callable[[int], object], value_offset: int = 8,
                     max_nodes: int = MAX_MAP_NODES) -> dict:
        """std::map (MSVC red-black tree): head node @+0, size @+8.
        Node: left @+0, parent @+8, right @+0x10, color @+0x18, isnil @+0x19, pair @+0x20
        (key at +0x20, value at +0x20+value_offset). In-order, iterative, bounded."""
        self.check_ptr(address)
        head = self.read_ptr(address)
        size = self.read_u64(address + 8)
        if size > max_nodes:
            raise MemoryReadError(f"std::map at {address:#x} has {size} nodes (cap {max_nodes})")
        out: dict = {}
        root = self.read_ptr(head + 8)
        stack, node, seen = [], root, 0
        while stack or (node != head and not self.read_u8(node + 0x19)):
            while node != head and not self.read_u8(node + 0x19):
                stack.append(node)
                node = self.read_ptr(node)
                if len(stack) > 128:
                    raise MemoryReadError(f"std::map at {address:#x}: tree too deep (corrupt)")
            node = stack.pop()
            out[key_reader(node + 0x20)] = value_reader(node + 0x20 + value_offset)
            seen += 1
            if seen > size:
                raise MemoryReadError(f"std::map at {address:#x}: more nodes than its size (corrupt)")
            node = self.read_ptr(node + 0x10)
        return out


class BufferMemory(MemoryView):
    """MemoryView over {base: bytearray} regions (tests and offline images). Writes are in place."""

    def __init__(self, regions: dict[int, bytes | bytearray] | None = None):
        self.regions: dict[int, bytearray] = {b: bytearray(d) for b, d in (regions or {}).items()}

    def map(self, base: int, data: bytes | bytearray) -> int:
        self.regions[base] = bytearray(data)
        return base

    def _locate(self, address: int, size: int):
        for base, buf in self.regions.items():
            if base <= address and address + size <= base + len(buf):
                return buf, address - base
        raise ProcessReadError(address, size, 299)

    def read_bytes(self, address: int, size: int) -> bytes:
        buf, off = self._locate(address, size)
        return bytes(buf[off:off + size])

    def write_bytes(self, address: int, data: bytes, size: int | None = None) -> None:
        data = bytes(data[: size if size is not None else len(data)])
        try:
            buf, off = self._locate(address, len(data))
        except ProcessReadError as e:
            raise ProcessWriteError(address, len(data), 998) from e
        buf[off:off + len(data)] = data


class Process(MemoryView):
    """An opened Win32 process (subset of the old pymem.Pymem API kept for ported code)."""

    def __init__(self, process_id: int = 0, process_handle: int | None = None):
        self.process_id = int(process_id or 0)
        self.process_handle = process_handle
        self._modules: dict[str, ModuleInfo] = {}

    # ---- lifecycle ----
    @classmethod
    def open(cls, pid: int, access: int = win32.PROCESS_ENGINE_RIGHTS) -> "Process":
        if not win32.AVAILABLE:
            raise OSError("Win32 process access is only available on Windows")
        h = win32.OpenProcess(access, False, int(pid))
        if not h:
            raise OSError(f"OpenProcess({pid}) failed, WinError {win32.last_error()}")
        return cls(pid, h)

    def open_process_from_id(self, pid: int) -> None:     # pymem compatibility
        opened = Process.open(pid)
        self.process_id, self.process_handle = opened.process_id, opened.process_handle

    def close(self) -> None:
        if self.process_handle and win32.AVAILABLE:
            win32.CloseHandle(self.process_handle)
        self.process_handle = None

    def is_running(self) -> bool:
        if not self.process_handle or not win32.AVAILABLE:
            return False
        code = ctypes.c_ulong()
        ok = win32.GetExitCodeProcess(self.process_handle, ctypes.byref(code))
        return bool(ok) and code.value == win32.STILL_ACTIVE

    def create_time(self) -> Optional[int]:
        if not self.process_handle or not win32.AVAILABLE:
            return None
        from ctypes import wintypes
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not win32.GetProcessTimes(self.process_handle, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k),
                                     ctypes.byref(u)):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime

    def image_path(self) -> str:
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if self.process_handle and win32.QueryFullProcessImageNameW(self.process_handle, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""

    # ---- raw memory ----
    def read_bytes(self, address: int, size: int) -> bytes:
        if not is_user_ptr(address):
            raise InvalidPointer(address, "address")
        if size <= 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        read = ctypes.c_size_t()
        if not win32.ReadProcessMemory(self.process_handle, ctypes.c_void_p(address), buf, size, ctypes.byref(read)) \
                or read.value != size:
            err = win32.last_error()
            if not self.is_running():
                raise ClientClosedError()
            raise ProcessReadError(address, size, err)
        return buf.raw

    def write_bytes(self, address: int, data: bytes, size: int | None = None) -> None:
        if not is_user_ptr(address):
            raise InvalidPointer(address, "address")
        data = bytes(data[: size if size is not None else len(data)])
        written = ctypes.c_size_t()
        if not win32.WriteProcessMemory(self.process_handle, ctypes.c_void_p(address), data, len(data),
                                        ctypes.byref(written)) or written.value != len(data):
            err = win32.last_error()
            if not self.is_running():
                raise ClientClosedError()
            raise ProcessWriteError(address, len(data), err)

    def write_code(self, address: int, data: bytes) -> None:
        """Write into code: make RWX, write, restore the old protection, flush the instruction cache."""
        old = self.protect(address, len(data), win32.PAGE_EXECUTE_READWRITE)
        try:
            self.write_bytes(address, data)
        finally:
            self.protect(address, len(data), old)
            win32.FlushInstructionCache(self.process_handle, ctypes.c_void_p(address), len(data))

    def allocate(self, size: int, address: int | None = None,
                 protect: int = win32.PAGE_EXECUTE_READWRITE) -> int:
        p = win32.VirtualAllocEx(self.process_handle, ctypes.c_void_p(address) if address else None, size,
                                 win32.MEM_COMMIT | win32.MEM_RESERVE, protect)
        if not p:
            raise MemoryWriteError(f"VirtualAllocEx({size}) failed, WinError {win32.last_error()}")
        return p

    def free(self, address: int) -> bool:
        return bool(win32.VirtualFreeEx(self.process_handle, ctypes.c_void_p(address), 0, win32.MEM_RELEASE))

    def protect(self, address: int, size: int, new_protect: int) -> int:
        old = ctypes.c_ulong()
        if not win32.VirtualProtectEx(self.process_handle, ctypes.c_void_p(address), size, new_protect,
                                      ctypes.byref(old)):
            raise MemoryWriteError(f"VirtualProtectEx({address:#x}) failed, WinError {win32.last_error()}")
        return old.value

    def virtual_query(self, address: int) -> MemoryRegion:
        mbi = win32.MEMORY_BASIC_INFORMATION()
        if not win32.VirtualQueryEx(self.process_handle, ctypes.c_void_p(address), ctypes.byref(mbi),
                                    ctypes.sizeof(mbi)):
            return MemoryRegion(address, 0x1000, win32.MEM_FREE, 0, 0)
        return MemoryRegion(mbi.BaseAddress or 0, mbi.RegionSize, mbi.State, mbi.Protect, mbi.Type)

    def regions(self, start: int = 0, end: int = USER_MAX) -> Iterator[MemoryRegion]:
        addr = start
        while addr < end:
            r = self.virtual_query(addr)
            if r.RegionSize <= 0:
                break
            yield r
            addr = r.BaseAddress + r.RegionSize

    def start_thread(self, address: int, params: int = 0, wait: bool = True) -> int:
        h = win32.CreateRemoteThread(self.process_handle, None, 0, ctypes.c_void_p(address),
                                     ctypes.c_void_p(params) if params else None, 0, None)
        if not h:
            raise OSError(f"CreateRemoteThread failed, WinError {win32.last_error()}")
        try:
            if wait:
                win32.WaitForSingleObject(h, win32.INFINITE)
        finally:
            win32.CloseHandle(h)
        return 0

    # ---- modules ----
    def list_modules(self) -> list[ModuleInfo]:
        from ctypes import wintypes
        arr = (wintypes.HMODULE * 1024)()
        needed = wintypes.DWORD()
        if not win32.EnumProcessModulesEx(self.process_handle, arr, ctypes.sizeof(arr), ctypes.byref(needed),
                                          win32.LIST_MODULES_ALL):
            return []
        out, name, path = [], ctypes.create_unicode_buffer(260), ctypes.create_unicode_buffer(1024)
        for hmod in arr[: min(1024, needed.value // ctypes.sizeof(wintypes.HMODULE))]:
            info = win32.MODULEINFO()
            if not win32.GetModuleInformation(self.process_handle, hmod, ctypes.byref(info), ctypes.sizeof(info)):
                continue
            win32.GetModuleBaseNameW(self.process_handle, hmod, name, 260)
            win32.GetModuleFileNameExW(self.process_handle, hmod, path, 1024)
            out.append(ModuleInfo(name.value, info.lpBaseOfDll or 0, info.SizeOfImage, path.value))
        return out

    def module_from_name(self, module_name: str) -> Optional[ModuleInfo]:
        key = module_name.lower()
        if key not in self._modules:
            for m in self.list_modules():
                self._modules[m.name.lower()] = m
        return self._modules.get(key)

    @property
    def base_address(self) -> int:
        m = self.module_from_name("WizardGraphicalClient.exe")
        return m.lpBaseOfDll if m else 0


def module_from_name(process_handle: int, module_name: str) -> Optional[ModuleInfo]:
    """Module lookup by raw handle (replacement for pymem.process.module_from_name)."""
    return Process(0, process_handle).module_from_name(module_name)


def handle_alive(handle) -> bool:
    return Process(0, handle).is_running()
