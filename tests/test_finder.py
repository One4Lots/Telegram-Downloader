import types as pytypes
from datetime import UTC, datetime, timedelta

from telethon.tl import types

from tgdl.finder import Finder, Wish
from tgdl.history import History
from tgdl.links import Chat, Post

UTC = UTC
BASE = datetime(2026, 1, 1, tzinfo=UTC)
CHAT = types.Channel(
    id=777, title="Chan", access_hash=111,
    photo=types.ChatPhotoEmpty(), date=BASE,
)


def doc_message(mid, name, size=100, grouped=None, when=None, ttl=None):
    document = types.Document(
        id=1000 + mid, access_hash=9, file_reference=b"r", date=when or BASE,
        mime_type="video/mp4", size=size, thumbs=None, video_thumbs=None, dc_id=2,
        attributes=[
            types.DocumentAttributeVideo(duration=5, w=1, h=1),
            types.DocumentAttributeFilename(file_name=name),
        ],
    )
    media = types.MessageMediaDocument(document=document, ttl_seconds=ttl)
    return types.Message(
        id=mid, peer_id=types.PeerChannel(channel_id=777), date=when or BASE,
        message="", media=media, grouped_id=grouped,
    )


class FakeClient:
    def __init__(self, by_id, entity=None):
        self.by_id = by_id
        self.entity = entity or CHAT

    async def __call__(self, request):
        group = types.Channel(
            id=888, title="Chan comments", access_hash=2,
            photo=types.ChatPhotoEmpty(), date=BASE,
        )
        first = pytypes.SimpleNamespace(peer_id=types.PeerChannel(channel_id=888))
        return pytypes.SimpleNamespace(messages=[first], chats=[group])

    async def get_entity(self, peer):
        return self.entity

    async def get_messages(self, entity, ids=None, **kwargs):
        if ids is not None:
            return [self.by_id.get(i) for i in ids]
        before = kwargs.get("offset_id") or 0
        older = sorted(
            (i for i in self.by_id if not before or i < before), reverse=True
        )
        return [self.by_id[i] for i in older[:2]]  # two at a time, on purpose


class FakeAccount:
    def __init__(self, client):
        self.client = client
        self.patience = 60

    async def ask(self, action):
        return await action()


def finder_with(messages, tmp_path, entity=None):
    account = FakeAccount(FakeClient(messages, entity))
    return Finder(account, History(tmp_path / "h.db"), lambda chats: chats[0])


def sample_messages():
    messages = {
        i: doc_message(i, f"v{i}.mp4", 100 * i, when=BASE + timedelta(days=i))
        for i in range(1, 6)
    }
    messages[42] = doc_message(42, "a.mp4", 100, 777, BASE + timedelta(days=40))
    messages[43] = doc_message(43, "b.mp4", 200, 777, BASE + timedelta(days=41))
    messages[44] = doc_message(44, "c.mp4", 300, 777, BASE + timedelta(days=42))
    return messages


async def test_album(tmp_path):
    finder = finder_with(sample_messages(), tmp_path)
    found = await finder.find(Post(chat="chan", first=43, last=43), Wish())
    assert [m.post_id for m in found] == [42, 43, 44]


async def test_chat_newest_first_then_oldest(tmp_path):
    finder = finder_with(sample_messages(), tmp_path)
    found = await finder.find(Chat(name="chan"), Wish(newest=2))
    assert [m.post_id for m in found] == [43, 44]


async def test_since(tmp_path):
    finder = finder_with(sample_messages(), tmp_path)
    found = await finder.find(
        Chat(name="chan"), Wish(since=BASE + timedelta(days=3))
    )
    assert [m.post_id for m in found] == [3, 4, 5, 42, 43, 44]


async def test_self_destructing_is_left_out(tmp_path):
    messages = {7: doc_message(7, "gone.mp4", ttl=30)}
    finder = finder_with(messages, tmp_path)
    found = await finder.find(Post(chat="chan", first=7, last=7), Wish())
    assert found == []
    assert finder.left_out["set to self-destruct"] == 1


async def test_kind_and_size_filters(tmp_path):
    finder = finder_with(sample_messages(), tmp_path)
    found = await finder.find(Chat(name="chan"), Wish(kinds=frozenset({"photo"})))
    assert found == []
    found = await finder.find(Chat(name="chan"), Wish(min_size=250, max_size=300))
    assert [m.post_id for m in found] == [3, 44]


async def test_comment_link_in_broadcast_channel(tmp_path):
    broadcast = types.Channel(
        id=777, title="Chan", access_hash=111, broadcast=True,
        photo=types.ChatPhotoEmpty(), date=BASE,
    )
    messages = {456: doc_message(456, "comment-video.mp4")}
    finder = finder_with(messages, tmp_path, entity=broadcast)
    found = await finder.find(
        Post(chat="chan", first=456, last=456, middle=123), Wish()
    )
    assert [m.post_id for m in found] == [456]
    assert found[0].name == "comment-video.mp4"
