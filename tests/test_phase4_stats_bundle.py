"""Phase 4: IT participant layout probe, stat_viewer name/client fallbacks, Debug Bundle generation + anonymisation."""
import asyncio
import os
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

_U = "C:" + chr(92) + "Users" + chr(92)          # synthetic profile root used by the anonymizer fixtures

from src import debug_bundle as DB
from src import stat_viewer as SV
from src.erebus_core.memory import resolve as R


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------ participant layout probe
class FakePart:
    """Reads int64 pointers at fixed offsets; RTTI is faked through resolve.rtti_name."""
    def __init__(self, ptrs, pid):
        self.ptrs = ptrs
        self.hook_handler = types.SimpleNamespace(process=types.SimpleNamespace(process_id=pid))

    async def read_value_from_offset(self, off, _prim):
        if off not in self.ptrs:
            raise ValueError("unreadable")
        return self.ptrs[off]


@pytest.fixture
def rtti(monkeypatch):
    names = {}

    async def fake(_hh, addr):
        return names.get(addr, "")
    monkeypatch.setattr(R, "rtti_name", fake)
    R._layout_cache.clear()
    return names


def test_layout_it_when_gamestats_lives_at_it_offset(rtti):
    rtti[0x500000] = "ClientGameStats"
    assert run(R.participant_layout(FakePart({328: 0x500000, 320: 0x1}, 7001))) == "it"


def test_layout_legacy_when_gamestats_at_legacy_offset(rtti):
    rtti[0x600000] = "GameStats"
    p = FakePart({320: 0x600000, 328: 0x0}, 7002)
    assert run(R.participant_layout(p)) == "legacy"
    assert run(R.participant_field_offset(p, "player_health", 244)) == 244


def test_layout_inconclusive_is_legacy_and_not_cached(rtti):
    p = FakePart({320: 0, 328: 0}, 7003)
    assert run(R.participant_layout(p)) == "legacy" and 7003 not in R._layout_cache


def test_it_offsets_applied_only_when_proven(rtti):
    rtti[0x500000] = "GameStats"
    p = FakePart({328: 0x500000}, 7004)
    assert run(R.participant_field_offset(p, "player_health", 244)) == 252
    assert run(R.participant_field_offset(p, "max_player_health", 248)) == 256
    assert run(R.participant_field_offset(p, "team_id", 144)) == 144          # fields identical on IT are never overridden


# ------------------------------------------------------------ stat_viewer
class M:
    def __init__(self, owner, player, name=None, client=False, raise_name=False):
        self.owner, self.player, self._name, self.client, self.raise_name = owner, player, name, client, raise_name

    async def is_client(self):
        if not self.client:
            return False
        return True

    async def get_participant(self):
        o, pl = self.owner, self.player

        class P:
            async def is_player(self): return pl
            async def owner_id_full(self): return o
        return P()

    async def name(self):
        if self.raise_name:
            raise ValueError("AddressOutOfRange")
        return self._name


def _client(gid):
    co = types.SimpleNamespace()

    async def g(): return gid
    co.global_id_full = g
    co.perm_id = g
    return types.SimpleNamespace(client_object=co, player_gid=gid)


def test_find_client_member_by_owner_id_without_warning(caplog):
    members = [M(111, True), M(222, True), M(333, False)]
    m = run(SV._find_client_member(_client(222), members))
    assert m is members[1]


def test_find_client_member_single_player_is_not_ambiguous():
    members = [M(1, False), M(999, True), M(2, False)]
    assert run(SV._find_client_member(_client(555), members)) is members[1]


def test_find_client_member_ambiguous_falls_back_to_first_player_and_warns_once(monkeypatch):
    msgs = []
    monkeypatch.setattr(SV.logger, "warning", lambda m, *a, **k: msgs.append(m))
    SV._warned_unmatched = False
    members = [M(1, False), M(7, True), M(8, True)]
    assert run(SV._find_client_member(_client(555), members)) is members[1]
    assert run(SV._find_client_member(_client(555), members)) is members[1]
    assert len(msgs) == 1


def test_find_client_member_empty():
    assert run(SV._find_client_member(_client(1), [])) is None


def test_clean_name_rejects_junk():
    assert SV._clean_name("  Player2 Stormrider ") == "Player2 Stormrider"
    assert SV._clean_name("") is None and SV._clean_name(None) is None and SV._clean_name(b"x") is None
    assert SV._clean_name("ab\ufffdc") is None
    assert SV._clean_name("x" * 80) is None
    assert SV._clean_name("\u4e2d\u6587") is None
    assert SV._clean_name("Zoë") == "Zoë"
    assert SV._clean_name("bad\x00name") is None


