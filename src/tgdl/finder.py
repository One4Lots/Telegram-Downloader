"""Find chats and the files in them."""

from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from telethon import errors, utils
from telethon.tl import functions, types

from .account import Account
from .errors import TgdlError
from .history import History
from .links import Chat, Invite, Post, Target, Title
from .media import Media, OffLimits, chat_title, from_message

PAGE = 100  # the most posts Telegram returns at once
ALBUM = 10  # the most files in one

# Lets Telegram leave out ordinary messages, which matters in a busy group. A video
# or song that was sent "as a file" only turns up among the documents.
_FILTERS = {
    "video": (types.InputMessagesFilterVideo, types.InputMessagesFilterDocument),
    "file": (types.InputMessagesFilterDocument,),
    "audio": (types.InputMessagesFilterMusic, types.InputMessagesFilterDocument),
    "photo": (types.InputMessagesFilterPhotos, types.InputMessagesFilterDocument),
    "voice": (types.InputMessagesFilterRoundVoice,),
    "gif": (types.InputMessagesFilterGif,),
}
_USUAL = frozenset({"video", "file"})

_NO_SUCH_CHAT = (
    ValueError,  # what Telethon makes of most of these
    errors.UsernameInvalidError,
    errors.UsernameNotOccupiedError,
    errors.ChannelInvalidError,
    errors.ChannelPrivateError,
    errors.ChatIdInvalidError,
    errors.PeerIdInvalidError,
)


@dataclass(frozen=True)
class Wish:
    """Which files the user wants."""

    kinds: frozenset[str] | None = None  # None: everything in a post, but _USUAL in a chat
    newest: int | None = None
    search: str = ""
    since: datetime | None = None
    until: datetime | None = None
    min_size: int = 0
    max_size: int | None = None

    def fits(self, media: Media) -> bool:
        return (
            (not self.kinds or bool(self.kinds & media.kinds))
            and media.size >= self.min_size
            and (self.max_size is None or media.size <= self.max_size)
        )


