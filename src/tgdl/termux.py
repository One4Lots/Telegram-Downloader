"""What makes tgdl feel at home on a phone. Does nothing anywhere else."""

import contextlib
import fcntl
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

from .config import home
from .errors import TgdlError

PRESENT = "com.termux" in os.environ.get("PREFIX", "")

_SHARED = Path("/storage/emulated/0")  # what file manager apps show as "Internal storage"


def folder_for(chosen: str) -> Path:
    """Where downloads go: where the user wants them, else the usual Download folder."""
    if chosen:
        return Path(chosen).expanduser().absolute()
    if not PRESENT:
        return Path.home() / "Downloads" / "Telegram"
    if not os.access(_SHARED / "Download", os.W_OK):
        raise TgdlError(
            "tgdl may not save files to this phone yet.",
            "Run `termux-setup-storage`, tap Allow, then try again.",
        )
    return _SHARED / "Download" / "Telegram"


def shown(path: Path) -> str:
    """The path the way the phone's file manager shows it."""
    return str(path.relative_to(_SHARED)) if path.is_relative_to(_SHARED) else str(path)


@contextlib.contextmanager
def stay_awake() -> Iterator[None]:
    """Keep Android from putting the processor and Wi-Fi to sleep with the screen off."""
    with open(home() / "awake", "w") as marker:
        fcntl.flock(marker, fcntl.LOCK_SH)
        locking = _run("termux-wake-lock")
        try:
            yield
        finally:
            with contextlib.suppress(BlockingIOError):
                # Fails while another tgdl is still busy, and then that one will do it.
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if locking:
                    locking.wait()  # the other way round, the phone would stay awake for good
                _run("termux-wake-unlock")


def notify(title: str, text: str) -> None:
    _run("termux-notification", "--id", "tgdl", "--title", title, "--content", text)


def show_in_gallery(files: list[Path]) -> None:
    if files:
        _run("termux-media-scan", *map(str, files))


def _run(command: str, *arguments: str) -> subprocess.Popen[bytes] | None:
    """Start a Termux helper without waiting for it.

    The time limit is there because some of them hang without the Termux:API app.
    """
    if not PRESENT or not shutil.which(command):
        return None
    return subprocess.Popen(
        ["timeout", "20", command, *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # Ctrl+C is meant for us, not for them
    )
