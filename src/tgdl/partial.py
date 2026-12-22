"""A half-finished download on disk that survives anything, even an empty battery."""

import contextlib
import fcntl
import json
import os
import threading
from collections.abc import Iterable
from pathlib import Path

from .errors import TgdlError

FOLDER = ".tgdl"  # inside the download folder; the leading dot hides it from galleries

_placing = threading.Lock()  # two files must not pick the same free name


class Partial:
    """The bytes so far, plus a map of which chunks they are.

    The map is only written after the chunks it lists are safely on disk, so it
    can be behind the truth but never ahead of it. Methods that touch the disk
    are slow and may be called from any thread.
    """

    def __init__(self, root: Path, key: str, size: int, chunk: int):
        folder = root / FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        self._data = folder / f"{key}.part"
        self._map = folder / f"{key}.json"
        self._size = size
        self._chunk = chunk
        self._count = -(-size // chunk)
        self._writing = threading.Lock()  # nobody may write through a closed file descriptor
        self._mapping = threading.Lock()

        self._file = os.open(self._data, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.close()
            raise TgdlError("Another tgdl is downloading this file right now.") from None
        except OSError:
            pass  # some SD cards do not know locks
        self._have = self._load()
        if not self._have:
            os.ftruncate(self._file, 0)

    def _load(self) -> set[int]:
        try:
            saved = json.loads(self._map.read_text())
            if (saved["size"], saved["chunk"]) != (self._size, self._chunk):
                return set()
            bits = int(saved["have"], 16)
        except (OSError, ValueError, KeyError, TypeError):
            return set()
        on_disk = os.fstat(self._file).st_size
        return {
            index
            for index in range(self._count)
            if bits >> index & 1 and index * self._chunk + self.length(index) <= on_disk
        }

    def length(self, index: int) -> int:
        """How many bytes chunk `index` has. Only the last one is shorter."""
        return min(self._chunk, self._size - index * self._chunk)

    def missing(self) -> list[int]:
        return [index for index in range(self._count) if index not in self._have]

    @property
    def done_bytes(self) -> int:
        return sum(map(self.length, self._have))

    def write(self, index: int, data: bytes) -> None:
        offset, view = index * self._chunk, memoryview(data)
        with self._writing:
            if self._file < 0:
                return  # we were stopped; this chunk is simply not on the map
            while view:
                written = os.pwrite(self._file, view, offset)
                offset, view = offset + written, view[written:]
            self._have.add(index)

    def save_map(self) -> None:
        with self._mapping:
            with self._writing:
                if self._file < 0:
                    return
                bits = sum(1 << index for index in self._have)
                file = os.dup(self._file)
            try:
                os.fsync(file)  # takes a while, so writing goes on meanwhile
            finally:
                os.close(file)
            draft = self._map.with_suffix(".tmp")
            with open(draft, "w") as out:
                json.dump({"size": self._size, "chunk": self._chunk, "have": f"{bits:x}"}, out)
                out.flush()
                os.fsync(out.fileno())
            draft.replace(self._map)

    def finish(self, folder: Path, names: Iterable[str]) -> Path:
        """Move the complete file into `folder` under the first of `names` that is free."""
        with self._mapping:  # let a map that is being saved right now finish first
            os.fsync(self._file)
            self.close()
            folder.mkdir(parents=True, exist_ok=True)
            with _placing:
                target = next(folder / name for name in names if not (folder / name).exists())
                self._data.replace(target)
            self._map.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            self._data.parent.rmdir()  # works only when it is empty, which is what we want
        return target

    def close(self) -> None:
        with self._writing:
            if self._file >= 0:
                os.close(self._file)
                self._file = -1
