"""The encryption calls, against published answers and against the `cryptography` package."""

import os
import random
import sys

import pytest

from keybox.core import aesgcm, crypto

# McGrew and Viega, "The Galois/Counter Mode of Operation", AES-256 test cases 13, 14 and 16
PUBLISHED = [
    ("00" * 32, "00" * 12, "", "", "530f8afbc74536b9a963b4f1c4cb738b"),
    ("00" * 32, "00" * 12, "00" * 16, "", "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919"),
    ("feffe9928665731c6d6a8f9467308308" * 2, "cafebabefacedbaddecaf888",
     "d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a72"
     "1c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b39",
     "feedfacedeadbeeffeedfacedeadbeefabaddad2",
     "522dc1f099567d07f47f37a32a84427d643a8cdcbfe5c0c97598a2bd2555d1aa"
     "8cb08e48590dbb3da7b08b1056828838c5f61e6393ba7a0abcc9f662"
     "76fc6ece0f4e1768cddf8853bb2d551b"),
]


@pytest.mark.parametrize("key, nonce, plain, label, sealed", PUBLISHED)
def test_published_answers(key, nonce, plain, label, sealed):
    key, nonce, plain, label, sealed = map(bytes.fromhex, (key, nonce, plain, label, sealed))
    assert aesgcm.encrypt(key, nonce, plain, label) == sealed
    assert aesgcm.decrypt(bytearray(key), nonce, sealed, label) == plain


def test_same_bytes_as_the_cryptography_package():
    aead = pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead", exc_type=ImportError)
    pick = random.Random(1)
    for size in [0, 1, 15, 16, 17, 31, 32, 33, 100_000] + [pick.randrange(4000) for _ in range(500)]:
        key, nonce, plain, label = os.urandom(32), os.urandom(12), os.urandom(size), os.urandom(pick.randrange(200))
        sealed = aesgcm.encrypt(key, nonce, plain, label)
        assert sealed == aead.AESGCM(key).encrypt(nonce, plain, label)
        assert aesgcm.decrypt(key, nonce, sealed, label) == plain


def test_any_changed_bit_is_refused():
    key, nonce, plain, label = os.urandom(32), os.urandom(12), b"sk-test-FAKE-value", b"label"
    sealed = aesgcm.encrypt(key, nonce, plain, label)

    def changed(data, bit):
        out = bytearray(data)
        out[bit // 8] ^= 1 << bit % 8
        return bytes(out)

    tries = [(key, nonce, changed(sealed, bit), label) for bit in range(len(sealed) * 8)]
    tries += [(changed(key, bit), nonce, sealed, label) for bit in range(256)]
    tries += [(key, changed(nonce, bit), sealed, label) for bit in range(96)]
    tries += [(key, nonce, sealed, changed(label, bit)) for bit in range(40)]
    tries += [(key, nonce, sealed[:size], label) for size in range(len(sealed))]
    for attempt in tries:
        with pytest.raises(aesgcm.BadTag):
            aesgcm.decrypt(*attempt)


@pytest.mark.parametrize("key, nonce", [(b"k" * 16, b"n" * 12), (b"k" * 32, b"n" * 11), (b"k" * 32, b""), (b"", b"n" * 12)])
def test_other_sizes_are_refused(key, nonce):
    for call in (aesgcm.encrypt, aesgcm.decrypt):
        with pytest.raises(ValueError):
            call(key, nonce, b"x" * 32, b"")


def test_the_two_key_makers_match_published_answers():
    # RFC 5869, test case 1 (its first 32 bytes)
    assert crypto._hkdf_sha256(b"\x0b" * 22, bytes(range(13)), bytes(range(0xF0, 0xFA))).hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf")
    # RFC 7914, section 12, third case (its first 32 bytes)
    assert crypto.recovery_wrapping_key("pleaseletmein", b"SodiumChloride", 16384, 8, 1).hex() == (
        "7023bdcb3afd7348461c06cd81fd38ebfda8fbba904f8e3ea9b543f6545da1f2")


def test_the_cost_numbers_all_count_and_a_full_memory_is_not_a_damaged_box(monkeypatch):
    keys = {crypto.recovery_wrapping_key("made up words", b"s" * 16, *cost)
            for cost in ((2**14, 8, 1), (2**14, 8, 2), (2**14, 4, 1), (2**15, 8, 1))}
    assert len(keys) == 4

    def full(*args, **kwargs):
        raise ValueError("[digital envelope routines] malloc failure")

    monkeypatch.setattr(crypto, "scrypt", full)
    with pytest.raises(MemoryError):
        crypto.recovery_wrapping_key("made up words", b"s" * 16, 2**14, 8, 1)


def test_text_is_not_taken_for_a_key():
    with pytest.raises(TypeError):
        aesgcm.encrypt("k" * 32, b"n" * 12, b"x", b"")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own encryption")
def test_every_key_is_handed_back_and_every_buffer_zeroed(monkeypatch):
    import ctypes

    real, zeroed, handles = aesgcm._dll, [], []

    class Watched:
        def __getattr__(self, name):
            def call(*args):
                handles.append(name)
                return getattr(real, name)(*args)
            return call

    def memset(buffer, value, size):
        assert value == 0 and size == ctypes.sizeof(buffer)
        zeroed.append(size)
        return real_memset(buffer, value, size)

    real_memset = ctypes.memset
    monkeypatch.setattr(aesgcm, "_dll", Watched())
    monkeypatch.setattr(ctypes, "memset", memset)
    key, nonce = b"k" * 32, b"n" * 12
    sealed = aesgcm.encrypt(key, nonce, b"FAKE" * 10, b"")
    aesgcm.decrypt(key, nonce, sealed, b"")
    with pytest.raises(aesgcm.BadTag):
        aesgcm.decrypt(key, nonce, sealed, b"other")
    assert handles.count("BCryptGenerateSymmetricKey") == handles.count("BCryptDestroyKey") == 3
    assert zeroed == [32, 40, 40] * 3  # the key, what went in, what came out
