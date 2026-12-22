"""Download one file: many chunks at once, in any order, resumable at any point."""

import asyncio
import errno
import itertools
import shutil
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telethon import errors

from .account import Account
from .errors import DiskFull, TgdlError
from .media import Media
from .naming import numbered
from .partial import Partial
from .pool import CHUNK, REQUESTS_PER_LINK, Pool

SAVE_MAP_EVERY = 3.0  # seconds; all that a sudden power loss can cost
SPARE_ROOM = 50 * 1024 * 1024

_STALE_REFERENCE = (
    errors.FileReferenceExpiredError,
    errors.FileReferenceInvalidError,
    errors.FileReferenceEmptyError,
)


@dataclass(eq=False, slots=True)
class Transfer:
    """One file on its way, and how far it is."""

    media: Media
    done: int = 0  # bytes on disk
    received: int = 0  # of those, how many came over the network just now


class Engine:
    """Use as `async with Engine(...)`."""

    def __init__(
        self,
        account: Account,
        links: int,
        look_again: Callable[[Media], Awaitable[Media]],
    ):
        self.look_again = look_again  # reads the post once more, for fresh access to its file
        self._account = account
        self._links = links
        self._pools: dict[int, Pool] = {}
        self._disk = ThreadPoolExecutor(4, thread_name_prefix="disk")

    @property
    def most_on_the_way(self) -> int:
        """Bytes that may be requested at once. Less work than this leaves connections idle."""
        return self._links * REQUESTS_PER_LINK * CHUNK

    @property
    def pools(self) -> list[Pool]:
        return list(self._pools.values())

    async def __aenter__(self) -> "Engine":
        return self

    async def __aexit__(self, *_: object) -> None:
        await asyncio.gather(*(pool.close() for pool in self.pools))
        self._disk.shutdown()

    async def download(self, transfer: Transfer, root: Path, folder: Path) -> Path:
        """Fetch a file into `folder`. If stopped, the next call continues where this one was."""
        media = transfer.media
        partial = await self._on_disk(Partial, root, media.key, media.size, CHUNK)
        try:
            transfer.done = partial.done_bytes
            _check_room(root, media.size - transfer.done)
            await self._fill(partial, transfer)
            return await self._on_disk(partial.finish, folder, _names(media))
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise _no_room(root) from None
            raise
        finally:
            partial.close()

    async def _fill(self, partial: Partial, transfer: Transfer) -> None:
        file = _Remote(self, transfer.media)
        todo = partial.missing()
        queue = iter(todo)

        async def work() -> None:
            for index in queue:
                data = await file.read(index * CHUNK, partial.length(index))
                await self._on_disk(partial.write, index, data)
                transfer.done += len(data)
                transfer.received += len(data)

        async def keep_map() -> None:
            while True:
                await asyncio.sleep(SAVE_MAP_EVERY)
                await self._on_disk(partial.save_map)

        workers = min(len(todo), self._links * REQUESTS_PER_LINK)
        mapper = asyncio.create_task(keep_map())
        try:
            await _all_or_nothing([asyncio.create_task(work()) for _ in range(workers)])
        except BaseException:
            await asyncio.shield(self._on_disk(partial.save_map))
            raise
        finally:
            mapper.cancel()

    def pool(self, dc_id: int) -> Pool:
        if dc_id not in self._pools:
            self._pools[dc_id] = Pool(self._account, dc_id, self._links)
        return self._pools[dc_id]

    def _on_disk(self, work: Callable[..., Any], *arguments: Any) -> Awaitable[Any]:
        return asyncio.get_running_loop().run_in_executor(self._disk, work, *arguments)


class _Remote:
    """A file on Telegram's side, wherever it moves and however often access to it expires."""

    def __init__(self, engine: Engine, media: Media):
        self._engine = engine
        self._media = media
        self._dc_id = media.dc_id
        self._location = media.location
        self._renewing = asyncio.Lock()

    async def read(self, offset: int, length: int) -> bytes:
        for _ in range(4):
            data = await self._fetch(offset)
            if len(data) == length:
                return data
        raise TgdlError("Telegram keeps sending only a part of this file.")

    async def _fetch(self, offset: int) -> bytes:
        for _ in range(8):
            location = self._location
            try:
                return await self._engine.pool(self._dc_id).fetch(location, offset)
            except errors.FileMigrateError as error:
                self._dc_id = error.new_dc
            except _STALE_REFERENCE:
                await self._renew(location)
        raise TgdlError("Telegram keeps refusing access to this file.")

    async def _renew(self, stale: Any) -> None:
        """Access to a file runs out after a while. Get it again."""
        async with self._renewing:
            if self._location is not stale:
                return  # another chunk ran into this first
            fresh = await self._engine.look_again(self._media)
            if fresh.key != self._media.key:
                raise TgdlError("The post was edited and now has a different file.")
            self._location = fresh.location


async def _all_or_nothing(tasks: list[asyncio.Task[None]]) -> None:
    """Wait for all tasks. When one fails, stop the others and raise its error."""
    try:
        if tasks:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _names(media: Media) -> Iterator[str]:
    """The file's own name, and what to call it if that is taken."""
    yield media.name
    yield numbered(media.name, f"{media.post_id}")
    for count in itertools.count(2):
        yield numbered(media.name, f"{media.post_id}-{count}")


def _check_room(root: Path, needed: int) -> None:
    if shutil.disk_usage(root).free < needed + SPARE_ROOM:
        raise _no_room(root)


def _no_room(root: Path) -> DiskFull:
    free = shutil.disk_usage(root).free / 1024**3
    return DiskFull(
        f"Not enough free space: {free:.1f} GB left in {root}",
        "Free some space or choose another folder with --out. Finished parts are kept.",
    )
