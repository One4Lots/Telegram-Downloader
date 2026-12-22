"""The main connection to the user's Telegram account."""

import asyncio
import os
import platform
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from telethon import TelegramClient, errors
from telethon.sessions import StringSession

from . import __version__, termux
from .config import Settings, home
from .errors import LoginEnded, NetworkDown, TgdlError, TooFast
from .proxy import parse_proxy

T = TypeVar("T")

CONNECT_TIMEOUT = 20
REPLY_TIMEOUT = 45
LONGEST_PAUSE = 3 * 60 * 60

# Telegram's ways of saying "this login is no longer valid" ...
# SessionPasswordNeededError is an UnauthorizedError too; that is harmless here
# because `ask` never signs in -- login.py does, and catches it itself first.
LOGIN_OVER = (errors.UnauthorizedError, errors.AuthKeyDuplicatedError, errors.AuthKeyNotFound)
# ... "something broke on our side, ask again" ...
SERVER_TROUBLE = (errors.ServerError, errors.TimedOutError)
# ... and "slow down".
SLOW_DOWN = (errors.FloodWaitError, errors.FloodPremiumWaitError)


def load_login() -> str:
    try:
        return (home() / "account").read_text().strip()
    except FileNotFoundError:
        return ""


def save_login(session: StringSession) -> None:
    """Whoever has this file has the account, so only its owner may read it."""
    path = home() / "account"
    draft = path.with_suffix(".tmp")
    with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(session.save())
    draft.replace(path)


def forget_login() -> None:
    (home() / "account").unlink(missing_ok=True)


class Account:
    """Use as `async with Account(...)`."""

    def __init__(self, settings: Settings, login: str, notice: Callable[[str], None] = print):
        connection, proxy = parse_proxy(settings.proxy)
        self.client = TelegramClient(
            StringSession(login),
            settings.api_id,
            settings.api_hash,
            connection=connection,
            proxy=proxy,
            timeout=CONNECT_TIMEOUT,
            receive_updates=False,  # news from hundreds of chats that we would never read
            flood_sleep_threshold=0,  # `ask` does the waiting, and says so
            # How this login appears in Telegram under Settings > Devices.
            device_model="Termux" if termux.PRESENT else platform.node() or "Computer",
            system_version="Android" if termux.PRESENT else platform.system(),
            app_version=f"tgdl {__version__}",
        )
        self.patience = 60.0  # how long to put up with a dead network, in seconds
        self._notice = notice
        self._turn = asyncio.Lock()

    async def __aenter__(self) -> "Account":
        try:
            await self._connect()
        except LOGIN_OVER:
            raise LoginEnded from None
        except OSError:
            raise NetworkDown(
                "Cannot reach Telegram.",
                "Check your internet. If Telegram is blocked on this network, set a proxy:\n"
                "tgdl config proxy socks5://host:port",
            ) from None
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.client.disconnect()

    async def ask(self, action: Callable[[], Awaitable[T]]) -> T:
        """Do something on the main connection, again if the network moved under it.

        `action` may run more than once, so it must only read. One at a time,
        because reconnecting for one caller would cut off the others.
        """
        async with self._turn:
            started = time.monotonic()
            delay = 1.0
            while time.monotonic() - started < self.patience:
                try:
                    if not self.client.is_connected():
                        await self._connect()
                    async with asyncio.timeout(REPLY_TIMEOUT):
                        return await action()
                except SLOW_DOWN as error:
                    if error.seconds > LONGEST_PAUSE:
                        raise TooFast(error.seconds) from None
                    if error.seconds > 5:
                        self._notice(f"Telegram asks for a pause of {error.seconds} seconds.")
                    await asyncio.sleep(error.seconds + 1)
                    started = time.monotonic()
                    continue
                except LOGIN_OVER:
                    raise LoginEnded from None
                except asyncio.CancelledError:
                    # Telethon also "cancels" requests that go down with a connection.
                    if asyncio.current_task().cancelling():
                        raise  # but this time it is really us being stopped
                except (OSError, *SERVER_TROUBLE):  # TimeoutError is an OSError
                    pass
                await self.client.disconnect()
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15)
        raise NetworkDown("Telegram does not answer.", "Check your internet, then try again.")

    async def _connect(self) -> None:
        async with asyncio.timeout(CONNECT_TIMEOUT * 2):
            await self.client.connect()


def open_account(settings: Settings, notice: Callable[[str], None] = print) -> Account:
    """The account the user logged in to earlier."""
    login = load_login()
    if not login:
        raise TgdlError("tgdl is not connected to your account yet.", "Run `tgdl login` first.")
    return Account(settings, login, notice)
