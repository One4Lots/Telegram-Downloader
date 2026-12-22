"""Many connections to one Telegram data centre, used only to fetch pieces of files.

An ordinary client asks for one piece, waits for it, then asks for the next, so
most of the time is spent waiting. Here several connections always have several
requests on the way. Telegram documents this way of downloading
(https://core.telegram.org/api/files), and the limits below are those of its own
desktop app: 8 connections with 2 MB on the way on each.

This is the only module that uses private parts of Telethon.
"""

import asyncio
import contextlib
import copy
import math
import time
from collections import deque
from typing import Any

from telethon import errors
from telethon.crypto import AuthKey
from telethon.network import MTProtoSender
from telethon.tl import functions, types
from telethon.tl.alltlobjects import LAYER

from .account import LOGIN_OVER, LONGEST_PAUSE, SERVER_TROUBLE, SLOW_DOWN, Account
from .errors import LoginEnded, NetworkDown, TgdlError, TooFast

CHUNK = 512 * 1024
REQUESTS_PER_LINK = 4
SECONDS_IN_FLIGHT = 1.5
SMALLEST_WINDOW = 4
RECOVER_EVERY = 64  # chunks delivered without complaint before trying to go faster again

CONNECT_TIMEOUT = 20
STALL_AFTER = 20  # a connection that owes us data and is silent this long is dead
OFFLINE_LIMIT = 2 * 60 * 60  # enough to sit out a power cut
TRANSPORT_PAUSE = 60


class LinkLost(Exception):
    """A connection broke. Whatever was asked on it must be asked again."""


class TransportFlood(Exception):
    """Telegram refused the connection itself (HTTP 429 at transport level).

    Telethon disconnects with this and tells us no duration, unlike an RPC
    flood wait. We guess a minute, which is cheap: the window pauses anyway.
    """


class Meter:
    """Bytes per second over the last few seconds."""

    def __init__(self, span: float):
        self._span = span
        self._started = time.monotonic()
        self._samples: deque[tuple[float, int]] = deque()
        self._sum = 0

    def add(self, count: int) -> None:
        self._samples.append((time.monotonic(), count))
        self._sum += count

    def rate(self) -> float:
        now = time.monotonic()
        while self._samples and self._samples[0][0] < now - self._span:
            self._sum -= self._samples.popleft()[1]
        elapsed = min(now - self._started, self._span)
        return self._sum / elapsed if elapsed > 0.5 else 0.0


