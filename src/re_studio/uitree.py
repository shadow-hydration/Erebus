"""Pure helpers for the UI-tree DevTools: filtering the flat node list and building wizwalker path code."""
from __future__ import annotations


def filter_nodes(nodes: list[dict], query: str = "", visible_only: bool = False, with_text: bool = False) -> set[int]:
    """Ids to show: nodes matching every active filter plus all their ancestors (so the tree stays navigable)."""
    q = (query or "").strip().lower()
    by_id = {n["id"]: n for n in nodes}

    def ok(n) -> bool:
        if visible_only and not n.get("visible", True):
            return False
        if with_text and not n.get("text"):
            return False
        if q and q not in f"{n.get('name', '')} {n.get('cls', '')} {n.get('text', '')}".lower():
            return False
        return True

    keep: set[int] = set()
    for n in nodes:
        if ok(n):
            cur = n["id"]
            while cur != -1 and cur not in keep:
                keep.add(cur)
                cur = by_id.get(cur, {}).get("parent", -1)
    return keep


def python_path(path: list[str], root: str = "client.root_window") -> str:
    """wizwalker code walking from the root window down `path` (path[0] is the root itself)."""
    if len(path) <= 1:
        return f"window = {root}"
    lines = [f"window = {root}"]
    for name in path[1:]:
        lines.append(f"window = await window.get_child_by_name({name!r})")
    return "\n".join(lines)


def path_text(path: list[str]) -> str:
    return "/".join(path)
