"""Deterministic fake replies for MockController / tests (same shapes the backend service produces)."""
from __future__ import annotations

import struct

BASE = 0x7FF600000000
_tick = [0]


def _mem(size: int, tick: int) -> bytes:
    b = bytearray(size)
    struct.pack_into("<Q", b, 0, BASE + 0x1A2B3C0)                    # vtable pointer
    struct.pack_into("<Q", b, 0x48, 0x4A00000001F221)                 # global id
    struct.pack_into("<3f", b, 0xA8, 10.5 + tick, -20.25, 3.0)        # location
    b[0x120:0x120 + 40] = "Test Wizard".encode("utf-16-le").ljust(40, b"\0")
    struct.pack_into("<Q", b, 0xD0, BASE + 0x2000000)                 # parent ptr
    return bytes(b)


def reply(op: str, args: dict) -> dict:
    if op == "modules":
        return {"name": "WizardGraphicalClient.exe", "base": BASE, "size": 0x4000000}
    if op == "entities":
        return [
            {"address": 0x1F000000, "local": True, "name": "Wizard", "global_id": 0x4A00000001F221, "template_id": 77,
             "rtti": "ClientObject", "vtable": BASE + 0x1A2B3C0, "distance": 0.0},
            {"address": 0x1F001000, "local": False, "name": "Bartleby", "global_id": 0x4A00000001F300, "template_id": 12,
             "rtti": "ClientObject", "vtable": BASE + 0x1A2B3C0, "distance": 42.5},
            {"address": 0x1F002000, "local": False, "name": "Mob_Skeleton", "global_id": 0x4A00000001F400, "template_id": 9,
             "rtti": "ClientObject", "vtable": BASE + 0x1A2B3C0, "distance": 120.0},
        ]
    if op == "behaviors":
        return {"address": args.get("address", 0), "rtti": "ClientObject", "vtable": BASE + 0x1A2B3C0,
                "inactive": [{"address": 0x2A000000, "rtti": "WizPlayerNameBehavior", "vtable": BASE + 0x1C00000,
                              "template": "WizPlayerNameBehavior", "vector_offset": 0xE0},
                             {"address": 0x2A001000, "rtti": "ClientWizInventoryBehavior", "vtable": BASE + 0x1C10000,
                              "template": "BasicInventoryBehavior", "vector_offset": 0xE0}],
                "active": [{"address": 0x2A002000, "rtti": "AnimationBehavior", "vtable": BASE + 0x1C20000,
                            "template": "", "vector_offset": 0xF8}]}
    if op == "memory":
        size = int(args.get("size", 0x200))
        _tick[0] += 1
        return {"address": args.get("address", 0), "size": size, "hex": _mem(size, _tick[0] % 2).hex(),
                "rtti": {0xD0: "ClientObject"}}
    if op == "ui_tree":
        def n(i, p, name, cls, text, vis=True):
            return {"id": i, "parent": p, "name": name, "cls": cls, "text": text, "rect": (0, 0, 100, 20), "visible": vis,
                    "address": 0x3A000000 + i * 0x100, "path": []}
        nodes = [n(0, -1, "Root", "Window", ""), n(1, 0, "WorldView", "Window", ""), n(2, 0, "WindowQuest", "Window", ""),
                 n(3, 2, "txtGoal", "ControlText", "Defeat 3 skeletons"), n(4, 1, "Hidden", "Window", "secret", False)]
        names = {0: ["Root"], 1: ["Root", "WorldView"], 2: ["Root", "WindowQuest"], 3: ["Root", "WindowQuest", "txtGoal"],
                 4: ["Root", "WorldView", "Hidden"]}
        for x in nodes:
            x["path"] = names[x["id"]]
        return nodes
    if op == "health":
        rows = [{"name": "BaseAddress", "status": "OK", "address": BASE, "rva": 0, "value": "size 0x4000000", "detail": ""},
                {"name": "RootWindow", "status": "OK", "address": BASE + 0x1000, "rva": 0x1000, "value": "Window", "detail": ""},
                {"name": "WizPlayerNameBehavior+0x170", "status": "WARN", "address": 0, "rva": 0, "value": "",
                 "detail": "empty"},
                {"name": "AOB PlayerHook", "status": "FAIL", "address": 0, "rva": 0, "value": "", "detail": "pattern not found"}]
        return {"rows": rows, "report": "mock report"}
    raise ValueError(op)
