"""Backend dispatcher: runs RE requests on the asyncio worker and replies with plain data (no wizwalker objects
cross to the GUI thread). Request: {id, op, pid, ...}; reply: {id, op, pid, ok, data | error}."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from loguru import logger

from src.re_studio import readers
from src.re_studio.decode import decode_rows

HEALTH_TOTAL_TIMEOUT = 120.0
OPS = ("modules", "entities", "behaviors", "memory", "ui_tree", "health")


class REService:
    def __init__(self, get_clients: Callable[[], list], to_gui: Callable[[dict], None]):
        self._get_clients = get_clients
        self._to_gui = to_gui

    def _client(self, pid: int):
        cl = list(self._get_clients())
        for c in cl:
            if getattr(c, "process_id", None) == pid:
                return c
        return cl[0] if cl and not pid else None

    async def handle(self, req: dict):
        rid, op, pid = req.get("id", 0), req.get("op", ""), int(req.get("pid") or 0)
        reply: dict[str, Any] = {"id": rid, "op": op, "pid": pid, "ok": False}
        try:
            if op not in OPS:
                raise ValueError(f"unknown RE op {op!r}")
            client = self._client(pid)
            if client is None:
                raise LookupError("no hooked client for this selection")
            reply["pid"] = client.process_id
            if op == "health":
                reply["data"] = await asyncio.wait_for(self._health(client, req, rid, reply["pid"]), HEALTH_TOTAL_TIMEOUT)
            else:
                reply["data"] = await self._run(client, op, req)
            reply["ok"] = True
        except (asyncio.TimeoutError, TimeoutError):
            reply["error"] = f"TimeoutError: {op} did not finish in time"
        except Exception as e:
            reply["error"] = f"{type(e).__name__}: {e}"
            logger.debug(f"re_studio {op}: {reply['error']}")
        self._to_gui(reply)
        return reply

    async def _health(self, client, req: dict, rid, pid):
        def partial(rows):                                   # progressive flush: the GUI shows what is known so far
            self._to_gui({"id": rid, "op": "health", "pid": pid, "ok": True, "partial": True, "data": {"rows": rows, "report": ""}})
        rows = await readers.health_check(client, bool(req.get("scan", True)), on_rows=partial)
        return {"rows": rows, "report": readers.report_text(rows, f"(pid {client.process_id})")}

    async def _run(self, client, op: str, req: dict):
        if op == "modules":
            return await readers.module_info(client)
        if op == "entities":
            return await readers.list_entities(client)
        if op == "behaviors":
            return await readers.behavior_tree(client, int(req["address"]))
        if op == "ui_tree":
            return await readers.ui_tree(client)
        if op == "health":
            rows = await readers.health_check(client, bool(req.get("scan", True)))
            return {"rows": rows, "report": readers.report_text(rows, f"(pid {client.process_id})")}
        if op == "memory":
            addr, size = int(req["address"]), min(max(int(req.get("size", 0x200)), 0x10), 0x1000)
            data = await readers.read_memory(client, addr, size)
            rtti = await readers.resolve_rtti_in(client, data) if req.get("rtti", True) else {}
            return {"address": addr, "size": len(data), "hex": data.hex(), "rtti": rtti}
        raise ValueError(op)


def rows_from_reply(reply_data: dict, prev_hex: str | None = None):
    """GUI helper: decode a 'memory' reply into Row objects (diffed against a previous hex string)."""
    data = bytes.fromhex(reply_data["hex"])
    prev = bytes.fromhex(prev_hex) if prev_hex else None
    return decode_rows(data, prev, {int(k): v for k, v in (reply_data.get("rtti") or {}).items()})
