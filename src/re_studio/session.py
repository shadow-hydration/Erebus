"""What RE Studio has discovered so far (module base, RTTI vtables, health RVAs, annotated offsets); feeds the
Ghidra exporter. Pure data, GUI-thread only."""
from __future__ import annotations

from src.re_studio.ghidra import build_script

# Offsets verified from wizwalker's CoreObject / ClientObject / BehaviorInstance + src/character_name.py.
KNOWN_OFFSETS: dict[str, list[tuple[int, str]]] = {
    "ClientObject": [(0x48, "global_id_full u64"), (0x50, "perm_id u64"), (0x58, "object_template ptr"),
                     (0x60, "template_id_full u64"), (0x68, "debug_name std::string"), (0x88, "display_key std::string"),
                     (0xA8, "location XYZ f32[3]"), (0xB4, "orientation f32[3]"), (0xC0, "speed_multiplier i16"),
                     (0xC2, "mobile_id u16"), (0xC4, "scale f32"), (0xD0, "parent ptr"),
                     (0xE0, "inactive_behaviors shared vector"), (0x158, "zone_tag_id u32")],
    "WizPlayerNameBehavior": [(0x120, "full name std::string/std::wstring"), (0x170, "first name"), (0x190, "last name")],
    "BehaviorInstance": [(0x68, "behavior_template_name_id u32")],
    "Window": [(0x70, "children shared vector")],
}


class Session:
    def __init__(self):
        self.image_base = 0
        self.module = "WizardGraphicalClient.exe"
        self.vtables: dict[str, int] = {}       # RTTI class -> vtable address
        self.rvas: dict[str, int] = {}          # health label -> absolute address
        self.notes: list[tuple[str, int, str]] = []   # (class, offset, text)

    def set_module(self, base: int, size: int = 0, name: str = ""):
        self.image_base = int(base)
        if name:
            self.module = name

    def add_rtti(self, cls: str, vtable: int):
        if cls and vtable and self.image_base and self.image_base <= vtable < self.image_base + 0x10000000:
            self.vtables.setdefault(cls, int(vtable))

    def add_health(self, rows: list):
        for r in rows:
            a = r.get("address") or 0
            if a and r.get("status") in ("OK", "WARN") and self._in_image(a):
                self.rvas[r["name"]] = int(a)

    def annotate(self, cls: str, off: int, text: str):
        self.notes.append((cls, int(off), text))

    def _in_image(self, a: int) -> bool:
        return bool(self.image_base) and self.image_base <= a < self.image_base + 0x10000000

    def ghidra_data(self):
        labels, comments = [], []
        for cls, vt in self.vtables.items():
            rva = vt - self.image_base
            labels.append((rva, "vtable_" + cls))
            lines = ["RTTI class " + cls + " (vtable)"]
            for off, text in KNOWN_OFFSETS.get(cls, []):
                lines.append("+0x%X %s" % (off, text))
            lines += ["+0x%X %s" % (o, t) for c, o, t in self.notes if c == cls]
            comments.append((rva, "\n".join(lines)))
        for name, a in self.rvas.items():
            labels.append((a - self.image_base, "health_" + name))
            comments.append((a - self.image_base, "Health Monitor: " + name))
        return labels, comments

    def ghidra_script(self) -> str:
        labels, comments = self.ghidra_data()
        return build_script(self.image_base, labels, comments)
