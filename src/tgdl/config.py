"""Settings, and where tgdl keeps its own files."""

import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .errors import TgdlError

MAX_CONNECTIONS = 16


def home() -> Path:
    """tgdl's private folder: settings, login, history. Readable by the owner only."""
    if custom := os.environ.get("TGDL_HOME"):
        folder = Path(custom)
    else:
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "tgdl"
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


@dataclass
class Settings:
    api_id: int = 0
    api_hash: str = ""
    download_dir: str = ""
    connections: int = 8
    proxy: str = ""

    @classmethod
    def load(cls) -> "Settings":
        path = home() / "config.json"
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except ValueError as error:
            raise TgdlError(
                f"The settings file is damaged: {error}", f"Fix it or delete it: {path}"
            ) from None
        if not isinstance(saved, dict):
            raise TgdlError(
                "The settings file is damaged: it is not a list of settings.",
                f"Fix it or delete it: {path}",
            )
        known = {field.name for field in fields(cls)}
        return cls(**{name: value for name, value in saved.items() if name in known})

    def save(self) -> None:
        path = home() / "config.json"
        draft = path.with_suffix(".tmp")
        with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump(asdict(self), file, indent=2)
        draft.replace(path)

    def set(self, name: str, text: str) -> None:
        """Change one setting from what the user typed."""
        if name not in EDITABLE:
            known = ", ".join(EDITABLE)
            raise TgdlError(f"There is no setting called {name!r}.", f"Known: {known}")
        _, parse = EDITABLE[name]
        setattr(self, name, parse(text))


def _folder(text: str) -> str:
    return str(Path(text).expanduser().absolute()) if text else ""


def _connections(text: str) -> int:
    if not text.isdigit() or not 1 <= int(text) <= MAX_CONNECTIONS:
        raise TgdlError(f"connections must be a number from 1 to {MAX_CONNECTIONS}.")
    return int(text)


def _proxy(text: str) -> str:
    from .proxy import parse_proxy

    parse_proxy(text)  # complain now rather than at the next download
    return text


EDITABLE: dict[str, tuple[str, Callable[[str], object]]] = {
    "download_dir": ("folder for downloads (empty: the phone's Download folder)", _folder),
    "connections": (f"parallel connections, 1-{MAX_CONNECTIONS}", _connections),
    "proxy": ("socks5://, http:// or tg://proxy link (empty: none)", _proxy),
}
