import types as pytypes
from datetime import UTC, datetime

from telethon.tl import types as tltypes

from tgdl.batch import Batch, make_plan
from tgdl.engine import Engine
from tgdl.history import History
from tgdl.media import Media
from tgdl.pool import CHUNK

CHAT = tltypes.Channel(
    id=777, title="Chan", access_hash=1, photo=tltypes.ChatPhotoEmpty(),
    date=datetime(2026, 1, 1, tzinfo=UTC),
)


def media(key, name, size, post_id):
    return Media(
        key=key, kinds=frozenset({"video"}), name=name, size=size,
        date=datetime(2026, 1, 1, tzinfo=UTC), chat=CHAT,
        post_id=post_id, dc_id=2, location=object(),
    )


class FakePool:
    def __init__(self, blobs):
        self.blobs = blobs  # id(location) -> bytes

    async def fetch(self, location, offset):
        return self.blobs[id(location)][offset : offset + CHUNK]


async def test_plan_and_run(tmp_path):
    history = History(tmp_path / "h.db")
    first = media("doc1", "b.mp4", 200, 43)
    second = media("doc2", "c.mp4", 300, 44)
    blobs = {
        id(first.location): bytes([43]) * 200,
        id(second.location): bytes([44]) * 300,
    }
    account = pytypes.SimpleNamespace(client=None)
    engine = Engine(account, 2, None)
    engine._pools = {2: FakePool(blobs)}
    root = tmp_path / "dl"

    plan = make_plan([first, first, second], history, root)  # duplicate deduplicated
    assert len(plan.new) == 2
    assert plan.here == [] and plan.gone == []

    batch = Batch(engine, history, root, plan.new)
    await batch.run()
    assert batch.failed == 0
    assert len(batch.saved) == 2
    for path, byte in zip(sorted(batch.saved), [43, 44], strict=True):
        assert path.read_bytes() == bytes([byte]) * path.stat().st_size

    again = make_plan([first, second], history, root)
    assert len(again.here) == 2 and again.new == []

    batch.saved[0].unlink()
    gone = make_plan([first, second], history, root)
    assert len(gone.gone) == 1
    assert len(gone.here) == 1


async def test_one_bad_file_does_not_stop_others(tmp_path):
    history = History(tmp_path / "h.db")
    good = media("doc1", "good.mp4", 10, 1)
    bad = media("doc2", "bad.mp4", 10, 2)
    blobs = {id(good.location): b"g" * 10, id(bad.location): b""}
    account = pytypes.SimpleNamespace(client=None)
    engine = Engine(account, 2, None)
    engine._pools = {2: FakePool(blobs)}
    batch = Batch(engine, history, tmp_path / "dl", [bad, good])
    await batch.run()
    assert [p.name for p in batch.saved] == ["good.mp4"]
    assert batch.failed == 1
