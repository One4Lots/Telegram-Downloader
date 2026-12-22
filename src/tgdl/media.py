"""What can be downloaded from a post."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath
from typing import Any

from telethon import utils
from telethon.tl import types

from . import naming

KINDS = ("video", "file", "audio", "photo", "voice", "gif")

# Many channels post films "as a file", so Telegram itself does not call them videos.
_VIDEO_FILES = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".ts", ".flv", ".wmv", ".3gp"}


class OffLimits(Exception):
    """The post has a file, but one we must leave alone. The text says why."""


@dataclass(slots=True)
class Media:
    key: str  # same for every copy of the file, wherever it is posted
    kinds: frozenset[str]
    name: str
    size: int
    date: datetime
    chat: Any
    post_id: int
    dc_id: int  # the data centre that has the file
    location: Any  # how to ask that data centre for it


def chat_title(chat: Any) -> str:
    if isinstance(chat, types.User) and chat.is_self:
        return "Saved Messages"
    return utils.get_display_name(chat) or str(utils.get_peer_id(chat))


def from_message(message: Any, chat: Any) -> Media | None:
    """The file in a post, if there is one."""
    media = message.media
    if isinstance(media, types.MessageMediaPaidMedia):
        raise OffLimits("paid content")
    if isinstance(media, types.MessageMediaDocument) and isinstance(media.document, types.Document):
        found = _document(media.document)
    elif isinstance(media, types.MessageMediaPhoto) and isinstance(media.photo, types.Photo):
        found = _photo(media.photo)
    else:
        found = None
    if not found:
        return None
    # The first is forbidden by Telegram's API terms; official apps refuse the second as well.
    if media.ttl_seconds:
        raise OffLimits("set to self-destruct")
    if message.noforwards or getattr(chat, "noforwards", False):
        raise OffLimits("the owner does not allow saving")

    return Media(
        key=found["key"],
        kinds=found["kinds"],
        name=naming.file_name(
            found["name"],
            message.message or "",
            found["kind"],
            found["mime"],
            message.date,
            message.id,
        ),
        size=found["size"],
        date=message.date,
        chat=chat,
        post_id=message.id,
        dc_id=found["dc_id"],
        location=found["location"],
    )


def _document(document: Any) -> dict[str, Any]:
    has = {type(attribute): attribute for attribute in document.attributes}
    file_name = has.get(types.DocumentAttributeFilename)
    video = has.get(types.DocumentAttributeVideo)
    audio = has.get(types.DocumentAttributeAudio)
    if types.DocumentAttributeSticker in has or types.DocumentAttributeCustomEmoji in has:
        kind = "sticker"
    elif types.DocumentAttributeAnimated in has:
        kind = "gif"
    elif video:
        kind = "voice" if video.round_message else "video"
    elif audio:
        kind = "voice" if audio.voice else "audio"
    else:
        kind = "file"
    name = file_name.file_name if file_name else ""

    kinds = {kind}
    if kind == "file":  # posted as a file, but still something the user may ask for by type
        family = document.mime_type.partition("/")[0]
        if family == "video" or PurePath(name).suffix.lower() in _VIDEO_FILES:
            kinds.add("video")
        elif family == "audio":
            kinds.add("audio")
        elif family == "image":
            kinds.add("photo")

    return {
        "key": f"doc{document.id}",
        "kind": kind,
        "kinds": frozenset(kinds),
        "name": name,
        "mime": document.mime_type,
        "size": document.size,
        "dc_id": document.dc_id,
        "location": types.InputDocumentFileLocation(
            document.id, document.access_hash, document.file_reference, thumb_size=""
        ),
    }


def _photo(photo: Any) -> dict[str, Any] | None:
    sizes = [
        (size.w * size.h, size.type, max(size.sizes) if hasattr(size, "sizes") else size.size)
        for size in photo.sizes
        if isinstance(size, types.PhotoSize | types.PhotoSizeProgressive)
    ]
    if not sizes:
        return None
    _, letter, size = max(sizes)
    return {
        "key": f"photo{photo.id}",
        "kind": "photo",
        "kinds": frozenset({"photo"}),
        "name": "",
        "mime": "image/jpeg",
        "size": size,
        "dc_id": photo.dc_id,
        "location": types.InputPhotoFileLocation(
            photo.id, photo.access_hash, photo.file_reference, thumb_size=letter
        ),
    }
