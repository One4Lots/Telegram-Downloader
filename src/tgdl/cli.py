"""The command line."""

import argparse
import asyncio
import logging
import re
import shutil
import signal
import sys
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from typing import Any

from rich.table import Table
from rich.text import Text

from . import __version__, crypto, doctor, login, termux, ui
from .account import open_account
from .batch import Batch, make_plan
from .config import EDITABLE, Settings, home
from .display import Display
from .engine import Engine
from .errors import Halt, TgdlError
from .finder import Finder, Wish
from .history import History
from .links import Post, parse_all
from .media import KINDS, Media, chat_title
from .pool import OFFLINE_LIMIT

log = logging.getLogger(__name__)

COMMANDS = ("get", "chats", "login", "logout", "config", "doctor")
PICK_FROM = 40

EXAMPLES = """\
examples:
  tgdl https://t.me/channel/123     one post (or a whole album)
  tgdl https://t.me/channel/10-50   posts 10 to 50
  tgdl @channel                     all videos and files of a channel
  tgdl @channel --pick              choose from a list
  tgdl Family Group -t photo -n 20  the 20 newest photos of one of your chats
  tgdl                              asks what you want

commands (see `tgdl COMMAND --help`):
  login, logout    connect tgdl to your account, or remove it
  chats [WORDS]    list your chats
  config           show or change settings
  doctor           find out why something does not work, or is slow
"""


