from src import tiling
from src.gui import palette
from src.gui.commands import GUICommandType as T
from src.gui.shell import parse_hotkey
from src.waypoints import WaypointStore

SC = [{"name": "All_Zeke-Eloise_quests.txt", "path": "p", "valid": True}, {"name": "bad.txt", "path": "q", "valid": False}]


def test_palette_commands():
    k = lambda q: [(a.kind, a.data) for a in palette.query(q, SC, [{"name": "home"}])[:1]]
    assert k("run zeke") == [(T.RunScript, "p")]
    assert k("run bad") == []  # invalid scripts are not runnable
    assert k("speed 2.5") == [(T.SetSpeed, 2.5)]
    assert k("tile 2") == [(T.TileClients, ("split", 0))]
    assert k("tile 4") == [(T.TileClients, ("grid", 0))]
    assert k("stop bot")[0][0] == T.KillBot
    assert k("scan downloads")[0][0] == T.ScanScripts
    assert k("tp quest")[0][0] == T.TeleportQuest
    assert k("reattach")[0][0] == T.Reattach
    assert k("profile farming") == [(T.ApplyProfile, "Farming")]
    assert k("hud")[0][0] == "local:hud"
    assert k("tp home") == [(T.TeleportWaypoint, "home")]


def test_tiling_presets():
    w = tiling.Rect(0, 0, 1920, 1000)
    assert tiling.compute_tiles("focus", w, 1) == [w]
    assert tiling.compute_tiles("split", w, 2) == [tiling.Rect(0, 0, 960, 1000), tiling.Rect(960, 0, 960, 1000)]
    g = tiling.compute_tiles("grid", w, 4)
    assert len(set(g)) == 4 and sum(r.w * r.h for r in g) == 1920 * 1000
    assert len(tiling.compute_tiles("grid", w, 6)) == 6


def test_hotkey_parsing():
    assert parse_hotkey("Insert") == (0, 0x2D)
    assert parse_hotkey("Ctrl+Alt+F5") == (3, 0x74)


def test_waypoints_roundtrip_and_corrupt_file(tmp_path):
    p = tmp_path / "wp.json"
    s = WaypointStore(p)
    s.save("Home", "WizardCity/Ravenwood", 1, 2, 3)
    assert WaypointStore(p).get("home").zone == "WizardCity/Ravenwood"
    p.write_text("nope")
    assert WaypointStore(p).all() == []
