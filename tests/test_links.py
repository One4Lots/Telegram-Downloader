import pytest

from tgdl.errors import TgdlError
from tgdl.links import Chat, Invite, Post, Title, parse, parse_all


@pytest.mark.parametrize(
    "text,expected",
    [
        ("https://t.me/durov/123", Post(chat="durov", first=123, last=123)),
        ("t.me/durov/123", Post(chat="durov", first=123, last=123)),
        ("https://t.me/durov/123/456", Post(chat="durov", first=456, last=456, middle=123)),
        ("https://t.me/s/durov/5", Post(chat="durov", first=5, last=5)),
        ("durov.t.me/7", Post(chat="durov", first=7, last=7)),
        ("T.me/durov/1", Post(chat="durov", first=1, last=1)),
        ("(https://t.me/durov/5)", Post(chat="durov", first=5, last=5)),
        ("t.me/c/1234567890/55", Post(chat=-1001234567890, first=55, last=55)),
        (
            "https://t.me/c/1234567890/55/100-200?single",
            Post(chat=-1001234567890, first=100, last=200, single=True, middle=55),
        ),
        ("https://t.me/durov/12?comment=99", Post(chat="durov", first=12, last=12, comment=99)),
        ("tg://resolve?domain=durov&post=9", Post(chat="durov", first=9, last=9)),
        ("tg://privatepost?channel=123&post=4", Post(chat=-1000000000123, first=4, last=4)),
        ("https://t.me/+AbCdEfGh12345", Invite(code="AbCdEfGh12345")),
        ("https://t.me/joinchat/AAAA", Invite(code="AAAA")),
        ("@durov", Chat(name="durov")),
        ("-1001234567890", Chat(name=-1001234567890)),
        ("1234567890", Chat(name=1234567890)),
        ("me", Chat(name="me")),
        ("Saved Messages", Chat(name="me")),
        ("https://telegram.me/durov", Chat(name="durov")),
        ("Movies [HD] Club", Title(words="Movies [HD] Club")),
        ("Lecture", Title(words="Lecture")),
    ],
)
def test_parse(text, expected):
    assert parse(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/x",
        "https://t.me/addstickers/foo",
        "https://t.me/durov/abc",
        "https://t.me/",
        "https://t.me/durov/0",
    ],
)
def test_parse_rejects(text):
    with pytest.raises(TgdlError):
        parse(text)


def test_parse_all_joins_plain_words():
    assert parse_all(["Family", "Group"]) == [Title(words="Family Group")]
    assert parse_all(["@chan", "Family", "Group"]) == [
        Chat(name="chan"),
        Title(words="Family Group"),
    ]
    assert parse_all(["https://t.me/durov/1", "@other"]) == [
        Post(chat="durov", first=1, last=1),
        Chat(name="other"),
    ]
