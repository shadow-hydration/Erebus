"""RE Studio: decode/diff/struct export, UI-tree helpers, Ghidra script, session, service dispatch, page behaviour,
read-only guarantee, CLI flags."""
import asyncio
import os
import re
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from src.re_studio import decode, mock, uitree
from src.re_studio.ghidra import build_script
from src.re_studio.service import OPS, REService, rows_from_reply
from src.re_studio.session import KNOWN_OFFSETS, Session
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.re_studio import REStudioPage
from src.ui.window import MainWindow

_KEEP = []
BASE = 0x7FF600000000


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


# ------------------------------------------------------------------ decode
def test_decode_rows_columns():
    data = struct.pack("<Q", BASE + 0x10) + struct.pack("<ff", 1.5, -2.0) + b"Player1\0"
    rows = decode.decode_rows(data, rtti={0: "ClientObject"})
    assert rows[0].ptr == BASE + 0x10 and rows[0].rtti == "ClientObject" and rows[0].hex.startswith("10 00")
    assert rows[1].f32 == (1.5, -2.0) and rows[1].i32[0] == struct.unpack("<i", struct.pack("<f", 1.5))[0]
    assert rows[2].text == "u8:Player1" and rows[2].u64 == struct.unpack("<Q", b"Player1\0")[0]


def test_utf16_string_runs_and_partial_last_row():
    d = b"\0" * 8 + "Wizard".encode("utf-16-le") + b"\0\0\0\0" + b"\x01\x02\x03"
    rows = decode.decode_rows(d)
    assert any(r.text.startswith("u16:Wizard") for r in rows)
    assert len(rows[-1].raw) == 3 and rows[-1].u64 == 0x030201


def test_diff_marks_changed_bytes():
    old = bytes(16); new = bytearray(16); new[3] = 9; new[12] = 1
    assert decode.changed_offsets(old, bytes(new)) == [3, 12]
    rows = decode.decode_rows(bytes(new), old)
    assert rows[0].changed[3] and rows[0].is_changed and rows[1].changed[4] and not rows[1].changed[0]
    assert not any(r.is_changed for r in decode.decode_rows(old, old))
    assert "+0x8" in decode.offsets_text(rows)


def test_struct_export_python_and_c():
    d = bytearray(24)
    struct.pack_into("<Q", d, 0, BASE + 8)                 # pointer
    struct.pack_into("<f", d, 8, 12.5)                     # float
    struct.pack_into("<i", d, 16, 7)                       # int
    py = decode.to_python_struct("Foo", bytes(d), {0: "Vtbl"})
    assert "class Foo(ctypes.Structure)" in py and '("ptr_000", ctypes.c_uint64)' in py and "-> Vtbl" in py
    assert '("f32_008", ctypes.c_float)' in py and '("i32_010", ctypes.c_int32)' in py
    c = decode.to_c_struct("Foo", bytes(d))
    assert "uint64_t ptr_000;" in c and "float f32_008;" in c and "int32_t i32_010;" in c and c.rstrip().endswith("};")


def test_parse_addr():
    assert decode.parse_addr("0x1F00") == 0x1F00 and decode.parse_addr("1f00") == 0x1F00 and decode.parse_addr("255") == 255
    with pytest.raises(ValueError):
        decode.parse_addr("zz")


# ------------------------------------------------------------------ ui tree helpers
def _nodes():
    return mock.reply("ui_tree", {})


def test_filter_nodes_keeps_ancestors():
    n = _nodes()
    assert uitree.filter_nodes(n) == {0, 1, 2, 3, 4}
    assert uitree.filter_nodes(n, "goal") == {0, 2, 3}                       # match + ancestors
    assert 4 not in uitree.filter_nodes(n, visible_only=True)
    assert uitree.filter_nodes(n, with_text=True) >= {3, 2, 0}
    assert uitree.filter_nodes(n, "windowquest", with_text=True) == set()


