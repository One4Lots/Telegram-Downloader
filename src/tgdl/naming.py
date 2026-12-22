"""File names that are safe on a phone's shared storage."""

import mimetypes
import re
import unicodedata
from datetime import datetime
from pathlib import PurePath

# Shared storage and SD cards refuse these. The newline is here because captions have them.
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')
# Direction overrides can make "exe.mp4" out of "4pm.exe"; the others are just invisible.
# (U+200C and U+200D stay: Bengali, Persian and emoji need them.)
_INVISIBLE = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,10}")

# The limit on Android is 255 bytes, and one Bengali letter is three of them.
MAX_BYTES = 220

_EXTENSIONS = {
    "application/x-rar-compressed": ".rar",
    "application/x-tgsticker": ".tgs",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/x-m4a": ".m4a",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
}


def clean(text: str, max_bytes: int = MAX_BYTES) -> str:
    """Make text usable as a single file or folder name. May come back empty."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFC", text))
    text = _FORBIDDEN.sub("_", text)
    text = re.sub(r"\s+", " ", text)
    # A leading dot would hide the file, and "." or ".." would leave the folder.
    text = text.strip(" .")
    return text.encode()[:max_bytes].decode(errors="ignore").rstrip(" .")


def file_name(original: str, caption: str, kind: str, mime: str, when: datetime, post: int) -> str:
    """The best name for a file: its own, else its caption, else what it is and when."""
    suffix = PurePath(original).suffix
    # "Lesson 1.2" is a video without an extension, but "backup.zip.001" is complete.
    is_number = suffix[1:].isdigit() and mime in _EXTENSIONS
    if _EXTENSION.fullmatch(suffix) and not is_number:
        stem = original.removesuffix(suffix)
    else:
        stem = original
        suffix = _EXTENSIONS.get(mime) or mimetypes.guess_extension(mime or "") or ""
    if not original:
        stem = next((line for line in caption.splitlines() if clean(line)), "")[:80]
    stem = clean(stem, MAX_BYTES - len(suffix))
    return (stem or f"{kind}_{when:%Y-%m-%d}_{post}") + suffix


def numbered(name: str, number: str) -> str:
    """name.mp4 -> name (123).mp4"""
    path = PurePath(name)
    return f"{path.stem} ({number}){path.suffix}"