class Finder:
    def __init__(
        self,
        account: Account,
        history: History,
        choose: Callable[[list[Any]], Any],
        progress: Callable[[str], None] = lambda text: None,
    ):
        self._account = account
        self._client = account.client
        self._history = history
        self._choose = choose  # asks the user which of several chats was meant
        self._progress = progress
        self.left_out: Counter[str] = Counter()  # files we must not save, by reason

    async def find(self, target: Target, wish: Wish) -> list[Media]:
        """The files the user asked for, oldest first."""
        if isinstance(target, Post):
            return await self._in_post(target, wish)
        return await self._in_chat(await self.chat(target), wish)

    async def look_again(self, media: Media) -> Media:
        [message] = await self._posts(media.chat, [media.post_id])
        try:
            fresh = message and from_message(message, media.chat)
        except OffLimits as reason:
            raise TgdlError(f"This file can no longer be saved: {reason}.") from None
        if not fresh:
            raise TgdlError("The post was deleted in the meantime.")
        return fresh

    async def chats(self) -> list[Any]:
        """All chats of the user, the most recently active first."""
        dialogs = await self._account.ask(lambda: self._client.get_dialogs(limit=None))
        chats = [dialog.entity for dialog in dialogs]
        self._history.add_chats(chats)
        return chats

    # Chats

    async def chat(self, target: Chat | Invite | Title) -> Any:
        match target:
            case Title(words):
                return await self._chat_titled(words)
            case Invite(code):
                return await self._chat_invited(code)
            case Chat("me"):
                return await self._account.ask(self._client.get_me)
            case Chat(str(name)):
                return await self._open(name, f"There is no chat called @{name}.")
            case Chat(int(chat_id)):
                if self._history.access_hash(chat_id) is None:
                    await self.chats()  # to learn how to reach it
                return await self._open(
                    self._peer(chat_id), "You are not in this chat, or it does not exist."
                )

    async def _open(self, peer: Any, problem: str) -> Any:
        try:
            return await self._account.ask(lambda: self._client.get_entity(peer))
        except _NO_SUCH_CHAT:
            hint = "`tgdl chats` lists the chats you are in."
            raise TgdlError(problem, hint) from None

    def _peer(self, chat_id: int) -> Any:
        bare_id, kind = utils.resolve_id(chat_id)
        access_hash = self._history.access_hash(chat_id) or 0
        if kind is types.PeerChannel:
            return types.InputPeerChannel(bare_id, access_hash)
        if kind is types.PeerUser:
            return types.InputPeerUser(bare_id, access_hash)
        return types.InputPeerChat(bare_id)

    async def _chat_titled(self, words: str) -> Any:
        wanted = words.casefold()
        found = [chat for chat in await self.chats() if wanted in chat_title(chat).casefold()]
        exact = [chat for chat in found if chat_title(chat).casefold() == wanted]
        if len(exact) == 1:
            return exact[0]
        if not found:
            raise TgdlError(
                f"None of your chats is called “{words}”.",
                "`tgdl chats` lists them. For a public channel you are not in, use its @name.",
            )
        return found[0] if len(found) == 1 else self._choose(found)

    async def _chat_invited(self, code: str) -> Any:
        request = functions.messages.CheckChatInviteRequest(code)
        try:
            invite = await self._account.ask(lambda: self._client(request))
        except errors.BadRequestError:
            raise TgdlError("This invite link does not work any more.") from None
        if isinstance(invite, types.ChatInvite):
            raise TgdlError(
                f"You are not in “{invite.title}” yet.",
                "Open the link in Telegram and join, then try again.",
            )
        return invite.chat

    # Files

    async def _in_post(self, post: Post, wish: Wish) -> list[Media]:
        chat = await self.chat(Chat(post.chat))
        first, last, comment = post.first, post.last, post.comment
        if (
            post.middle and first == last and not comment
            and getattr(chat, "broadcast", False)
        ):
            # t.me/channel/<post>/<comment>: in a forum group the middle would
            # be a topic instead, and the post id stands as it is.
            comment, first = first, post.middle
            last = first
        if comment:
            chat, first = await self._comments(chat, first), comment
            last = first
        if first != last:
            messages = []
            for start in range(first, last + 1, PAGE):
                ids = range(start, min(start + PAGE, last + 1))
                messages += await self._posts(chat, list(ids))
                self._progress(f"Looking at posts {first}-{ids[-1]}")
        else:
            around = await self._posts(chat, list(range(max(1, first - ALBUM + 1), first + ALBUM)))
            message = next((message for message in around if message and message.id == first), None)
            if not message:
                raise TgdlError(f"There is no post {first} in “{chat_title(chat)}”.")
            if isinstance(message.action, types.MessageActionTopicCreate):
                return await self._in_chat(chat, wish, topic=first)
            album = message.grouped_id
            messages = [
                other
                for other in around
                if other is message or (other and album and other.grouped_id == album)
            ]
            if post.single:
                messages = [message]

        found = [media for message in messages if message and (media := self._take(message, chat))]
        if not found and not self.left_out:
            raise TgdlError("No file there." if first != last else "There is no file in this post.")
        return [media for media in found if wish.fits(media)]

    async def _comments(self, chat: Any, post_id: int) -> Any:
        """The group in which people comment on a channel's posts."""
        request = functions.messages.GetDiscussionMessageRequest(chat, post_id)
        try:
            thread = await self._account.ask(lambda: self._client(request))
        except errors.BadRequestError:
            raise TgdlError("The comments of this post cannot be opened.") from None
        group_id = utils.get_peer_id(thread.messages[0].peer_id)
        return next(group for group in thread.chats if utils.get_peer_id(group) == group_id)

    async def _in_chat(self, chat: Any, wish: Wish, topic: int | None = None) -> list[Media]:
        if getattr(chat, "noforwards", False):
            raise TgdlError(
                f"The owner of “{chat_title(chat)}” does not allow saving files from it.",
                "Official Telegram apps refuse this too.",
            )
        kinds = wish.kinds or _USUAL
        filters = dict.fromkeys(filter_ for kind in sorted(kinds) for filter_ in _FILTERS[kind])
        seen: set[int] = set()
        found: dict[int, Media] = {}
        for filter_ in [None] if topic else filters:
            fitting = 0
            async for message in self._walk(chat, filter_, wish, topic):
                if message.id in seen:
                    continue
                seen.add(message.id)
                media = self._take(message, chat)
                if media and kinds & media.kinds and wish.fits(media):
                    found[message.id] = media
                    fitting += 1
                    self._progress(f"{len(found)} files found in “{chat_title(chat)}”")
                    if fitting == wish.newest:
                        break
        newest_first = [found[post_id] for post_id in sorted(found, reverse=True)]
        return newest_first[: wish.newest][::-1]

    async def _walk(
        self, chat: Any, filter_: Any, wish: Wish, topic: int | None
    ) -> AsyncIterator[Any]:
        """Posts from new to old."""
        before = 0
        while True:
            page = await self._account.ask(
                lambda before=before, filter_=filter_: self._client.get_messages(
                    chat,
                    limit=PAGE,
                    offset_id=before,
                    offset_date=None if before else wish.until,
                    filter=filter_,
                    search=wish.search or None,
                    reply_to=topic,
                )
            )
            for message in page:
                if wish.since and message.date < wish.since:
                    return
                if not wish.until or message.date < wish.until:
                    yield message
            if not page or page[-1].id == before:
                return
            before = page[-1].id

    async def _posts(self, chat: Any, ids: list[int]) -> list[Any]:
        return await self._account.ask(lambda: self._client.get_messages(chat, ids=ids))

    def _take(self, message: Any, chat: Any) -> Media | None:
        try:
            return from_message(message, chat)
        except OffLimits as reason:
            self.left_out[str(reason)] += 1
            return None