def test_python_path():
    assert uitree.python_path(["Root"]) == "window = client.root_window"
    code = uitree.python_path(["Root", "WindowQuest", "txtGoal"])
    assert code.splitlines() == ["window = client.root_window", "window = await window.get_child_by_name('WindowQuest')",
                                 "window = await window.get_child_by_name('txtGoal')"]
    compile("async def f(client):\n" + "\n".join("    " + l for l in code.splitlines()), "x", "exec")


# ------------------------------------------------------------------ ghidra + session
def test_ghidra_script_is_jython_safe_and_rva_based():
    src = build_script(BASE, [(0x1000, "vtable_Foo"), (0x2000, "9bad name")], [(0x1000, 'line "q"\nline2')])
    compile(src, "g.py", "exec")
    assert "f'" not in src and 'f"' not in src                       # Jython 2.7: no f-strings
    assert "currentProgram.getImageBase()" in src and "base.add(rva)" in src
    assert "createLabel(addr, name, True)" in src and "setPlateComment(addr, text)" in src
    assert '(0x1000, "vtable_Foo")' in src and '(0x2000, "_9bad_name")' in src
    assert "EXPORTED_IMAGE_BASE = 0x%X" % BASE in src


def test_session_collects_classes_rvas_and_notes():
    s = Session(); s.set_module(BASE, 0x4000000)
    s.add_rtti("WizPlayerNameBehavior", BASE + 0x1C00000)
    s.add_rtti("Outside", 0x1234)                                        # not inside the image -> ignored
    s.add_health([{"name": "RootWindow", "status": "OK", "address": BASE + 0x1000}, {"name": "X", "status": "FAIL", "address": BASE + 8}])
    s.annotate("WizPlayerNameBehavior", 0x1A0, "extra")
    labels, comments = s.ghidra_data()
    assert (0x1C00000, "vtable_WizPlayerNameBehavior") in labels and (0x1000, "health_RootWindow") in labels
    assert not any("Outside" in n or n == "health_X" for _r, n in labels)
    text = next(t for r, t in comments if r == 0x1C00000)
    assert "+0x120" in text and "+0x170" in text and "+0x190" in text and "+0x1A0 extra" in text
    compile(s.ghidra_script(), "g.py", "exec")
    assert 0x120 in dict(KNOWN_OFFSETS["WizPlayerNameBehavior"])


# ------------------------------------------------------------------ service
class _C:
    def __init__(self, pid): self.process_id = pid


def test_service_errors_are_replies_not_exceptions():
    out = []
    svc = REService(lambda: [_C(5)], out.append)
    asyncio.run(svc.handle({"id": 1, "op": "nope", "pid": 5}))
    asyncio.run(svc.handle({"id": 2, "op": "entities", "pid": 99}))
    assert [(o["id"], o["ok"]) for o in out] == [(1, False), (2, False)]
    assert "unknown RE op" in out[0]["error"] and "no hooked client" in out[1]["error"]
    assert set(OPS) == {"modules", "entities", "behaviors", "memory", "ui_tree", "health"}


def test_service_memory_clamps_size_and_resolves_rtti(monkeypatch):
    from src.re_studio import readers
    seen = {}

    async def fake_read(client, addr, size):
        seen["size"] = size
        return struct.pack("<Q", BASE + 0x99) + bytes(size - 8)

    async def fake_rtti(client, addr):
        return ("Thing", 0)
    monkeypatch.setattr(readers, "read_memory", fake_read)
    monkeypatch.setattr(readers, "rtti_of", fake_rtti)
    out = []
    svc = REService(lambda: [_C(5)], out.append)
    asyncio.run(svc.handle({"id": 3, "op": "memory", "pid": 5, "address": 0x1000, "size": 0x99999}))
    assert out[0]["ok"] and seen["size"] == 0x1000 and out[0]["data"]["rtti"] == {0: "Thing"}
    rows = rows_from_reply(out[0]["data"])
    assert rows[0].rtti == "Thing" and rows[0].ptr == BASE + 0x99


