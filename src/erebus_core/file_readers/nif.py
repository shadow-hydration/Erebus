import math
import struct

from io import BytesIO


class NifError(ValueError):
    """Malformed NIF data (same cases as the Rust `kinif::nif::NifError`)."""


_GEOMETRY_BLOCKS = (b"NiTriShapeData", b"NiTriStripsData")
_DATASTREAM_PREFIX = b"NiDataStream"


class _Reader:
    __slots__ = ("d", "pos")

    def __init__(self, d: bytes, pos: int = 0):
        self.d, self.pos = d, pos

    def take(self, n: int) -> bytes:
        end = self.pos + n
        if n < 0 or end > len(self.d):
            raise NifError("unexpected end of NIF data")
        s = self.d[self.pos:end]
        self.pos = end
        return s

    def unpack(self, fmt: str):
        size = struct.calcsize(fmt)
        if self.pos + size > len(self.d):
            raise NifError("unexpected end of NIF data")
        v = struct.unpack_from(fmt, self.d, self.pos)
        self.pos += size
        return v

    def u8(self) -> int: return self.unpack("<B")[0]
    def u16(self) -> int: return self.unpack("<H")[0]
    def u32(self) -> int: return self.unpack("<I")[0]


def _datastream_usage(name: bytes):
    if not name.startswith(_DATASTREAM_PREFIX):
        return None
    field = next((s for s in name[len(_DATASTREAM_PREFIX):].split(b"\x01") if s), b"")
    try:
        return int(field.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        return None


def _datastream_positions(data: bytes, start: int, out: list) -> None:
    r = _Reader(data, start)
    num_bytes = r.u32()
    r.u32()                                     # cloning behaviour
    num_regions = r.u32()
    r.take(num_regions * 8)
    if r.u32() != 1:                            # interleaved streams are not plain position buffers
        return
    fmt = r.u32()
    count_c, bpc = (fmt >> 16) & 0xFF, (fmt >> 8) & 0xFF
    if count_c != 3 or bpc not in (2, 4):
        return
    count = num_bytes // (count_c * bpc)
    raw = r.take(count * count_c * bpc)
    flat = struct.unpack(f"<{count * 3}{'f' if bpc == 4 else 'e'}", raw)
    verts = [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
    if not verts:
        return
    unit = sum(1 for v in verts if 0.9 <= math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) <= 1.1)
    if unit / len(verts) < 0.5:                  # normals / tangents are unit vectors, positions are not
        out.extend(verts)


def geometry_vertices(data: bytes) -> list:
    """Every geometry vertex (x, y, z) of a Wizard101 Gamebryo NIF (20.x), in model-local space.

    Pure-Python port of the Rust `kinif.geometry_vertices` (libs/kinif/src/nif.rs), same layout and the same
    NiTriShapeData / NiTriStripsData + NiMesh position-stream handling. Used by `src.entity_collision` when the native
    `kinif` wheel is not installed (it is never built in this tree), so precise entity collision no longer drops to
    bounding boxes just because one Rust extension is missing. Raises NifError (a ValueError) on malformed data."""
    data = bytes(data)
    nl = data.find(b"\n")
    if nl < 0:
        raise NifError("not a recognizable NIF header")
    r = _Reader(data, nl + 1)
    r.u32(); r.u8(); r.u32()                    # version, endianness, user version
    num_blocks = r.u32()
    types = [r.take(r.u32()) for _ in range(r.u16())]
    type_index = [r.u16() for _ in range(num_blocks)]
    sizes = [r.u32() for _ in range(num_blocks)]
    num_strings = r.u32()
    r.u32()                                     # max string length
    for _ in range(num_strings):
        r.take(r.u32())
    r.take(r.u32() * 4)                         # groups
    out: list = []
    start = r.pos
    for i in range(num_blocks):
        ti = type_index[i]
        name = types[ti] if 0 <= ti < len(types) else b""
        if name in _GEOMETRY_BLOCKS:
            br = _Reader(data, start)
            br.unpack("<i")                     # group id
            n = br.u16()
            br.u8(); br.u8()                    # keep / compress flags
            if br.u8():
                flat = br.unpack(f"<{n * 3}f")
                out.extend((flat[j], flat[j + 1], flat[j + 2]) for j in range(0, len(flat), 3))
        elif _datastream_usage(name) == 1:
            _datastream_positions(data, start, out)
        start += sizes[i]
        if start > len(data):
            raise NifError("NIF block table overruns the file")
    return out


# Made using Niftools's nif reference: https://github.com/niftools/nifxml


# TODO: finish
class NifMap:
    def __init__(self, data):
        """
        doc
        """
        self._bytes = BytesIO(data)
        self._read_header()

    @staticmethod
    def _read_file_bytes(path) -> BytesIO:
        with open(path, "rb") as fp:
            return BytesIO(fp.read())

    def _read_sized_string(self):
        length = struct.unpack("<I", self._bytes.read(4))[0]
        value = self._bytes.read(length).decode("UTF-8")
        return value

    # This is probably fast enough to not be async
    def _read_header(self):
        # Header string should be within the first 100 bytes
        tmp_find_bytes = self._bytes.read(100)
        self._bytes.seek(0)
        # end of header string "\n"; +1 so it's included
        end_header_string_pos = tmp_find_bytes.find(b"\x0A") + 1
        self.header_string = self._bytes.read(end_header_string_pos).decode("UTF-8")[
            :-1
        ]

        self.format_version = self.header_string.split(" ")[-1]

        # no idea what these 4 bytes are
        self._bytes.seek(self._bytes.tell() + 4)
        self.is_little_endian = struct.unpack("<?", self._bytes.read(1))[0]
        self.user_version = struct.unpack("<I", self._bytes.read(4))[0]
        self.block_number = struct.unpack("<I", self._bytes.read(4))[0]
        self.block_type_number = struct.unpack("<H", self._bytes.read(2))[0]

        self.types = []
        for idx in range(self.block_type_number):
            self.types.append(self._read_sized_string())

        self.type_indexs = []
        for idx in range(self.block_number):
            type_num = struct.unpack("<h", self._bytes.read(2))[0]
            self.type_indexs.append(self.types[type_num])

        self.size_map = []
        for idx in range(self.block_number):
            self.size_map.append(struct.unpack("<I", self._bytes.read(4))[0])

        self.string_num = struct.unpack("<I", self._bytes.read(4))[0]

        self.max_string_length = struct.unpack("<I", self._bytes.read(4))[0]

        self.strings = []
        for idx in range(self.string_num):
            self.strings.append(self._read_sized_string())

        self.group_num = struct.unpack("<I", self._bytes.read(4))[0]

        if self.group_num != 0:
            raise RuntimeError("Group num is not zero; please report error")

        self.header_end_pos = self._bytes.tell()
