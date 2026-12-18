"""RootWindow / UI tree helpers (ErebusClient.ui): bounded breadth-first walks, never unbounded recursion."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional

DEFAULT_BUDGET = 2000


@dataclass
class UINode:
    path: tuple
    name: str
    visible: Optional[bool] = None
    text: str = ""


async def _safe(coro, default=None):
    try:
        return await coro
    except Exception:
        return default


class UITree:
    def __init__(self, client):
        self.client = client

    async def root(self):
        return self.client.root_window

    async def walk(self, budget: int = DEFAULT_BUDGET, max_depth: int = 24, with_text: bool = False) -> list[UINode]:
        root = await self.root()
        out: list[UINode] = []
        q = deque([(root, (await _safe(root.name(), "root") or "root",), 0)])
        seen = set()
        while q and len(out) < budget:
            win, path, depth = q.popleft()
            addr = await _safe(win.read_base_address(), None)
            if addr in seen:
                continue
            seen.add(addr)
            flags = await _safe(win.flags(), None)
            visible = None if flags is None else bool(getattr(flags, "value", flags) & 1)
            text = (await _safe(win.maybe_text(), "") or "") if with_text else ""
            out.append(UINode(path, path[-1], visible, text))
            if depth >= max_depth:
                continue
            for child in await _safe(win.children(), []) or []:
                q.append((child, path + (await _safe(child.name(), "?") or "?",), depth + 1))
        return out

    async def find(self, name: str, budget: int = DEFAULT_BUDGET):
        """First window called `name` (breadth-first), or None."""
        root = await self.root()
        q = deque([root])
        visited = 0
        while q and visited < budget:
            win = q.popleft()
            visited += 1
            if await _safe(win.name(), None) == name:
                return win
            q.extend(await _safe(win.children(), []) or [])
        return None
