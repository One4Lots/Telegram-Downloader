"""Printing and asking."""

import contextlib
import getpass
import signal
import time
from collections.abc import Iterator

from rich.console import Console
from rich.text import Text

console = Console(highlight=False)


def say(text: str, style: str = "") -> None:
    console.print(Text(text, style=style, overflow="fold"))


def good(text: str) -> None:
    console.print(Text.assemble(("✓ ", "green"), text, overflow="fold"))


def bad(text: str, hint: str = "") -> None:
    console.print(Text.assemble(("✗ ", "red"), text, overflow="fold"))
    if hint:
        say(hint, "dim")


def size(count: float) -> str:
    """1536 -> 1.5 KB, counted the way the Telegram app does it."""
    if count < 1024:
        return f"{count:.0f} B"
    for unit in ("KB", "MB", "GB"):
        count /= 1024
        if count < 1000 or unit == "GB":
            break
    return f"{count:.1f} {unit}" if count < 100 else f"{count:.0f} {unit}"


def duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{round(seconds / 60)} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def ask(question: str, secret: bool = False) -> str:
    """Ask for a line of text. Works inside asyncio too, which otherwise swallows Ctrl+C."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return (getpass.getpass if secret else input)(f"{question} ").strip()
    except EOFError:
        raise KeyboardInterrupt from None
    finally:
        signal.signal(signal.SIGINT, before)


def confirm(question: str) -> bool:
    return ask(f"{question} [Y/n]").lower() in ("", "y", "yes")


class Progress:
    """A single line for work whose length is not known, such as reading a chat."""

    def __init__(self) -> None:
        self._shown_at = 0.0
        self._status = console.status("Connecting…")

    def __enter__(self) -> "Progress":
        self._status.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._status.stop()

    @contextlib.contextmanager
    def hidden(self) -> Iterator[None]:
        """While asking the user something."""
        self._status.stop()
        try:
            yield
        finally:
            self._status.start()

    def __call__(self, text: str) -> None:
        if time.monotonic() - self._shown_at > 0.2:
            self._shown_at = time.monotonic()
            self._status.update(Text(text))
