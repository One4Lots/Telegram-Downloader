import types as pytypes
from datetime import UTC, datetime

from telethon import errors

from tgdl.engine import Engine, Transfer
from tgdl.media import Media
from tgdl.pool import CHUNK

DATA = bytes(i % 251 for i in range(3000))


def media(key="doc1", loc="loc1", dc=2, size=None):
    size = len(DATA) if size is None else size
    return Media(
        key=key, kinds=frozenset({"video"}), name="v.mp4", size=size,
        date=datetime(2026, 1, 1, tzinfo=UTC), chat=None, post_id=1,
        dc_id=dc, location=loc,
    )


class FakePool:
    """plan maps location -> list of errors to raise before serving bytes."""

    def __init__(self, data=DATA, plan=None, short_first=0):
        self.data = data
        self.plan = {loc: list(errs) for loc, errs in (plan or {}).items()}
        self.short_first = short_first
        self.calls = 0

    async def fetch(self, location, offset):
        self.calls += 1
        if self.plan.get(location):
            raise self.plan[location].pop(0)
        if self.short_first:
            self.short_first -= 1
            return self.data[offset : offset + 10]
        return self.data[offset : offset + CHUNK]


def engine_with(pools, look_again=None):
    account = pytypes.SimpleNamespace()
    eng = Engine(account, 2, look_again or _no_renew)
    eng._pools = pools
    return eng


async def _no_renew(m):
    raise AssertionError("should not need to renew")


def migrated(dc):
    error = errors.FileMigrateError(None)
    error.new_dc = dc
    return error


async def test_download(tmp_path):
    eng = engine_with({2: FakePool()})
    transfer = Transfer(media())
    path = await eng.download(transfer, tmp_path, tmp_path / "out")
    assert path.read_bytes() == DATA
    assert transfer.received == len(DATA)


async def test_expired_reference_is_renewed(tmp_path):
    renewed = []

    async def look_again(m):
        renewed.append(m.key)
        return media(loc="loc2")

    pool = FakePool(plan={"loc1": [errors.FileReferenceExpiredError(None)]})
    eng = engine_with({2: pool}, look_again)
    path = await eng.download(Transfer(media()), tmp_path, tmp_path / "out")
    assert path.read_bytes() == DATA
    assert renewed == ["doc1"]
    assert pool.calls == 2


async def test_migration_moves_dc(tmp_path):
    eng = engine_with({2: FakePool(plan={"loc1": [migrated(9)]}), 9: FakePool()})
    path = await eng.download(Transfer(media()), tmp_path, tmp_path / "out")
    assert path.read_bytes() == DATA


async def test_short_reads_are_retried(tmp_path):
    eng = engine_with({2: FakePool(short_first=2)})
    path = await eng.download(Transfer(media()), tmp_path, tmp_path / "out")
    assert path.read_bytes() == DATA


async def test_resume_skips_finished_chunks(tmp_path):
    pool = FakePool()
    eng = engine_with({2: pool})
    first = Transfer(media())
    # Pretend a previous run finished the only chunk: pre-create via a full download,
    # delete the result, then a new engine must fetch nothing again only if the
    # .part map survived -- here it did not, so instead check map resume directly:
    from tgdl.partial import Partial

    partial = Partial(tmp_path, "doc1", len(DATA), CHUNK)
    partial.write(0, DATA)
    partial.save_map()
    partial.close()
    path = await eng.download(first, tmp_path, tmp_path / "out")
    assert path.read_bytes() == DATA
    assert pool.calls == 0
    assert first.received == 0
