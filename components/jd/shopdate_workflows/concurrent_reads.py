"""Share only overlapping reads in one MCP server. No persistent result cache."""
import asyncio
from dataclasses import dataclass


@dataclass
class _Read:
    task: asyncio.Task
    waiters: int = 0


class ConcurrentReads:
    def __init__(self):
        self.pending = {}

    def active(self, argv, **options):
        read = self.pending.get((tuple(argv), tuple(sorted(options.items()))))
        return read is not None and not read.task.done()

    def predecessors(self, argv, **options):
        # Only depend on earlier submissions. Two overlapping windows must never
        # wait on each other. The caller joins before the next event-loop yield.
        options = tuple(sorted(options.items()))
        for (args, opts), read in self.pending.items():
            if (args, opts) == (tuple(argv), options):
                break
            if opts == options and not read.task.done():
                yield args, read.task

    async def run(self, execute, argv, **options):
        key = (tuple(argv), tuple(sorted(options.items())))
        read = self.pending.get(key)
        if read is None or read.task.done():
            read = _Read(asyncio.create_task(execute(argv, **options)))
            self.pending[key] = read
        read.waiters += 1
        try:
            return await asyncio.shield(read.task)
        finally:
            read.waiters -= 1
            if not read.waiters:
                if self.pending.get(key) is read:
                    del self.pending[key]
                if not read.task.done():
                    read.task.cancel()
                    await asyncio.gather(read.task, return_exceptions=True)
                elif not read.task.cancelled():
                    read.task.exception()  # A cancelled waiter can race a failed read.