class Window:
    """How many chunks may be on their way at once.

    It aims for about 1.5 seconds of traffic. That is enough to keep a long
    line full, and little enough that a dropped connection wastes seconds of
    data rather than minutes. When Telegram says "slow down" everything pauses
    for as long as it asked, and then continues at half the pace.
    """

    def __init__(self, links: int):
        self._limit = links * REQUESTS_PER_LINK
        self._ceiling = self._limit
        self._meter = Meter(span=4)
        self._waiting: deque[asyncio.Future[None]] = deque()
        self._resume_at = 0.0
        self._since_pause = 0
        self.in_flight = 0
        self.pauses = 0

    @property
    def size(self) -> int:
        useful = math.ceil(self._meter.rate() * SECONDS_IN_FLIGHT / CHUNK) + 2
        return max(SMALLEST_WINDOW, min(useful, self._ceiling))

    @property
    def pause_left(self) -> float:
        return max(0.0, self._resume_at - time.monotonic())

    async def enter(self) -> None:
        while True:
            if pause := self.pause_left:
                await asyncio.sleep(pause)
            elif self.in_flight < self.size:
                self.in_flight += 1
                return
            else:
                turn = asyncio.get_running_loop().create_future()
                self._waiting.append(turn)
                try:
                    await turn
                except asyncio.CancelledError:
                    if not turn.cancelled():
                        self._wake()  # it was our turn, but we are leaving: pass it on
                    raise

    def leave(self) -> None:
        self.in_flight -= 1
        self._wake()

    def _wake(self) -> None:
        free = self.size - self.in_flight
        while self._waiting and free > 0:
            turn = self._waiting.popleft()
            if not turn.done():
                turn.set_result(None)
                free -= 1

    def delivered(self, count: int) -> None:
        self._meter.add(count)
        self._since_pause += 1
        if self._since_pause % RECOVER_EVERY == 0:
            self._ceiling = min(self._limit, self._ceiling + 1)

    def push_back(self, seconds: int) -> None:
        """Telegram asked for a pause. All requests on the way tend to say so at once."""
        if not self.pause_left:
            self.pauses += 1
            self._ceiling = max(SMALLEST_WINDOW, self.size // 2)
            self._since_pause = 0
        self._resume_at = max(self._resume_at, time.monotonic() + max(seconds, 1))


def _with_pulse(base: type) -> type:
    """A Telethon connection that remembers when bytes last came in."""

    class Connection(base):
        last_heard = 0.0

        async def _connect(self, timeout=None, ssl=None):
            await super()._connect(timeout=timeout, ssl=ssl)
            feed = self._reader.feed_data

            def feed_data(data):
                self.last_heard = time.monotonic()
                feed(data)

            self._reader.feed_data = feed_data

    return Connection


class Link:
    """One connection."""

    def __init__(self, sender: MTProtoSender, connection: Any):
        self._sender = sender
        self._connection = connection
        self.in_flight = 0

    @property
    def alive(self) -> bool:
        return self._sender.is_connected() and self._sender._transport_connected()

    @property
    def key(self) -> AuthKey:
        return self._sender.auth_key

    async def ask(self, request: Any) -> Any:
        """Send a request and wait for the answer as long as bytes keep coming in."""
        try:
            reply = self._sender.send(request)
        except ConnectionError as error:
            raise LinkLost from error
        broken = self._sender._disconnected
        asked = time.monotonic()
        self.in_flight += 1
        try:
            while not reply.done():
                # Telethon never answers requests that were still queued when a
                # connection broke, so watching `reply` alone could wait forever.
                await asyncio.wait({reply, broken}, timeout=2, return_when="FIRST_COMPLETED")
                if broken.done() and not reply.done():
                    # Telethon disconnects with the reason in this future:
                    # a forgotten key (404) and a transport flood (429) must
                    # not look like an ordinary dropped connection, or we
                    # would reconnect and ask again for hours.
                    if not broken.cancelled():
                        reason = broken.exception()
                        if isinstance(reason, errors.AuthKeyNotFound):
                            raise reason
                        if isinstance(reason, errors.InvalidBufferError) and reason.code == 429:
                            raise TransportFlood from reason
                    raise LinkLost
                heard = max(asked, self._connection.last_heard)
                if not reply.done() and time.monotonic() - heard > STALL_AFTER:
                    raise LinkLost
            if reply.cancelled():
                raise LinkLost
            return reply.result()
        except (OSError, EOFError, BufferError, errors.SecurityError) as error:
            raise LinkLost from error
        finally:
            self.in_flight -= 1
            reply.cancel()

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            if writer := self._connection._writer:
                writer.transport.abort()  # nothing worth sending is left
            async with asyncio.timeout(5):
                await self._sender.disconnect()
        ended = self._sender._disconnected
        if ended.done() and not ended.cancelled():
            ended.exception()  # we know; keep asyncio from logging it


class Pool:
    """Up to `links` connections to one data centre, opened as they are needed."""

    def __init__(self, account: Account, dc_id: int, links: int):
        self.window = Window(links)
        self._account = account
        self._client = account.client
        self._dc_id = dc_id
        self._most = links
        self._connection = _with_pulse(self._client._connection)
        self._addresses: list[tuple[str, int]] = []
        self._links: list[Link] = []
        self._chores: set[asyncio.Task[None]] = set()
        self._opening = 0
        self._news = asyncio.Event()
        self._fatal: Exception | None = None
        self._failures = 0  # to connect, in a row
        self._refusals = 0  # of our key, in a row
        self._delivered_at = 0.0

        # The account's own data centre knows us already. Others need a login first.
        session = self._client.session
        self._at_home = dc_id == session.dc_id
        self._key: AuthKey | None = session.auth_key if self._at_home else None
        self._key_lock = asyncio.Lock()

    @property
    def offline(self) -> bool:
        return self._failures > 0 and not any(link.alive for link in self._links)

    async def fetch(self, location: Any, offset: int) -> bytes:
        """Get one chunk, through broken connections and pauses that Telegram asks for.

        What asking again cannot fix is raised just as Telethon raised it.
        """
        request = functions.upload.GetFileRequest(location, offset, CHUNK)
        server_trouble = 0
        while True:
            await self.window.enter()
            if self.window.in_flight == 1:
                self._delivered_at = time.monotonic()  # we were idle, not offline
            try:
                link = await self._pick_link()
                try:
                    reply = await link.ask(request)
                except LinkLost:
                    self._retire(link)
                    continue
                except TransportFlood:
                    self._retire(link)
                    self.window.push_back(TRANSPORT_PAUSE)
                    continue
                except LOGIN_OVER:
                    self._key_refused(link.key)
                    self._retire(link)
                    continue
                if not isinstance(reply, types.upload.File):
                    raise TgdlError("Telegram offers this file only through a CDN.")
                self.window.delivered(len(reply.bytes))
                self._delivered_at = time.monotonic()
                self._refusals = 0
                return reply.bytes
            except SLOW_DOWN as error:
                if error.seconds > LONGEST_PAUSE:
                    raise TooFast(error.seconds) from None
                self.window.push_back(error.seconds)
            except SERVER_TROUBLE:
                server_trouble += 1
                if server_trouble > 8:
                    raise
                await asyncio.sleep(min(2**server_trouble, 30))
            finally:
                self.window.leave()

    async def close(self) -> None:
        for chore in self._chores:
            chore.cancel()
        links, self._links = self._links, []
        await asyncio.gather(
            *(link.close() for link in links), *self._chores, return_exceptions=True
        )

    async def _pick_link(self) -> Link:
        """The least busy connection. Opens more while there is work for them."""
        while True:
            if self._fatal:
                raise self._fatal
            if time.monotonic() - self._delivered_at > OFFLINE_LIMIT:
                raise NetworkDown(
                    f"No connection to Telegram for {OFFLINE_LIMIT // 60} minutes.",
                    "What was downloaded is kept. Run the same command to continue.",
                )
            for link in [link for link in self._links if not link.alive]:
                self._retire(link)
            if len(self._links) + self._opening < min(self._most, self.window.in_flight):
                self._opening += 1
                self._in_background(self._open_link())
            if self._links:
                return min(self._links, key=lambda link: link.in_flight)
            await self._news.wait()

    async def _open_link(self) -> None:
        key = self._key
        try:
            self._links.append(await self._connect())
            self._failures = 0
        except LOGIN_OVER:
            self._key_refused(key)
        except TransportFlood:
            self.window.push_back(TRANSPORT_PAUSE)
            await asyncio.sleep(TRANSPORT_PAUSE)
        except SLOW_DOWN as error:
            self.window.push_back(error.seconds)
            await asyncio.sleep(min(error.seconds, LONGEST_PAUSE))
        except (LinkLost, NetworkDown, OSError, BufferError, errors.SecurityError, *SERVER_TROUBLE):
            self._failures += 1
            await asyncio.sleep(min(2 ** (self._failures / self._most), 15))
        except Exception as error:  # not the network, so asking again would not help
            self._fatal = error
        finally:
            self._opening -= 1
            self._news.set()
            self._news = asyncio.Event()

    async def _connect(self) -> Link:
        if self._key is None:
            async with self._key_lock:
                if self._key is None:
                    return await self._log_in()
        greeting = self._introduce(functions.help.GetConfigRequest())
        if self._at_home:  # or news about all chats would arrive on every connection
            greeting = functions.InvokeWithoutUpdatesRequest(greeting)
        return await self._dial(self._key, greeting)

    async def _log_in(self) -> Link:
        """Take the login over to this data centre."""
        export = functions.auth.ExportAuthorizationRequest(self._dc_id)
        ticket = await self._account.ask(lambda: self._client(export))
        link = await self._dial(
            None,
            self._introduce(functions.auth.ImportAuthorizationRequest(ticket.id, ticket.bytes)),
        )
        self._key = link.key
        return link

    def _introduce(self, request: Any) -> Any:
        """Every connection must first say what kind of app it belongs to."""
        introduction = copy.copy(self._client._init_request)
        introduction.query = request
        return introduction

    async def _dial(self, key: AuthKey | None, greeting: Any) -> Link:
        client = self._client
        host, port = await self._address()
        connection = self._connection(
            host, port, self._dc_id,
            loggers=client._log, proxy=client._proxy, local_addr=client._local_addr,
        )  # fmt: skip
        # Reconnecting is our job: we know better which requests still matter.
        # retries=0 still makes one attempt (Telethon's retry_range forces it).
        sender = MTProtoSender(
            AuthKey(key.key) if key else None,
            loggers=client._log, retries=0, delay=0,
            auto_reconnect=False, connect_timeout=CONNECT_TIMEOUT,
        )  # fmt: skip
        link = Link(sender, connection)
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT * 2):
                await sender.connect(connection)
                await link.ask(functions.InvokeWithLayerRequest(LAYER, greeting))
        except BaseException:
            await link.close()
            raise
        return link

    async def _address(self) -> tuple[str, int]:
        """Where to connect. Each failure moves on to the next: some networks block a few."""
        if not self._addresses:
            client = self._client
            await self._account.ask(lambda: client._get_dc(self._dc_id))  # loads the list
            options = [
                option
                for option in client._config.dc_options
                if option.id == self._dc_id
                and bool(option.ipv6) == client._use_ipv6
                and not (option.cdn or option.tcpo_only)
            ]
            options.sort(key=lambda option: bool(option.media_only))
            addresses = [(option.ip_address, option.port) for option in options]
            if self._at_home:  # the one the main connection uses is known to work
                addresses.insert(0, (client.session.server_address, client.session.port))
            self._addresses = list(dict.fromkeys(addresses))
            if not self._addresses:
                raise TgdlError(f"Telegram gives no address for data centre {self._dc_id}.")
        return self._addresses[self._failures % len(self._addresses)]

    def _key_refused(self, key: AuthKey | None) -> None:
        """Telegram does not accept our key here."""
        if key != self._key:
            return  # that was an old one
        self._refusals += 1
        self._failures += 1
        if self._refusals > 3:
            self._fatal = LoginEnded()
        elif not self._at_home:
            self._key = None  # log in to this data centre again

    def _retire(self, link: Link) -> None:
        if link in self._links:
            self._links.remove(link)
            self._in_background(link.close())

    def _in_background(self, work: Any) -> None:
        chore = asyncio.create_task(work)
        self._chores.add(chore)
        chore.add_done_callback(self._chores.discard)
