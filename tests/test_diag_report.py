"""Diagnostic report presentation: client.duel out of combat is not FAIL; UI visibility counts ancestors."""
import asyncio
from types import SimpleNamespace as NS

from src.re_studio import readers


def test_duel_row_status():
    f = readers.duel_row_status
    assert f(True, 0x1000, "planning") == "OK"
    assert f(False, 0x1000, "ended") == "WARN"                  # a pointer that is not a Duel
    assert f(False, 0, "ended") == "INFO" and f(False, 0, None) == "INFO"   # out of combat: expected
    assert f(False, 0, "planning") == "FAIL"                    # active phase but no duel found: real failure


class W:
    def __init__(self, vis, parent=None, addr=0):
        self._v, self._p, self._a = vis, parent, addr

    async def is_visible(self): return self._v
    async def read_base_address(self): return self._a

    async def parent(self): return self._p


def test_effective_visible_count_checks_ancestors():
    root = W(True, None, 1)
    planning_hidden = W(False, root, 2)
    card_in_hidden = W(True, planning_hidden, 3)                # own flag visible, but PlanningPhase hidden
    card_ok = W(True, root, 4)
    n = asyncio.run(readers.effective_visible_count([card_in_hidden, card_ok, planning_hidden]))
    assert n == 1                                               # only card_ok (was 2 with the flag-only check)
    assert asyncio.run(readers.effective_visible_count([])) == 0 and asyncio.run(readers.effective_visible_count(None)) == 0


def test_combat_diagnostics_out_of_combat_has_no_duel_fail(monkeypatch):
    from src.erebus_core.memory import resolve as R
    phase = NS(name="ended")
    duel = NS(read_base_address=_const(0), duel_phase=_const(phase))
    ph_hidden = W(False, W(True, None, 1), 2)
    child = W(True, ph_hidden, 3)

    class Root:
        async def get_windows_with_name(self, name):
            return [child] if name in ("Card1", "SpellSelection") else []

    async def no_dd(c): return {}
    async def ib(deep=False): return False
    async def ld(): return False, ""
    client = NS(duel=duel, root_window=Root(), in_battle=ib, is_loading_detail=ld, in_combat=False)
    monkeypatch.setattr(R, "diagnose_duel", no_dd)

    async def no_dlg(*a, **k): return False
    monkeypatch.setattr("src.utils.is_visible_by_path", no_dlg)

    async def no_tree(c, max_children=14): return []
    monkeypatch.setattr(readers, "spell_selection_tree", no_tree)
    rows = {r["name"]: r for r in asyncio.run(readers.combat_diagnostics(client))}
    assert rows["client.duel"]["status"] == "INFO"
    assert rows["UI Card1"]["value"] == "1 found, 0 visible" and rows["UI Card1"]["status"] == "WARN"
    text = readers.report_text(list(rows.values()), "(pid 1)")
    assert text.startswith("Erebus offset / AOB report") and "[FAIL] client.duel" not in text


def _const(v):
    async def f(*a, **k): return v
    return f
