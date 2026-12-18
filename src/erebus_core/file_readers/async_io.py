"""Async file access on the default executor (stdlib only)."""
import asyncio


class _AsyncFile:
    """Tiny stdlib replacement for aiofiles: file I/O runs in the default executor."""

    def __init__(self, path, mode="r"):
        self._path, self._mode, self._fh = path, mode, None

    async def __aenter__(self):
        loop = asyncio.get_running_loop()
        enc = None if "b" in self._mode else "utf-8"
        self._fh = await loop.run_in_executor(None, lambda: open(self._path, self._mode, encoding=enc))
        return self

    async def __aexit__(self, *exc):
        await asyncio.get_running_loop().run_in_executor(None, self._fh.close)

    async def read(self, *args):
        return await asyncio.get_running_loop().run_in_executor(None, self._fh.read, *args)

    async def write(self, data):
        return await asyncio.get_running_loop().run_in_executor(None, self._fh.write, data)

    async def seek(self, *args):
        return await asyncio.get_running_loop().run_in_executor(None, self._fh.seek, *args)


def async_open(path, mode="r"):
    return _AsyncFile(path, mode)
