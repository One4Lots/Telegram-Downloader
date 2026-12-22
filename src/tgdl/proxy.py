"""Proxy settings, for networks where Telegram is blocked or slowed down."""

from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from telethon.network.connection import (
    ConnectionTcpFull,
    ConnectionTcpMTProxyRandomizedIntermediate,
)

from .errors import TgdlError

_EXAMPLES = "Examples: socks5://127.0.0.1:1080, http://user:pass@host:8080, tg://proxy?server=..."


def parse_proxy(text: str) -> tuple[type, Any]:
    """The Telethon connection class and proxy argument for what the user typed."""
    if not text:
        return ConnectionTcpFull, None
    parts = urlsplit(text)
    try:
        if parts.scheme in ("socks5", "socks4", "http") and parts.hostname and parts.port:
            user = unquote(parts.username) if parts.username else None
            password = unquote(parts.password) if parts.password else None
            return ConnectionTcpFull, (
                parts.scheme, parts.hostname, parts.port, True, user, password,
            )  # fmt: skip

        # The links people share: tg://proxy?server=...  or  https://t.me/socks?server=...
        action = parts.netloc if parts.scheme == "tg" else parts.path.strip("/")
        value = {name: values[0] for name, values in parse_qs(parts.query).items()}
        if action == "socks":
            return ConnectionTcpFull, (
                "socks5", value["server"], int(value["port"]), True,
                value.get("user"), value.get("pass"),
            )  # fmt: skip
        if action == "proxy":
            return ConnectionTcpMTProxyRandomizedIntermediate, (
                value["server"], int(value["port"]), _mtproxy_secret(value["secret"]),
            )  # fmt: skip
    except (KeyError, ValueError):
        pass
    raise TgdlError(f"This proxy address does not look right: {text}", _EXAMPLES)


def _mtproxy_secret(secret: str) -> str:
    # "ee" secrets (and their base64 form, "7") disguise traffic as a website.
    # Telethon cannot do that; it would connect and then hang.
    if secret[:2].lower() == "ee" or secret.startswith("7"):
        raise TgdlError(
            "This proxy uses fake-TLS, which is not supported.",
            "Use a SOCKS5 proxy, or an MTProto proxy whose secret starts with dd.",
        )
    return secret
