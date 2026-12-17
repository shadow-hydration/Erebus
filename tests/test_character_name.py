import asyncio

from src import character_name as cn


class _Win:
    def __init__(self, name, text="", kids=()):
        self._n, self._t, self._k = name, text, list(kids)

    async def name(self):
        return self._n

    async def maybe_text(self, **k):
        return self._t

    async def children(self):
        return self._k

    async def is_visible(self):
        return getattr(self, "vis", True)


class _Client:
    def __init__(self, root):
        self.root_window = root
        self.wizard_name = None

    class client_object:
        @staticmethod
        async def inactive_behaviors():
            return []

        @staticmethod
        async def debug_name():
            return ""

        @staticmethod
        async def object_name():
            return "Player Object"

        @staticmethod
        async def display_key():
            return ""


def test_clean_text_strips_markup():
    assert cn.clean_text("<center>Player1 Fireblade</center>") == "Player1 Fireblade"


def test_ui_scan_finds_name_and_read_caches_it():
    root = _Win("root", kids=[_Win("Hud", kids=[_Win("lblPlayerName", "<center>Player2 Stormrider</center>")]),
                             _Win("Junk", "Player Object")])
    c = _Client(root)
    assert asyncio.run(cn.read_character_name(c)) == "Player2 Stormrider"
    assert c.wizard_name == "Player2 Stormrider"


def test_placeholders_rejected_and_diagnose_lists_nodes():
    c = _Client(_Win("root", kids=[_Win("nameLabel", "Player Object")]))
    c.social_systems_manager = None
    assert asyncio.run(cn.read_character_name(c)) == ""
    d = asyncio.run(cn.dump_candidates(c))
    assert d["object_name"] == ("Player Object", False)
    assert d["character_id"] == ("unreadable", False) and "ui[0]" not in d


def test_full_scan_prunes_invisible_and_prints_paths():
    hidden = _Win("Hidden", kids=[_Win("Deep", "Ghost Name")])
    hidden.vis = False
    root = _Win("WorldView", kids=[hidden, _Win("A", kids=[_Win("Lbl", "<b>Player1 Fireblade</b>")])])
    nodes = asyncio.run(cn.scan_ui(_Client(root)))
    assert nodes == [("WorldView/A/Lbl", "Lbl", "Player1 Fireblade")]


def test_decode_packed_bytes():
    assert cn.decode_name_bytes(b"Player1\x00") == "Player1"
    assert cn.decode_name_bytes(b"\xff\xfe\x01\x02") == ""


class _Mem:
    def __init__(self, buf, base=0x1000):
        self.buf, self.base = buf, base

    async def read_base_address(self):
        return self.base

    async def read_bytes(self, addr, n):
        return self.buf[addr - self.base:addr - self.base + n]


def test_raw_string_sso_and_heap():
    sso = b"Player1".ljust(16, b"\x00") + (7).to_bytes(8, "little") + (15).to_bytes(8, "little")
    m = _Mem(b"\x00" * 24 + sso + b"\x00" * 40)
    assert asyncio.run(cn.raw_string(m, 24)) == b"Player1"
    heap = b"Player2 WizardBee\x00"
    hdr = (0x1100).to_bytes(8, "little") + b"\x00" * 8 + (17).to_bytes(8, "little") + (31).to_bytes(8, "little")
    m2 = _Mem(hdr.ljust(0x100, b"\x00") + heap, base=0x1000)
    m2.buf = bytearray(m2.buf)
    assert asyncio.run(cn.raw_string(m2, 0)) == b"Player2 WizardBee"


def _str_field(buf, off, text, heap_at):
    """Write an MSVC std::string (heap form) at buf[off] pointing to buf[heap_at]."""
    raw = text.encode()
    if len(raw) < 16:                                   # SSO: chars inline
        buf[off:off + len(raw)] = raw
    else:
        buf[heap_at:heap_at + len(raw)] = raw
        buf[off:off + 8] = (0x1000 + heap_at).to_bytes(8, "little")
    buf[off + 16:off + 24] = len(raw).to_bytes(8, "little")
    buf[off + 24:off + 32] = (max(len(raw), 15)).to_bytes(8, "little")


class _Beh(_Mem):
    def __init__(self, name, full="", first="", last=""):
        buf = bytearray(0x400)
        if full:
            _str_field(buf, 0x120, full, 0x300)
        if first:
            _str_field(buf, 0x170, first, 0x340)
        if last:
            _str_field(buf, 0x190, last, 0x360)
        super().__init__(buf)
        self._name = name

    async def behavior_name(self):
        return self._name

    async def read_type_name(self):
        return self._name


