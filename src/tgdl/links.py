"""Turn whatever the user pastes into something that can be looked up."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from .errors import TgdlError

# name.t.me/123 is the same as t.me/name/123
_WEB_LINK = re.compile(
    r"(?:https?://)?(?:www\.)?(?:(?P<name>\w+)\.)?(?:t\.me|telegram\.(?:me|dog))(?P<rest>/.*)?",
    re.IGNORECASE,
)
_USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
_POSTS = re.compile(r"(\d+)(?:-(\d+))?")
_NOT_CHATS = {
    "addemoji", "addlist", "addstickers", "addtheme", "bg", "boost", "confirmphone", "contact",
    "giftcode", "invoice", "iv", "login", "nft", "proxy", "setlanguage", "share", "socks",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Chat:
    """A whole chat."""

    name: str | int  # username, or the numeric id that `tgdl chats` prints


@dataclass(frozen=True, slots=True)
class Invite:
    """A private chat known only by its invite link."""

    code: str


@dataclass(frozen=True, slots=True)
class Post:
    """One post, or every post from `first` to `last`."""

    chat: str | int
    first: int
    last: int
    single: bool = False  # just this file, even if it is part of an album
    comment: int | None = None
    # Three-part links (t.me/x/<middle>/<first>): the middle is a topic in a forum
    # group, but a comment id under <middle> in a broadcast channel. Only the
    # finder, which knows the chat, can tell which.
    middle: int | None = None


@dataclass(frozen=True, slots=True)
class Title:
    """Words from the name of a chat the user is in."""

    words: str


Target = Post | Chat | Invite | Title


def parse(text: str) -> Target:
    text = text.strip()
    link = text.strip("<>()[],;")
    if link.startswith("tg:"):
        return _parse_tg(link)
    if web := _WEB_LINK.fullmatch(link):
        parts = urlsplit(web["rest"] or "")
        path = [piece for piece in (web["name"] or "", *parts.path.split("/")) if piece]
        return _parse_path(path, parts.query, link)
    if "://" in link:
        raise TgdlError(
            f"This is not a Telegram link: {link}",
            "In Telegram, open the menu of a post and choose Copy Link.",
        )
    if re.fullmatch(r"-?\d{5,}", link):
        return Chat(int(link))
    if link.startswith("@") and _USERNAME.fullmatch(link[1:]):
        return Chat(link[1:])
    if link.startswith("+") and len(link) > 10 and not link[1:].isdigit():
        return Invite(link[1:])
    if link.lower() in ("me", "saved messages"):
        return Chat("me")
    return Title(text)


def parse_all(words: list[str]) -> list[Target]:
    """Links and @names each stand for themselves. Other words are the name of one chat."""
    if len(words) == 1:
        return [parse(words[0])]
    targets = [(word, parse(word)) for word in words]
    plain = [word for word, target in targets if target in (Title(word), Chat("me"))]
    title = [parse(" ".join(plain))] if plain else []
    return [target for word, target in targets if word not in plain] + title


def _parse_path(path: list[str], query: str, original: str) -> Target:
    if path and path[0] == "s":  # t.me/s/name is the web preview of t.me/name
        path = path[1:]
    if path and path[0].startswith("+"):
        return Invite(path[0][1:])
    if len(path) == 2 and path[0] == "joinchat":
        return Invite(path[1])

    chat: str | int
    if len(path) >= 2 and path[0] == "c" and path[1].isdigit():
        chat, rest = _channel_id(path[1]), path[2:]
    elif path and _USERNAME.fullmatch(path[0]) and path[0].lower() not in _NOT_CHATS:
        chat, rest = path[0], path[1:]
    else:
        raise TgdlError(f"This link does not lead to a post or a chat: {original}")

    if not rest:
        return Chat(chat)
    posts = _POSTS.fullmatch(rest[-1])
    if len(rest) > 2 or not posts or (len(rest) == 2 and not rest[0].isdigit()):
        raise TgdlError(f"This link does not lead to a post: {original}")
    options = parse_qs(query, keep_blank_values=True)
    middle = int(rest[0]) if len(rest) == 2 else None
    return _post(chat, posts[1], posts[2], options, original, middle)


def _parse_tg(text: str) -> Target:
    parts = urlsplit(text)
    action = parts.netloc or parts.path.strip("/")
    options = parse_qs(parts.query, keep_blank_values=True)
    value = {name: values[0] for name, values in options.items()}
    if action == "join" and value.get("invite"):
        return Invite(value["invite"])
    if action == "resolve" and _USERNAME.fullmatch(value.get("domain", "")):
        chat: str | int = value["domain"]
    elif action == "privatepost" and value.get("channel", "").isdigit():
        chat = _channel_id(value["channel"])
    else:
        raise TgdlError(f"This link does not lead to a post or a chat: {text}")
    if value.get("post", "").isdigit():
        return _post(chat, value["post"], None, options, text)
    return Chat(chat)


def _post(
    chat: str | int, first: str, last: str | None,
    options: dict[str, list[str]], original: str, middle: int | None = None,
) -> Post:
    low, high = sorted((int(first), int(last or first)))
    comment = options.get("comment", [""])[0]
    comment_id = int(comment) if comment.isdigit() and int(comment) > 0 else None
    if low < 1 or (middle is not None and middle < 1):
        raise TgdlError(f"This link does not lead to a post: {original}")
    return Post(chat, low, high, "single" in options, comment_id, middle)


def _channel_id(digits: str) -> int:
    """The id used in t.me/c/ links, in the form Telegram libraries expect."""
    return -(10**12 + int(digits))