def test_memory_read_error_becomes_error_reply(monkeypatch):
    from src.re_studio import readers

    async def boom(client, addr, size):
        raise OSError("MemoryReadError")
    monkeypatch.setattr(readers, "read_memory", boom)
    out = []
    asyncio.run(REService(lambda: [_C(5)], out.append).handle({"id": 4, "op": "memory", "pid": 5, "address": 1}))
    assert out[0]["ok"] is False and "MemoryReadError" in out[0]["error"]


def test_report_text_and_health_rows_shape():
    from src.re_studio import readers
    rows = mock.reply("health", {})["rows"]
    t = readers.report_text(rows, "(pid 1)")
    assert "[OK  ]" in t and "[FAIL]" in t and "RVA 0x1000" in t


def test_re_studio_never_writes_game_memory():
    root = Path(__file__).resolve().parents[1] / "src" / "re_studio"
    bad = re.compile(r"\bwrite_(bytes|typed|value_to_offset|xyz|orient|string|wide_string|enum)\b|\.write_[a-z_]+\(|VirtualProtect|allocate\(")
    for f in root.glob("*.py"):
        assert not bad.search(f.read_text(encoding="utf-8")), f.name


# ------------------------------------------------------------------ page
def _page():
    _app()
    ctl = MockController()
    p = REStudioPage(ctl)
    return ctl, p


def test_page_selector_lists_only_hooked_clients_and_requests_modules():
    ctl, p = _page()
    assert p.client_combo.count() == 1 and p._pid() == 11204
    assert ("re", "modules", {}) in ctl.log and p.session.image_base == BASE


def test_entities_filter_selection_loads_behaviors_and_memory():
    ctl, p = _page()
    p._req("entities")
    assert p.ent_table.rowCount() == 3 and p.ent_table.item(0, 0).text().startswith("[you]")
    p.ent_filter.setText("bart"); assert p.ent_table.rowCount() == 1
    p.ent_table.selectRow(0)
    ops = [e[1] for e in ctl.log if e[0] == "re"]
    assert "behaviors" in ops and "memory" in ops
    assert p.beh_tree.topLevelItem(0).childCount() == 2                   # inactive + active groups
    assert p.mem_table.rowCount() == 0x200 // 8
    assert "WizPlayerNameBehavior" in p.session.vtables


def test_memory_diff_highlight_purple_vs_cyan_and_snapshot():
    ctl, p = _page()
    p.addr_edit.setText("0x1000")
    p.read_memory(); p.snapshot_baseline(); p.read_memory()               # mock flips the location bytes each read
    assert any(r.is_changed for r in p._rows)
    changed_row = next(i for i, r in enumerate(p._rows) if r.is_changed)
    assert p.mem_table.item(changed_row, 1).background().color().alpha() > 0
    p.copy_offsets(); p.copy_struct("py"); p.copy_struct("c")
    copies = [e[1] for e in ctl.log if e[0] == "copy_text"]
    assert any("+0x" in c for c in copies) and any("ctypes.Structure" in c for c in copies) and any("struct " in c for c in copies)


def test_memory_window_size_options():
    _ctl, p = _page()
    assert [p.size_combo.itemData(i) for i in range(p.size_combo.count())] == [0x200, 0x400]
    p.addr_edit.setText("0x1000"); p.size_combo.setCurrentIndex(1); p.read_memory()
    assert p.mem_table.rowCount() == 0x400 // 8


def test_live_watch_runs_at_5hz_stops_on_hide_tab_change_and_quit():
    _ctl, p = _page()
    assert p.timer.interval() == 200
    p.addr_edit.setText("0x1000"); p.read_memory()
    p.watch_btn.setChecked(True); assert p.timer.isActive()
    p.on_hidden(); assert not p.timer.isActive() and not p.watch_btn.isChecked()
    p.watch_btn.setChecked(True); assert p.timer.isActive()
    p.tabs.changed.emit("health"); assert not p.timer.isActive()
    p.watch_btn.setChecked(True)
    QApplication.instance().aboutToQuit.emit(); assert not p.timer.isActive()


