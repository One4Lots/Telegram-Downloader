import types as pytypes

from telethon import errors
from telethon.tl import types

from tgdl.pool import LinkLost, Meter, Pool, Window


def test_meter_rate():
    meter = Meter(span=10)
    meter.add(1000)
    assert meter.rate() == 0  # too young to judge
    meter._started -= 5  # pretend five seconds passed (white-box, on purpose)
    assert abs(meter.rate() - 200) < 1


def test_window_begins_at_desktop_limits():
    window = Window(8)
    assert window._limit == 32  # 8 connections x 4 requests on the way
    assert window.size >= 4


async def test_window_pause():
    window = Window(2)
    assert window.pause_left == 0
    window.push_back(30)
    assert window.pause_left > 29
    assert window.pauses == 1
    window.push_back(10)  # a second complaint does not pause twice over
    assert window.pauses == 1
    assert window.pause_left > 29


class FakeLink:
    def __init__(self, key, behaviours):
        self.key = key
        self.behaviours = list(behaviours)
        self.calls = 0

    async def ask(self, request):
        self.calls += 1
        behaviour = self.behaviours.pop(0)
        if behaviour == "lost":
            raise LinkLost
        if behaviour == "flood":
            raise errors.FloodWaitError(None, capture=1)
        if behaviour == "notfound":
            raise errors.AuthKeyNotFound()
        return types.upload.File(
            type=types.storage.FileUnknown(), mtime=0, bytes=b"hello-bytes"
        )

    async def close(self):
        pass


def make_pool(links):
    key = object()
    account = pytypes.SimpleNamespace(
        client=pytypes.SimpleNamespace(
            session=pytypes.SimpleNamespace(
                dc_id=2, auth_key=key, server_address="host", port=443
            ),
            _connection=object,
            _config=None,
            _use_ipv6=False,
        )
    )
    pool = Pool(account, 2, 2)
    pool._key = key
    sequence = iter(links)

    async def pick():
        return next(sequence)

    pool._pick_link = pick
    return pool, key


async def test_fetch_survives_lost_flood_and_refused_key():
    links = [
        FakeLink(object(), ["lost"]),
        FakeLink(object(), ["flood"]),
        FakeLink(object(), ["notfound"]),
        FakeLink(object(), ["ok"]),
    ]
    pool, key = make_pool(links)
    for link in links:
        link.key = key
    assert await pool.fetch("somewhere", 0) == b"hello-bytes"
    assert [link.calls for link in links] == [1, 1, 1, 1]
    assert pool.window.pauses == 1
    assert pool._refusals == 0  # reset by the successful delivery
