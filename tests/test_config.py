import pytest

from tgdl.config import Settings
from tgdl.errors import TgdlError
from tgdl.proxy import parse_proxy


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("TGDL_HOME", str(tmp_path))
    return tmp_path


def test_defaults():
    settings = Settings.load()
    assert settings.connections == 8
    assert settings.api_id == 0


def test_round_trip():
    settings = Settings.load()
    settings.api_id, settings.api_hash = 1234567, "a" * 32
    settings.save()
    again = Settings.load()
    assert again.api_id == 1234567
    assert again.api_hash == "a" * 32


def test_set_connections_bounds():
    settings = Settings.load()
    settings.set("connections", "16")
    assert settings.connections == 16
    for bad in ("0", "17", "many"):
        with pytest.raises(TgdlError):
            settings.set("connections", bad)


def test_set_proxy_validates_now():
    settings = Settings.load()
    with pytest.raises(TgdlError):
        settings.set("proxy", "tg://proxy?server=1.2.3.4&port=443&secret=ee00")
    settings.set("proxy", "socks5://127.0.0.1:1080")
    assert settings.proxy == "socks5://127.0.0.1:1080"


def test_set_unknown():
    with pytest.raises(TgdlError):
        Settings.load().set("volume", "11")


def test_proxy_forms():
    _connection, proxy = parse_proxy("socks5://user:pass@host.example:1080")
    assert proxy == ("socks5", "host.example", 1080, True, "user", "pass")
    _connection, proxy = parse_proxy("tg://proxy?server=host.example&port=443&secret=ddABC")
    assert proxy == ("host.example", 443, "ddABC")
    _connection, proxy = parse_proxy("https://t.me/socks?server=host.example&port=1080&user=u")
    assert proxy == ("socks5", "host.example", 1080, True, "u", None)