def test_live_watch_needs_target_and_survives_read_errors():
    ctl, p = _page()
    p.watch_btn.setChecked(True); assert not p.timer.isActive()           # no target yet
    p.addr_edit.setText("0x1000"); p.read_memory(); p.watch_btn.setChecked(True)
    for _ in range(3):
        p._on_result({"id": 10**6, "op": "memory", "pid": p._pid(), "ok": False, "error": "MemoryReadError"})
    assert p.timer.isActive() and not p._mem_busy and "zone change" in p.status.text()
    for _ in range(10):
        p._on_result({"id": 10**6, "op": "memory", "pid": p._pid(), "ok": False, "error": "MemoryReadError"})
    assert not p.timer.isActive()                                         # stops after repeated failures


def test_watch_tick_does_not_stack_requests():
    ctl, p = _page()
    p.addr_edit.setText("0x1000"); p.read_memory()
    p._mem_busy = True
    n = len(ctl.log); p._watch_tick(); assert len(ctl.log) == n


def test_stale_replies_are_dropped():
    _ctl, p = _page()
    p._want["entities"] = 50
    p._on_result({"id": 3, "op": "entities", "pid": p._pid(), "ok": True, "data": mock.reply("entities", {})})
    assert p._entities == []


def test_ui_tree_tab_filters_details_and_python_path():
    ctl, p = _page()
    p.ui_refresh.click()
    assert len(p._ui_items) == 5
    p.ui_search.setText("goal")
    assert [i for i, it in p._ui_items.items() if not it.isHidden()] == [0, 2, 3]
    p.ui_search.setText(""); p.ui_visible.setChecked(True); assert p._ui_items[4].isHidden()
    p.ui_visible.setChecked(False)
    p.ui_tree.setCurrentItem(p._ui_items[3])
    d = p.ui_details.toPlainText()
    assert "Root/WindowQuest/txtGoal" in d and "ControlText" in d and "Defeat 3 skeletons" in d and "0x3A000300" in d
    assert p.ui_copy.isEnabled(); p.copy_ui_path()
    assert "get_child_by_name('txtGoal')" in [e[1] for e in ctl.log if e[0] == "copy_text"][-1]


def test_health_tab_colours_and_copy_report():
    ctl, p = _page()
    p.run_health()
    t = p.health_table
    assert t.rowCount() == 4 and "OK 2" in p.health_sum.text() and "FAIL 1" in p.health_sum.text()
    assert [t.item(i, 0).text() for i in range(4)] == ["OK", "OK", "WARN", "FAIL"]
    assert t.item(0, 0).foreground().color().name().lower() == theme.OK.lower()
    assert t.item(2, 0).foreground().color().name().lower() == theme.WARN.lower()
    assert t.item(3, 0).foreground().color().name().lower() == theme.ERR.lower()
    p.copy_report(); assert ("copy_text", "mock report") in ctl.log
    assert "RootWindow" in p.session.rvas


def test_ghidra_export_writes_file(tmp_path, monkeypatch):
    _ctl, p = _page()
    p.run_health()
    out = tmp_path / "g.py"
    monkeypatch.setattr("src.ui.pages.re_studio.QFileDialog.getSaveFileName", lambda *a, **k: (str(out), ""))
    p.export_ghidra()
    src = out.read_text(encoding="utf-8")
    compile(src, "g.py", "exec")
    assert "health_RootWindow" in src and "EXPORTED_IMAGE_BASE = 0x%X" % BASE in src
    monkeypatch.setattr("src.ui.pages.re_studio.QFileDialog.getSaveFileName", lambda *a, **k: ("", ""))
    out.unlink(); p.export_ghidra(); assert not out.exists()


