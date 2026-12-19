"""`clickwindow` for bot scripts (legacy and ShadowLang), one client or `mass` (v1.2.5 fix).

Field report: `mass clickwindow [...]` "does not work". Cause: since the v1.2.2 click guards, `MouseHandler.click_window`
raises `UnsafeClick` for a node that exists in the UI tree but is hidden (it or an ancestor). Wizard101 keeps closed
popups / buttons in the tree, so on a `mass` line it is enough that ONE client has the node hidden:
  * legacy bots: `asyncio.gather` re-raised that client's `UnsafeClick` and the bot stopped with an error;
  * ShadowLang: the `TaskGroup` cancelled the click on every other client, then the bot stopped;
  * a path that was not found did nothing and logged nothing, so a typo looked like a broken command.
Also the path search took the FIRST node with a matching name, even when a sibling with the same name was the visible one.

Now every client is handled on its own: the node is searched (exact names first, then names compared without case /
surrounding spaces, then a unique search of the last name below the deepest node found), a visible match is preferred,
the click goes through the normal guards, and each client gets one log line (`clicked`, `window not found`, `refused:
...`, `error: ...`). One client failing never stops or cancels the others, and the bot keeps running like the original
Deimos command did."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

from loguru import logger

CLICK_TIMEOUT_S = 10.0          # a client that hangs (memory read / hook) never blocks the others
SEARCH_MAX_NODES = 4000         # bound for the fallback name search below the deepest matched node

CLICKED, NOT_FOUND, REFUSED, ERROR = "clicked", "not_found", "refused", "error"


@dataclass
class ClickResult:
    client: str
    status: str
    detail: str = ""
    how: str = ""               # 'exact' | 'tolerant' | 'search'

    @property
    def ok(self) -> bool:
        return self.status == CLICKED


def normalize_path(path) -> list[str]:
    """A window path as a list of names: list / tuple as is, a string split on '/' or ','; blanks dropped."""
    if path is None:
        return []
    if isinstance(path, str):
        sep = "/" if "/" in path else ","
        parts = path.strip().strip("[]").split(sep)
    else:
        parts = list(path)
    out = []
    for p in parts:
        s = str(p).strip().strip("'\"").strip()
        if s:
            out.append(s)
    return out


def client_label(client) -> str:
    title = str(getattr(client, "title", "") or "?")
    try:
        from src.client_registry import registry
        lab = registry.label(getattr(client, "window_handle", 0))
        if lab and not lab.endswith("?") and lab.lower() != title.lower():
            return f"{lab} ({title})"
    except Exception:
        pass
    return title


async def _name(w) -> str:
    try:
        return str(await w.name() or "")
    except Exception:
        return ""


async def _children(w) -> list:
    try:
        return list(await w.children())
    except Exception:
        return []


async def _visible(w) -> bool:
    try:
        from src.erebus_core.memory.resolve import effective_visible
        return bool(await effective_visible(w))
    except Exception:
        return False


def _same(a: str, b: str, tolerant: bool) -> bool:
    return a.strip().casefold() == b.strip().casefold() if tolerant else a == b


async def _follow(root, path: list[str], tolerant: bool) -> tuple[list, int]:
    """Every node reached by `path` (all same-name branches), and the depth of the deepest level matched."""
    level, depth = [root], 0
    for name in path:
        nxt = []
        for w in level:
            for c in await _children(w):
                if _same(await _name(c), name, tolerant):
                    nxt.append(c)
        if not nxt:
            return [], depth
        level, depth = nxt, depth + 1
    return level, depth


async def _search_below(roots: list, name: str) -> list:
    """Nodes named `name` (case / spaces ignored) anywhere below `roots`, bounded."""
    out, queue, seen = [], list(roots), 0
    while queue and seen < SEARCH_MAX_NODES:
        w = queue.pop(0)
        for c in await _children(w):
            seen += 1
            if _same(await _name(c), name, True):
                out.append(c)
            queue.append(c)
    return out


async def _prefer_visible(nodes: list):
    for w in nodes:
        if await _visible(w):
            return w
    return nodes[0] if nodes else None


async def find_window(root, path) -> tuple[Optional[object], str]:
    """(node, how) for a window path, or (None, reason). Exact names, then tolerant names, then a unique search of the
    last name below the deepest node matched, when at least the top-level window matched (an extra / missing container
    level). A visible match is preferred."""
    names = normalize_path(path)
    if root is None or not names:
        return None, "empty path" if not names else "no UI root"
    deepest = 0
    for tolerant, how in ((False, "exact"), (True, "tolerant")):
        nodes, depth = await _follow(root, names, tolerant)
        if nodes:
            return await _prefer_visible(nodes), how
        deepest = max(deepest, depth)
    found = []
    if deepest >= 1:                       # the top-level window must match: never search the whole tree blindly
        base_nodes, _ = await _follow(root, names[:deepest], True)
        found = await _search_below(base_nodes, names[-1])
    if found:
        visible = [w for w in found if await _visible(w)]
        if len(visible) == 1:
            return visible[0], "search"
        if len(found) == 1:
            return found[0], "search"
        return None, f"'{names[-1]}' is ambiguous ({len(found)} nodes, {len(visible)} visible)"
    missing = names[deepest] if deepest < len(names) else names[-1]
    return None, f"'{missing}' not found under '{'/'.join(names[:deepest]) or 'root'}'"


async def click_window_report(client, path) -> ClickResult:
    """Find and click one window on one client; never raises (except cancellation)."""
    label, names = client_label(client), normalize_path(path)
    shown = "/".join(names)
    try:
        node, how = await find_window(getattr(client, "root_window", None), names)
        if node is None:
            res = ClickResult(label, NOT_FOUND, how)
        else:
            from src.erebus_core.mouse_handler import UnsafeClick
            try:
                async with client.mouse_handler:
                    await client.mouse_handler.click_window(node)
                res = ClickResult(label, CLICKED, "", how)
            except UnsafeClick as e:
                res = ClickResult(label, REFUSED, e.reason, how)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        res = ClickResult(label, ERROR, f"{type(e).__name__}: {e}")
    _log(res, shown)
    return res


def _log(res: ClickResult, shown: str):
    if res.status == CLICKED:
        extra = "" if res.how in ("", "exact") else f" (found by {res.how} match)"
        logger.info(f"[clickwindow] {res.client}: clicked {shown}{extra}")
    elif res.status == NOT_FOUND:
        logger.warning(f"[clickwindow] {res.client}: window not found {shown} - {res.detail}")
    elif res.status == REFUSED:
        logger.warning(f"[clickwindow] {res.client}: found {shown}, click refused - {res.detail}")
    else:
        logger.error(f"[clickwindow] {res.client}: {shown} failed - {res.detail}")


async def _bounded(client, path, timeout: float) -> ClickResult:
    try:
        return await asyncio.wait_for(click_window_report(client, path), timeout)
    except asyncio.TimeoutError:
        res = ClickResult(client_label(client), ERROR, f"timed out after {timeout:.0f}s")
        _log(res, "/".join(normalize_path(path)))
        return res


async def mass_click_window(clients, path, *, timeout: float = CLICK_TIMEOUT_S) -> list[ClickResult]:
    """Click `path` on every client in parallel; one result per client, in order. Never raises for a single client."""
    clients = list(clients or [])
    if not clients:
        logger.warning("[clickwindow] no clients selected")
        return []
    results = list(await asyncio.gather(*[_bounded(c, path, timeout) for c in clients]))
    ok = sum(r.ok for r in results)
    if len(results) > 1 or not ok:
        logger.info(f"[clickwindow] {'/'.join(normalize_path(path))}: clicked on {ok}/{len(results)} client(s)")
    return results
