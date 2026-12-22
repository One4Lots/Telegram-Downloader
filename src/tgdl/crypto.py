"""Fast AES for Telethon, with nothing to compile.

Telegram encrypts every byte with AES-256-IGE. Telethon can do that through the
`cryptg` package (which needs a Rust toolchain on Android) or through OpenSSL,
but it looks OpenSSL up with `ctypes.util.find_library`, and on Termux that only
works when a C compiler happens to be installed. When both fail, it silently
falls back to pure Python at well under 1 MB/s, and no internet connection can
make up for that.

Python's own `ssl` module is linked against the library we need, so it is always
on the phone. We find it ourselves and hand it to Telethon.
"""

import ctypes
import ctypes.util
import os
import sys
import time
from collections.abc import Iterator

# Checked before a library is trusted with real data: a wrong answer here would
# mean corrupt downloads. This is 32 zero bytes encrypted with key = IV = 0..31.
_KEY = _IV = bytes(range(32))
_IGE_VECTOR = bytes.fromhex("4a7f16441cee6781e8374f261edeb88dc77147ebd5121de8d0fae7762423b6bf")
_CTR_VECTOR = bytes.fromhex("5a6e045708fb7196f02e553d02c3a69260f310d5c385585d5516fb5172e520cf")


class LibCrypto:
    """The few OpenSSL functions we use."""

    def __init__(self, path: str):
        lib = ctypes.CDLL(path)
        buffer, size, number = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int
        self._encrypt_key = lib.AES_set_encrypt_key
        self._decrypt_key = lib.AES_set_decrypt_key
        for function in (self._encrypt_key, self._decrypt_key):
            function.argtypes = [buffer, number, buffer]
            function.restype = number
        self._ige = lib.AES_ige_encrypt
        self._ige.argtypes = [buffer, buffer, size, buffer, buffer, number]
        self._ige.restype = None

        self._new_context = lib.EVP_CIPHER_CTX_new
        self._new_context.restype = ctypes.c_void_p
        self._free_context = lib.EVP_CIPHER_CTX_free
        self._free_context.argtypes = [buffer]
        self._free_context.restype = None
        lib.EVP_aes_256_ctr.restype = ctypes.c_void_p
        self._ctr_cipher = lib.EVP_aes_256_ctr()
        self._start = lib.EVP_EncryptInit_ex
        self._start.argtypes = [buffer, buffer, buffer, buffer, buffer]
        self._update = lib.EVP_EncryptUpdate
        self._update.argtypes = [buffer, buffer, buffer, buffer, number]

        if (
            self.encrypt_ige(bytes(32), _KEY, _IV) != _IGE_VECTOR
            or self.decrypt_ige(_IGE_VECTOR, _KEY, _IV) != bytes(32)
            or self.ctr(_KEY, _IV[:16]).encrypt(bytes(32)) != _CTR_VECTOR
        ):
            raise ValueError(f"{path} gives wrong results")

    def encrypt_ige(self, data: bytes, key: bytes, iv: bytes) -> bytes:
        return self._run_ige(self._encrypt_key, data, key, iv, 1)

    def decrypt_ige(self, data: bytes, key: bytes, iv: bytes) -> bytes:
        return self._run_ige(self._decrypt_key, data, key, iv, 0)

    def _run_ige(self, prepare, data: bytes, key: bytes, iv: bytes, encrypt: int) -> bytes:
        if len(data) % 16:
            raise ValueError("AES-IGE data must come in 16-byte blocks")  # OpenSSL would abort()
        schedule = (ctypes.c_uint32 * 64)()  # AES_KEY is 61 words
        prepare(key, len(key) * 8, schedule)
        chain = ctypes.create_string_buffer(iv, len(iv))
        out = ctypes.create_string_buffer(len(data))
        self._ige(data, out, len(data), schedule, chain, encrypt)
        return out.raw

    def ctr(self, key: bytes, iv: bytes) -> "CtrStream":
        return CtrStream(self, key, iv)


class CtrStream:
    """AES-256-CTR keystream. MTProto proxies wrap all traffic in it."""

    def __init__(self, lib: LibCrypto, key: bytes, iv: bytes):
        self._lib = lib
        self._context = lib._new_context()
        if not self._context or not lib._start(self._context, lib._ctr_cipher, None, key, iv):
            raise ValueError("OpenSSL could not set up AES-CTR")

    def encrypt(self, data: bytes) -> bytes:
        data = bytes(data)
        out = ctypes.create_string_buffer(len(data))
        written = ctypes.c_int()
        if not self._lib._update(self._context, out, ctypes.byref(written), data, len(data)):
            raise ValueError("AES-CTR failed")
        return out.raw

    decrypt = encrypt  # in counter mode both directions are the same operation

    def __del__(self) -> None:
        if context := getattr(self, "_context", None):
            self._lib._free_context(context)


def _candidates() -> Iterator[str]:
    """Places libcrypto may be, most trustworthy first."""
    if sys.platform == "darwin":
        return  # macOS kills processes that load its private libcrypto
    try:
        import ssl  # noqa: F401  (loads the library we are about to look for)

        with open("/proc/self/maps") as maps:
            for line in maps:
                fields = line.split(maxsplit=5)
                if len(fields) == 6 and "libcrypto" in os.path.basename(fields[5]):
                    yield fields[5].removesuffix(" (deleted)").strip()
                    break
    except (ImportError, OSError):
        pass
    if prefix := os.environ.get("PREFIX"):
        yield f"{prefix}/lib/libcrypto.so"
    if found := ctypes.util.find_library("crypto"):
        yield found


def find_libcrypto() -> LibCrypto | None:
    for path in _candidates():
        try:
            return LibCrypto(path)
        except (OSError, AttributeError, ValueError):
            continue
    return None


def install() -> str:
    """Give Telethon the fastest AES there is. Returns the name of what it got."""
    from telethon.crypto import aes, libssl
    from telethon.network.connection import tcpmtproxy, tcpobfuscated

    ours = find_libcrypto()
    if ours:
        libssl.encrypt_ige, libssl.decrypt_ige = ours.encrypt_ige, ours.decrypt_ige
        # Telethon has no fast path at all for this one.
        tcpmtproxy.AESModeCTR = tcpobfuscated.AESModeCTR = ours.ctr
    if aes.cryptg:
        return "cryptg"
    if libssl.decrypt_ige:
        return "OpenSSL"
    return "pure Python"


def measure() -> float:
    """Decryption speed in bytes per second, using whatever Telethon is using."""
    from telethon.crypto import AES

    block = os.urandom(64 * 1024)
    done, started = 0, time.perf_counter()
    while (elapsed := time.perf_counter() - started) < 0.4:
        AES.decrypt_ige(block, _KEY, _IV)
        done += len(block)
    return done / elapsed
