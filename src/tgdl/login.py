"""Connect tgdl to the user's Telegram account."""

import re

from telethon import errors
from telethon.tl import types
from telethon.utils import get_display_name

from . import ui
from .account import Account, forget_login, load_login, open_account, save_login
from .config import Settings
from .errors import LoginEnded, TgdlError, TooFast

TRIES = 3

_WRONG_NUMBER = (errors.PhoneNumberInvalidError, errors.PhoneNumberUnoccupiedError)


async def log_in(settings: Settings) -> None:
    if load_login():
        try:
            async with open_account(settings) as account:
                me = await account.ask(account.client.get_me)
        except LoginEnded:
            forget_login()
        else:
            ui.good(f"You are already logged in as {get_display_name(me)}.")
            ui.say("To use another account, run `tgdl logout` first.", "dim")
            return

    ui.say("tgdl works through your own Telegram account, like one more device.")
    if not settings.api_id or not settings.api_hash:
        _ask_api(settings)

    async with Account(settings, "") as account:
        try:
            await _sign_in(account, settings)
        except errors.ApiIdInvalidError:
            settings.api_id, settings.api_hash = 0, ""
            settings.save()
            raise TgdlError(
                "Telegram does not know this API ID and API hash.",
                "Copy both from https://my.telegram.org and run `tgdl login` again.",
            ) from None
        except errors.PhoneNumberBannedError:
            raise TgdlError("Telegram has banned this phone number.") from None
        except errors.PhoneCodeExpiredError:
            raise TgdlError("That code has expired.", "Run `tgdl login` for a new one.") from None
        except (errors.PhoneNumberFloodError, errors.PhonePasswordFloodError):
            raise TgdlError("Too many attempts.", "Try again tomorrow.") from None
        except errors.FloodWaitError as error:
            raise TooFast(error.seconds) from None
        me = await account.client.get_me()
        settings.save()
        save_login(account.client.session)
    ui.good(f"Logged in as {get_display_name(me)}.")


async def log_out(settings: Settings) -> None:
    async with open_account(settings) as account:
        await account.client.log_out()
    forget_login()
    ui.good("Logged out. Telegram has removed tgdl from your devices.")


def _ask_api(settings: Settings) -> None:
    ui.say("Your API ID and API hash are at https://my.telegram.org › API development tools.")
    while not (api_id := ui.ask("API ID:")).isdigit():
        ui.bad("The API ID is a number, for example 1234567.")
    while not re.fullmatch(r"[0-9a-f]{32}", api_hash := ui.ask("API hash:").lower()):
        ui.bad("The API hash has 32 characters: digits, and letters from a to f.")
    settings.api_id, settings.api_hash = int(api_id), api_hash


async def _sign_in(account: Account, settings: Settings) -> None:
    client = account.client
    for _ in range(TRIES):
        phone = ui.ask("Phone number with country code, like +8801712345678:")
        try:
            sent = await client.send_code_request(phone)
            break
        except (*_WRONG_NUMBER, TypeError):  # TypeError: nothing that looks like a number
            ui.bad("Telegram does not know this number.", "Start with + and your country code.")
    else:
        raise TgdlError("That did not work.", "Run `tgdl login` to start again.")

    match sent.type:
        case types.auth.SentCodeTypeApp():
            ui.say("Telegram sent you a code. It is in the app, in the chat called “Telegram”.")
        case types.auth.SentCodeTypeEmailCode():
            ui.say("Telegram sent a code to your email.")
        case types.auth.SentCodeTypeSms():
            ui.say("Telegram sent you a code by SMS.")
        case _:
            ui.say("Telegram sent you a code.")

    for _ in range(TRIES):
        try:
            await client.sign_in(phone, ui.ask("Code:").replace(" ", "").replace("-", ""))
            return
        except (errors.PhoneCodeInvalidError, errors.PhoneCodeEmptyError):
            ui.bad("That code is not right.")
        except errors.PhoneNumberUnoccupiedError:
            raise TgdlError("There is no Telegram account with this number.") from None
        except errors.SessionPasswordNeededError:
            await _enter_password(account)
            return
    raise TgdlError("Three wrong codes.", "Run `tgdl login` for a new one.")


async def _enter_password(account: Account) -> None:
    ui.say("Your account has two-step verification.")
    for _ in range(TRIES):
        try:
            await account.client.sign_in(password=ui.ask("Password (not shown):", secret=True))
            return
        except (errors.PasswordHashInvalidError, ValueError):  # ValueError: nothing was typed
            ui.bad("That password is not right.")
    raise TgdlError("Three wrong passwords.", "Run `tgdl login` to start again.")
