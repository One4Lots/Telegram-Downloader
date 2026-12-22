"""`tgdl doctor`: find out why something does not work, or is slow."""

import platform
import shutil
import time

import telethon
from telethon.utils import get_display_name

from . import __version__, crypto, termux, ui
from .account import load_login, open_account
from .config import Settings
from .errors import TgdlError

GOOD_CRYPTO = 15 * 1024 * 1024  # bytes per second; most home connections are slower


async def examine(settings: Settings, aes: str) -> bool:
    """Print a check-up. Returns whether everything is fine."""
    ui.say(
        f"tgdl {__version__}, Python {platform.python_version()}, "
        f"Telethon {telethon.__version__}"
    )
    fine = True

    speed = crypto.measure()
    text = f"This phone can decrypt {ui.size(speed)}/s ({aes})."
    if speed > GOOD_CRYPTO:
        ui.good(text)
    else:
        fine = False
        ui.bad(text, "That is slower than most internet. Please report this as a bug.")

    try:
        folder = termux.folder_for(settings.download_dir)
        existing = next(path for path in (folder, *folder.parents) if path.exists())
        free = ui.size(shutil.disk_usage(existing).free)
        ui.good(f"Files go to {termux.shown(folder)}, {free} free.")
    except TgdlError as error:
        fine = False
        ui.bad(str(error), error.hint)

    if not load_login():
        ui.bad("Not logged in.", "Run `tgdl login`.")
        return False
    try:
        async with open_account(settings) as account:
            me = await account.ask(account.client.get_me)
            started = time.monotonic()
            await account.ask(account.client.get_me)
            delay = time.monotonic() - started
            centre = account.client.session.dc_id
    except TgdlError as error:
        ui.bad(str(error), error.hint)
        return False
    ui.good(f"Logged in as {get_display_name(me)}.")
    ui.good(f"Telegram answers in {delay * 1000:.0f} ms (data centre {centre}).")
    if not me.premium:
        ui.say(
            "Free account: after a lot of downloading Telegram slows it down for a while. "
            "tgdl then waits and goes on by itself.",
            "dim",
        )
    return fine
