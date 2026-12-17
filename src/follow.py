"""Active-window follow for Speedhack / Freecam: only the client that has the focus is affected."""
from __future__ import annotations


def choose_target(clients, is_foreground, last=None):
    """Focused client; else the last one that was selected (while the user is inside erebus); else the first."""
    clients = list(clients)
    for c in clients:
        if is_foreground(c):
            return c
    if last is not None and last in clients:
        return last
    return clients[0] if clients else None


def speed_plan(clients, target, raw_speed: int, originals: dict, pid=lambda c: c.process_id):
    """[(client, wanted raw value)]: the multiplier for `target`, the saved original speed for every other client.
    Clients whose original speed was never captured are left alone (nothing safe to write)."""
    plan = []
    for c in clients:
        if c is target:
            plan.append((c, raw_speed))
        elif pid(c) in originals:
            plan.append((c, originals[pid(c)]))
    return plan