def test_no_client_is_handled():
    _app()
    ctl = MockController(); ctl._raw.clear()
    p = REStudioPage(ctl)
    assert p._pid() == 0
    assert p._req("entities") is False and "No hooked client" in p.status.text()


def test_window_wiring_icon_nav_devutils_button_and_navigate():
    _app()
    from src.ui.icons import icon
    w = MainWindow(MockController())
    assert isinstance(w._pages["restudio"], REStudioPage)
    assert not icon("restudio", theme.ACCENT, 18).isNull()
    w.show_page("devutils"); w._pages["devutils"].re_studio_btn.click()
    assert w.stack.currentWidget() is w._pages["restudio"]
    w._pages["restudio"].addr_edit.setText("0x1000"); w._pages["restudio"].read_memory(); w._pages["restudio"].watch_btn.setChecked(True)
    w.show_page("console"); assert not w._pages["restudio"].timer.isActive()
    from src.ui.legacy_host import PAGE_KEYS
    assert PAGE_KEYS.index("restudio") == PAGE_KEYS.index("devutils") + 1


def test_queue_controller_roundtrip():
    import queue
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui.controller import QueueController

    class _S:
        def get_setting(self, k): return None
    q = queue.Queue()
    c = QueueController(q, _S())
    got = []
    c.re_result.connect(got.append)
    rid = c.re_request("memory", 7, address=0x10, size=0x200)
    sent = q.get_nowait()
    assert sent.com_type is T.REQuery and sent.data == {"id": rid, "op": "memory", "pid": 7, "address": 0x10, "size": 0x200}
    c.on_backend(GUICommand(T.REResult, {"id": rid, "op": "memory", "ok": True, "data": {}}))
    assert got and got[0]["id"] == rid


# ------------------------------------------------------------------ CLI flags
def test_cli_flags():
    from src.cli import DEFAULT_SMOKE_SECONDS, parse_cli
    assert parse_cli([], {}) == (False, None)
    assert parse_cli(["--no-hook"], {}) == (True, None)
    assert parse_cli(["--smoke-test"], {}) == (True, DEFAULT_SMOKE_SECONDS)
    assert parse_cli(["--smoke-test", "2.5"], {}) == (True, 2.5)
    assert parse_cli(["--smoke-test", "0"], {}) == (True, DEFAULT_SMOKE_SECONDS)
    assert parse_cli([], {"EREBUS_NO_HOOK": "1"}) == (True, None)
    assert parse_cli([], {"EREBUS_NO_HOOK": "0"}) == (False, None)
    assert parse_cli(["--whatever", "x"], {}) == (False, None)


def test_no_hook_stub_backend_answers_close_handshake():
    import queue
    from src.cli import start_stub_backend
    from src.gui.commands import GUICommand, GUICommandType as T
    a, b = queue.Queue(), queue.Queue()
    t = start_stub_backend(a, b)
    a.put(GUICommand(T.ToggleOption, None))               # anything else is ignored
    a.put(GUICommand(T.AttemptedClose))
    assert b.get(timeout=3).com_type is T.Close
    t.join(3); assert not t.is_alive()


def test_health_ui_partial_then_final_and_button_reenabled():
    ctl, p = _page()
    p.run_health()                                           # mock answers synchronously with the final reply
    assert p.health_btn.isEnabled() and "Running" not in p.health_sum.text()
    p.health_btn.setEnabled(False); p.health_sum.setText("Running checks...")
    rid = p._want["health"]
    rows = [{"name": "A", "status": "OK", "address": 0, "rva": 0, "value": "", "detail": ""}]
    p._on_result({"id": rid, "op": "health", "pid": p._pid(), "ok": True, "partial": True, "data": {"rows": rows}})
    assert p.health_table.rowCount() == 1 and not p.health_btn.isEnabled() and "Running" in p.health_sum.text()
    p._on_result({"id": rid, "op": "health", "pid": p._pid(), "ok": False, "error": "TimeoutError: x"})
    assert p.health_btn.isEnabled() and "TimeoutError" in p.health_sum.text()
