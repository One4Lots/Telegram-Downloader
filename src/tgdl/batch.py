"""Download many files: which ones, in what order, and how many at once."""

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from telethon.errors import RPCError

from . import ui
from .engine import Engine, Transfer
from .errors import Halt, TgdlError
from .history import History
from .media import Media, chat_title
from .naming import clean

log = logging.getLogger(__name__)

MOST_FILES_AT_ONCE = 32


@dataclass
class Plan:
    new: list[Media] = field(default_factory=list)
    here: list[Path] = field(default_factory=list)  # still on the phone
    gone: list[Media] = field(default_factory=list)  # downloaded before, then moved or deleted


def folder_of(media: Media, root: Path) -> Path:
    return root / (clean(chat_title(media.chat)) or "Chat")


def make_plan(files: Iterable[Media], history: History, root: Path) -> Plan:
    """Sort out files that were downloaded before, and files that were posted twice."""
    plan = Plan()
    for media in {media.key: media for media in files}.values():
        known = history.path_of(media.key)
        path = known or folder_of(media, root) / media.name
        try:
            is_here = path.stat().st_size == media.size
        except OSError:
            is_here = False
        if is_here:
            plan.here.append(path)
        elif known:
            plan.gone.append(media)
        else:
            plan.new.append(media)
    return plan


class Batch:
    def __init__(self, engine: Engine, history: History, root: Path, files: list[Media]):
        self._engine = engine
        self._history = history
        self._root = root
        self.files = files
        self.active: list[Transfer] = []
        self.saved: list[Path] = []
        self.failed = 0
        self.seconds = 0.0
        self._received = 0  # by files that are no longer active
        self._left = sum(media.size for media in files)  # of files that are not over yet

    @property
    def received(self) -> int:
        """Bytes that came over the network."""
        return self._received + sum(transfer.received for transfer in self.active)

    @property
    def left(self) -> int:
        """Bytes still to come."""
        return self._left - sum(transfer.done for transfer in self.active)

    async def run(self) -> None:
        """Download everything. One bad file does not stop the others, a `Halt` does."""
        started = time.monotonic()
        try:
            async with asyncio.TaskGroup() as group:
                for media in self.files:
                    while self._is_busy():
                        await asyncio.sleep(0.1)
                    transfer = Transfer(media)
                    self.active.append(transfer)
                    group.create_task(self._download(transfer))
        except ExceptionGroup as problems:
            raise problems.exceptions[0] from None
        finally:
            self.seconds = time.monotonic() - started

    def _is_busy(self) -> bool:
        """Whether the files in progress are enough to keep all connections busy.

        So big files come one after the other, and the first is ready to watch
        as early as possible, but small ones do not leave the line half empty.
        """
        waiting = sum(transfer.media.size - transfer.done for transfer in self.active)
        return waiting >= self._engine.most_on_the_way or len(self.active) >= MOST_FILES_AT_ONCE

    async def _download(self, transfer: Transfer) -> None:
        media, problem = transfer.media, ""
        try:
            path = await self._engine.download(transfer, self._root, folder_of(media, self._root))
        except Halt:
            raise
        except TgdlError as error:
            problem = str(error)
        except RPCError as error:
            problem = f"Telegram says {error.message}"
            log.warning("%s: %r", media.key, error)
        except OSError as error:
            problem = f"Cannot save it: {error.strerror or error}"
            log.warning("%s: %r", media.key, error)
        except Exception as error:
            problem = f"Unexpected problem: {error!r}"
            log.exception("%s failed", media.key)
        finally:
            self.active.remove(transfer)
            self._received += transfer.received
            self._left -= media.size
        if problem:
            self.failed += 1
            ui.bad(f"{media.name}\n  {problem}")
        else:
            self._history.add_file(media.key, path)
            self.saved.append(path)
            ui.good(f"{path.name}  {ui.size(media.size)}")
