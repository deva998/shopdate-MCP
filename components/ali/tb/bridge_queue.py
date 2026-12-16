"""Admission control before opening Alibaba's single active Chrome bridge."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import time


@dataclass(eq=False)
class _Ticket:
    ready: asyncio.Future
    priority: int
    queued_at: float


class BridgeQueue:
    def __init__(self):
        self.active = None
        self.pending = []

    def _admit(self):
        if self.active is not None or not self.pending:
            return
        now = time.monotonic()
        # Old requests gradually gain priority. FIFO breaks equal priorities.
        barrier = next((index for index, item in enumerate(self.pending)
                        if item.priority < 0), len(self.pending))
        choices = self.pending[:max(1, barrier)]
        ticket = min(choices, key=lambda item: (
            max(0, item.priority - int((now - item.queued_at) / 15)), item.queued_at))
        self.pending.remove(ticket)
        self.active = ticket
        ticket.ready.set_result(None)

    @asynccontextmanager
    async def reserve(self, priority, timeout):
        ticket = _Ticket(asyncio.get_running_loop().create_future(), priority, time.monotonic())
        self.pending.append(ticket)
        self._admit()
        try:
            await asyncio.wait_for(asyncio.shield(ticket.ready), timeout)
            yield time.monotonic() - ticket.queued_at
        finally:
            if self.active is ticket:
                self.active = None
            elif ticket in self.pending:
                self.pending.remove(ticket)
                ticket.ready.cancel()
            self._admit()


def bridge_priority(argv):
    """None for local commands. Priorities apply only to queued reads."""
    args = list(argv)
    if "--help" in args or "-h" in args:
        return None
    if len(args) >= 4 and args[1:3] == ["-m", "tb"]:
        args = args[3:]
        command = args[0] if args else ""
        if command in {"plugin", "modules"}:
            return None
        if command == "account":
            # Preserve queue order for operations that change the active account.
            return 0 if args[1:2] == ["list"] else -1
        if command == "verified-read":
            tool = args[3] if len(args) > 3 else ""
        else:
            tool = args[1] if len(args) > 1 else ""
    else:
        tool = args[4] if len(args) > 4 and args[3] == "workflow" else ""
    if tool in {"weekly", "ad-review", "refund-origin-analysis", "shop-source-tree", "excel"}:
        return 2
    if tool in {"doctor", "home-overview", "home-table", "grow-factor", "sales"}:
        return 0
    return 1