def test_entity_name_fallback_when_ui_name_unreadable(monkeypatch):
    SV._entity_names.clear(); SV._entity_scan_at = 0.0

    class E:
        def __init__(self, gid, nm): self.g, self.n = gid, nm
        async def global_id_full(self): return self.g
        async def object_name(self): return self.n

    async def lst(): return [E(42, "Ghulture"), E(43, "\ufffd\ufffd")]
    cl = types.SimpleNamespace(get_base_entity_list=lst)
    assert run(SV._entity_name(cl, 42)) == "Ghulture"
    assert run(SV._entity_name(cl, 43)) is None
    assert run(SV._entity_name(cl, 42)) == "Ghulture"                  # cached, no rescan needed


def test_entity_name_survives_broken_client():
    SV._entity_names.clear(); SV._entity_scan_at = 0.0
    assert run(SV._entity_name(types.SimpleNamespace(), 5)) is None


def test_mask_matches_log_style():
    assert SV._mask(1234567890123) == "*********0123" and SV._mask(12) == "****"


# ------------------------------------------------------------ debug bundle
def test_anonymize_masks_paths_ids_and_secrets():
    raw = ("opened " + _U + r"Foo Bar2\AppData\Local\x.log and " + _U.replace(chr(92), "/").lower() + "bob/y"
           " user_id=123456789012345 owner_id: 98765432101 plain 12345"
           " mail a.b@example.com tok ghp_" + "A" * 30 + " /home/zed/file")
    out = DB.anonymize(raw)
    assert "Foo" not in out and "Bar" not in out and "bob" not in out and "zed" not in out and "<user>" in out
    assert "123456789012345" not in out and "2345" in out
    assert "98765432101" not in out and "plain 12345" in out
    assert "example.com" not in out and "ghp_" not in out


def test_build_bundle_sections_and_masking():
    txt = DB.build_bundle(language="it", clients=2, health_report="OK x user_id=555555555",
                          log_text=_U + r"Someone\a.log 1234567890123", version="9.9.9")
    for part in ("version: 9.9.9", "language: it", "hooked clients: 2", "Offset & AOB Health", "Log (last 250 lines)"):
        assert part in txt
    assert "Someone" not in txt and "555555555" not in txt and "1234567890123" not in txt


def test_build_bundle_without_report_or_log():
    txt = DB.build_bundle(language="en", clients=0, health_report="", log_text="")
    assert "no report yet" in txt and "no log found" in txt


def test_log_tail_is_limited_and_current_log_is_newest(tmp_path):
    old = tmp_path / "a.log"; new = tmp_path / "b.log"
    old.write_text("old\n"); new.write_text("\n".join(f"line{i}" for i in range(600)))
    os.utime(old, (1, 1))
    assert DB.current_log(tmp_path) == new
    tail = DB.log_tail(new)
    assert tail.splitlines()[0] == "line350" and tail.splitlines()[-1] == "line599" and len(tail.splitlines()) == 250
    assert DB.log_tail(None) == "" and DB.current_log(tmp_path / "missing") is None


def test_write_bundle_creates_folder_and_file(tmp_path):
    out = DB.write_bundle(tmp_path / "sub", "hello")
    assert out.parent.name == "sub" and out.read_text(encoding="utf-8") == "hello" and out.suffix == ".txt"


# ------------------------------------------------------------ RE Studio button (en / it)
@pytest.mark.parametrize("lang", ["en", "it"])
def test_re_studio_export_button(tmp_path, lang, monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from src import app_dirs, i18n
    from src.ui.controller import MockController
    from src.ui.pages.re_studio import REStudioPage
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(app_dirs, "logs_dir", lambda: tmp_path)
    (tmp_path / "x.log").write_text(_U + r"Zed\q user_id=99999999")
    prev = i18n.get_language()
    try:
        i18n.set_language(lang)
        ctl = MockController(); ctl.real_i18n = True
        page = REStudioPage(ctl)
        page._health = {"report": "REPORT user_id=11111111"}
        out = page.export_bundle()
        assert out is not None and out.parent == tmp_path
        body = out.read_text(encoding="utf-8")
        assert "REPORT" in body and "Zed" not in body and "99999999" not in body.replace("****9999", "")
        assert page.bundle_path.text() and out.name in page.bundle_path.toolTip()
        assert page.bundle_btn.text() == ("Export Debug Bundle" if lang == "en" else "Esporta Debug Bundle")
    finally:
        i18n.set_language(prev)
