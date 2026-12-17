"""Ghidra script generator (Jython 2.7 compatible: no f-strings). RVA based, so the labels follow
currentProgram.getImageBase() whatever base the program was imported at."""
from __future__ import annotations

import re
import time


def _ident(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", s or "")
    return s if s and not s[0].isdigit() else "_" + s


def build_script(image_base: int, labels: list, comments: list, title: str = "Erebus RE Studio export") -> str:
    """labels: [(rva, name)], comments: [(rva, text)]. Returns the .py source."""
    lab = sorted({(int(r), _ident(n)) for r, n in labels})
    com: dict[int, list[str]] = {}
    for r, t in comments:
        com.setdefault(int(r), []).append(str(t))
    out = [
        "# " + title,
        "# Generated " + time.strftime("%Y-%m-%d %H:%M:%S") + " from a live client; exported ImageBase = 0x%X" % image_base,
        "# @category Erebus",
        "# Run from Ghidra's Script Manager on WizardGraphicalClient.exe (Jython).",
        "",
        "EXPORTED_IMAGE_BASE = 0x%X" % image_base,
        "LABELS = [",
    ]
    out += ['    (0x%X, "%s"),' % (r, n) for r, n in lab]
    out += ["]", "COMMENTS = ["]
    for r in sorted(com):
        text = "\\n".join(t.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") for t in com[r])
        out.append('    (0x%X, "%s"),' % (r, text))
    out += [
        "]",
        "",
        "base = currentProgram.getImageBase()",
        "print('ImageBase in Ghidra: %s (exported: 0x%X)' % (base, EXPORTED_IMAGE_BASE))",
        "done = 0",
        "for rva, name in LABELS:",
        "    addr = base.add(rva)",
        "    if currentProgram.getMemory().contains(addr):",
        "        createLabel(addr, name, True)",
        "        done += 1",
        "    else:",
        "        print('skip label %s: 0x%X outside program' % (name, rva))",
        "for rva, text in COMMENTS:",
        "    addr = base.add(rva)",
        "    if currentProgram.getMemory().contains(addr):",
        "        setPlateComment(addr, text)",
        "        done += 1",
        "print('Erebus: applied %d annotations' % done)",
        "",
    ]
    return "\n".join(out)
