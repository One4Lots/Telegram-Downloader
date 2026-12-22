import pytest

from tgdl.crypto import find_libcrypto

KEY = bytes(range(32))
IGE_VECTOR = bytes.fromhex("4a7f16441cee6781e8374f261edeb88dc77147ebd5121de8d0fae7762423b6bf")
CTR_VECTOR = bytes.fromhex("5a6e045708fb7196f02e553d02c3a69260f310d5c385585d5516fb5172e520cf")


@pytest.fixture(scope="module")
def lib():
    found = find_libcrypto()
    if found is None:
        pytest.skip("no libcrypto with AES-IGE on this system")
    return found


def test_ige_round_trip(lib):
    data = bytes(range(256)) * 4
    encrypted = lib.encrypt_ige(data, KEY, KEY)
    assert encrypted != data
    assert lib.decrypt_ige(encrypted, KEY, KEY) == data


def test_ige_known_vector(lib):
    assert lib.encrypt_ige(bytes(32), KEY, KEY) == IGE_VECTOR
    assert lib.decrypt_ige(IGE_VECTOR, KEY, KEY) == bytes(32)


def test_ctr_known_vector(lib):
    assert lib.ctr(KEY, KEY[:16]).encrypt(bytes(32)) == CTR_VECTOR


def test_ige_rejects_partial_blocks(lib):
    with pytest.raises(ValueError):
        lib.encrypt_ige(b"short", KEY, KEY)