class _CO:
    def __init__(self, behs, cid):
        self._b, self.cid = behs, cid

    async def inactive_behaviors(self):
        return self._b

    async def character_id(self):
        return self.cid

    async def debug_name(self):
        return "Player Object"

    async def object_name(self):
        return "Player Object"

    async def display_key(self):
        return ""


def _client(behs, cid, pid=777):
    c = _Client(_Win("root"))
    c.client_object, c.process_id, c.social_systems_manager = _CO(behs, cid), pid, None
    return c


def test_behavior_full_name_at_0x120():
    cn.clear_cache()
    c = _client([_Beh("Other", full="Nope Nope"), _Beh("WizPlayerNameBehavior", full="Player2 WizardB",
                                                       first="Player2", last="WizardB")], 0x4a00000001f221)
    assert asyncio.run(cn.read_character_name(c)) == "Player2 WizardB"
    assert c.wizard_name == "Player2 WizardB" and cn._CACHE[777] == (0x4a00000001f221, "Player2 WizardB")


def _wstr_field(buf, off, text, heap_at):
    raw = text.encode("utf-16-le")
    n = len(text)
    if n <= 7:
        buf[off:off + len(raw)] = raw
    else:
        buf[heap_at:heap_at + len(raw)] = raw
        buf[off:off + 8] = (0x1000 + heap_at).to_bytes(8, "little")
    buf[off + 16:off + 24] = n.to_bytes(8, "little")
    buf[off + 24:off + 32] = max(n, 7).to_bytes(8, "little")


def test_behavior_wstring_and_matched_by_type_name():
    cn.clear_cache()
    b = _Beh("WizPlayerNameBehavior")
    _wstr_field(b.buf, 0x120, "Player1 WizardA", 0x300)
    _wstr_field(b.buf, 0x170, "Player1", 0x340)
    _wstr_field(b.buf, 0x190, "WizardA", 0x360)
    async def other_template():                       # template name differs: only type name matches
        return "SomethingElse"
    b.behavior_name = other_template
    c = _client([b], 0x4a00000001f221, pid=950)
    assert asyncio.run(cn.read_character_name(c)) == "Player1 WizardA"
    d = asyncio.run(cn.dump_candidates(c))
    assert d["WizPlayerNameBehavior.first"][0] == "Player1"
    assert "found=True" in d["WizPlayerNameBehavior.raw"][0] and "+0x120='Player1 WizardA'" in d["WizPlayerNameBehavior.raw"][0]


def test_behavior_falls_back_to_first_plus_last():
    cn.clear_cache()
    c = _client([_Beh("WizPlayerNameBehavior", first="Player1", last="WizardA")], 5, pid=778)
    assert asyncio.run(cn.read_character_name(c)) == "Player1 WizardA"


def test_cache_keyed_by_pid_and_character_id():
    cn.clear_cache()
    c = _client([_Beh("WizPlayerNameBehavior", full="Player2 WizardB")], 11, pid=900)
    assert asyncio.run(cn.read_character_name(c)) == "Player2 WizardB"
    c.client_object._b = []                              # behavior gone: served from cache
    assert asyncio.run(cn.read_character_name(c)) == "Player2 WizardB"
    c.client_object.cid = 12                             # other character: cache dropped
    assert asyncio.run(cn.read_character_name(c)) == "" and c.wizard_name is None
    c.client_object._b = [_Beh("WizPlayerNameBehavior", full="Player1 WizardA")]
    assert asyncio.run(cn.read_character_name(c)) == "Player1 WizardA"
    c.client_object.cid = 0                              # character select
    c.client_object._b = []
    assert asyncio.run(cn.read_character_name(c)) == "" and 900 not in cn._CACHE


def test_diagnose_lists_only_clean_sources():
    cn.clear_cache()
    c = _client([_Beh("WizPlayerNameBehavior", full="Player2 WizardB", first="Player2", last="WizardB")], 9, pid=901)
    d = asyncio.run(cn.dump_candidates(c))
    assert d["name_behavior"] == ("Player2 WizardB", True)
    assert d["WizPlayerNameBehavior.first"] == ("Player2", True) and d["WizPlayerNameBehavior.last"][0] == "WizardB"
    assert d["character_id"][0].startswith("9 ")
    assert not any(k.startswith(("ui[", "co+", "beh[", "party[")) for k in d)