def main(arguments: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if arguments is None else arguments
    if not arguments or arguments[0] not in COMMANDS:
        arguments = ["get", *arguments]
    try:
        options = _parser().parse_args(arguments)
        _log_to_file()
        for name in (signal.SIGTERM, signal.SIGHUP):  # stop as cleanly as with Ctrl+C
            signal.signal(name, lambda *_: signal.raise_signal(signal.SIGINT))
        return options.run(options)
    except KeyboardInterrupt:
        ui.say("\nStopped. Run the same command again to continue.", "yellow")
        return 130
    except TgdlError as error:
        ui.bad(str(error), error.hint)
        return 1
    except Exception as error:
        log.exception("Unexpected")
        ui.bad(f"Unexpected problem: {error!r}", f"Details are in {home() / 'tgdl.log'}")
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tgdl")
    commands = parser.add_subparsers(required=True)

    get = commands.add_parser(
        "get",
        prog="tgdl",
        usage="tgdl [LINK or CHAT ...] [options]",
        description="Download videos and files from Telegram (unofficial).",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    get.set_defaults(run=lambda options: asyncio.run(_get(options)))
    get.add_argument("what", nargs="*", help="link, @name, number, or part of a chat's name")
    get.add_argument("--version", action="version", version=f"tgdl {__version__}")
    which = get.add_argument_group("which files")
    which.add_argument(
        "-t", "--type", type=_kinds, metavar="TYPES", help=f"{', '.join(KINDS)} or all"
    )
    which.add_argument("-n", "--newest", type=_count, metavar="N", help="only the N newest")
    which.add_argument("-s", "--search", default="", metavar="TEXT", help="only posts about TEXT")
    which.add_argument("--since", type=_date, metavar="DATE", help="2026-12-31, or 7d for a week")
    which.add_argument("--until", type=_date, metavar="DATE", help="up to and including that day")
    which.add_argument("--min-size", type=_size, default=0, metavar="SIZE", help="such as 10M")
    which.add_argument("--max-size", type=_size, metavar="SIZE", help="such as 1.5G")
    which.add_argument("-a", "--again", action="store_true", help="also what you deleted since")
    how = get.add_argument_group("how")
    how.add_argument("-p", "--pick", action="store_true", help="choose from a list")
    how.add_argument("-l", "--list", action="store_true", help="show the files, download nothing")
    how.add_argument("-o", "--out", default="", metavar="FOLDER", help="save there")
    how.add_argument("-y", "--yes", action="store_true", help="do not ask before a big download")

    chats = commands.add_parser("chats", help="list your chats")
    chats.set_defaults(run=lambda options: asyncio.run(_chats(options)))
    chats.add_argument("words", nargs="*", help="only chats with this in their name")

    commands.add_parser("login").set_defaults(
        run=lambda _: asyncio.run(_with_crypto(login.log_in(Settings.load())))
    )
    commands.add_parser("logout").set_defaults(
        run=lambda _: asyncio.run(_with_crypto(login.log_out(Settings.load())))
    )
    commands.add_parser("doctor").set_defaults(run=_doctor)

    config = commands.add_parser(
        "config",
        description="Without a value: show the settings.",
        epilog="\n".join(f"  {name:14}{text}" for name, (text, _) in EDITABLE.items()),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    config.set_defaults(run=_config)
    config.add_argument("name", nargs="?", choices=EDITABLE)
    config.add_argument("value", nargs="?")
    return parser


# Commands


async def _get(options: argparse.Namespace) -> int:
    settings = Settings.load()
    asked = not options.what
    words = options.what or ui.ask("Paste a link, or type part of a chat's name:").split()
    if not words:
        return 0
    targets = parse_all(words)
    only_posts = all(isinstance(target, Post) for target in targets)
    pick = options.pick or (asked and not only_posts)
    wish = Wish(
        kinds=options.type,
        newest=options.newest or (PICK_FROM if pick and not only_posts else None),
        search=options.search,
        since=options.since,
        until=options.until and options.until + timedelta(days=1),
        min_size=options.min_size,
        max_size=options.max_size,
    )
    root = termux.folder_for(options.out or settings.download_dir)
    history = History(home() / "history.db")
    crypto.install()

    async with open_account(settings, ui.say) as account:
        files: list[Media] = []
        problems = 0
        with ui.Progress() as progress:

            def choose_chat(chats: list[Any]) -> Any:
                with progress.hidden():
                    return _choose_chat(chats)

            finder = Finder(account, history, choose_chat, progress)
            for target in targets:
                try:
                    files += await finder.find(target, wish)
                except Halt:
                    raise
                except TgdlError as error:
                    problems += 1
                    ui.bad(str(error), error.hint)
        for reason, count in finder.left_out.items():
            ui.say(f"Left out {_files(count)}: {reason}.", "yellow")

        plan = make_plan(files, history, root)
        wanted = plan.new + (plan.gone if options.again or only_posts else [])
        if options.list:
            _print_files(files)
            return int(problems > 0)
        if len(plan.here) == 1:
            ui.good(f"Already here: {termux.shown(plan.here[0])}")
        elif plan.here:
            ui.good(f"{_files(len(plan.here))} already here.")
        if plan.gone and plan.gone[0] not in wanted:
            ui.say(f"{_files(len(plan.gone))} downloaded before. To get them again: --again", "dim")
        if not wanted:
            if not files and not problems and not finder.left_out:
                ui.say("Nothing found.")
                if not options.type:
                    ui.say("Only videos and files are included. For the rest, add: -t all", "dim")
            return int(problems > 0)

        if pick:
            _print_files(wanted)
            if len(files) == wish.newest:
                ui.say(f"These are the newest {len(files)}. To see more, add: -n 200", "dim")
            wanted = _pick(wanted, ui.ask("Which ones? For example 1 or 2,5-9 or all:"))
        elif not only_posts and not options.yes:
            total = sum(media.size for media in wanted)
            free = shutil.disk_usage(home()).free
            if total > free:
                ui.say(f"Only {ui.size(free)} is free on this phone.", "yellow")
            if not ui.confirm(f"Download {_files(len(wanted))}, {ui.size(total)}?"):
                return 0

        account.patience = OFFLINE_LIMIT
        with termux.stay_awake():
            async with Engine(account, settings.connections, finder.look_again) as engine:
                batch = Batch(engine, history, root, wanted)
                try:
                    with Display(engine, batch):
                        await batch.run()
                finally:
                    _report(batch)
        return int(problems + batch.failed > 0)


def _report(batch: Batch) -> None:
    if batch.saved:
        folders = {path.parent for path in batch.saved}
        where = folders.pop() if len(folders) == 1 else batch.saved[0].parents[1]
        speed = ui.size(batch.received / max(batch.seconds, 0.001))
        ui.say(
            f"{_files(len(batch.saved))} saved in {termux.shown(where)}\n"
            f"{ui.size(batch.received)} in {ui.duration(batch.seconds)}, {speed}/s",
            "bold",
        )
        termux.show_in_gallery(batch.saved)
        termux.notify("Download finished", f"{_files(len(batch.saved))} saved")
    if batch.failed:
        ui.say(f"{_files(batch.failed)} failed. Run the same command to try again.", "yellow")


async def _chats(options: argparse.Namespace) -> int:
    crypto.install()
    wanted = " ".join(options.words).casefold()
    async with open_account(Settings.load(), ui.say) as account:
        with ui.Progress():
            finder = Finder(account, History(home() / "history.db"), _choose_chat)
            chats = [chat for chat in await finder.chats() if wanted in chat_title(chat).casefold()]
    _print_chats(chats)
    return 0


def _doctor(_: argparse.Namespace) -> int:
    return 0 if asyncio.run(doctor.examine(Settings.load(), crypto.install())) else 1


def _config(options: argparse.Namespace) -> int:
    settings = Settings.load()
    if options.value is not None:
        settings.set(options.name, options.value)
        settings.save()
    for name in [options.name] if options.name else EDITABLE:
        ui.say(f"{name} = {getattr(settings, name) or '(not set)'}")
    return 0


async def _with_crypto(work: Any) -> int:
    crypto.install()
    await work
    return 0


# Lists on the screen. The newest is at the bottom, where the eye is, and has number 1.


def _print_files(files: list[Media]) -> None:
    table = Table.grid(padding=(0, 1), expand=True)
    table.add_column(justify="right", style="cyan")
    table.add_column(justify="right", no_wrap=True)
    table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    for number, media in zip(range(len(files), 0, -1), files, strict=True):
        table.add_row(str(number), ui.size(media.size), Text(media.name))
    ui.console.print(table)


def _print_chats(chats: list[Any]) -> None:
    table = Table.grid(padding=(0, 1), expand=True)
    table.add_column(justify="right", style="cyan")
    table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    table.add_column(justify="right", no_wrap=True, style="dim")
    for number, chat in zip(range(len(chats), 0, -1), reversed(chats), strict=True):
        name = getattr(chat, "username", None)
        table.add_row(str(number), Text(chat_title(chat)), f"@{name}" if name else _chat_id(chat))
    ui.console.print(table)


def _chat_id(chat: Any) -> str:
    from telethon.utils import get_peer_id

    return str(get_peer_id(chat))


def _choose_chat(chats: list[Any]) -> Any:
    _print_chats(chats)
    while not (chosen := _numbers(ui.ask("Which chat? Type its number:"), len(chats))):
        ui.bad(f"Type a number from 1 to {len(chats)}.")
    return chats[min(chosen) - 1]


def _pick(files: list[Media], answer: str) -> list[Media]:
    newest_first = files[::-1]
    chosen = _numbers(answer, len(files))
    if not chosen:
        raise TgdlError("Nothing chosen.")
    return [newest_first[number - 1] for number in sorted(chosen, reverse=True)]


def _numbers(text: str, most: int) -> set[int]:
    """The numbers in "1,4-6", as far as they exist."""
    if text.lower() == "all":
        return set(range(1, most + 1))
    chosen: set[int] = set()
    for first, last in re.findall(r"(\d+)(?:\s*-\s*(\d+))?", text):
        low, high = sorted((int(first), int(last or first)))
        chosen.update(range(max(low, 1), min(high, most) + 1))
    return chosen


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


# What people type after an option


def _kinds(text: str) -> frozenset[str]:
    if text == "all":
        return frozenset(KINDS)
    kinds = {kind.strip().removesuffix("s") for kind in text.lower().split(",")}
    if unknown := kinds - set(KINDS):
        raise argparse.ArgumentTypeError(f"unknown type {', '.join(unknown)}")
    return frozenset(kinds)


def _count(text: str) -> int:
    if not text.isdigit() or int(text) == 0:
        raise argparse.ArgumentTypeError("must be a number, 1 or more")
    return int(text)


def _size(text: str) -> int:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?", text.lower())
    if not match:
        raise argparse.ArgumentTypeError("write it like 500K, 20M or 1.5G")
    return int(float(match[1]) * 1024 ** " kmgt".index(match[2] or " "))


def _date(text: str) -> datetime:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        if days := re.fullmatch(r"(\d+)d", text.lower()):
            day = today - timedelta(days=int(days[1]))
        else:
            day = datetime.strptime(text, "%Y-%m-%d")
        return day.astimezone(UTC)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError("write it like 2026-12-31, or 7d for a week") from None


def _log_to_file() -> None:
    """Telethon likes to print warnings, which would garble the progress display."""
    handler = RotatingFileHandler(home() / "tgdl.log", maxBytes=500_000, backupCount=1, delay=True)
    logging.basicConfig(
        level=logging.WARNING,
        handlers=[handler],
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
