"""AES-256-GCM from a library this system already trusts. No cipher is written here.

On Windows it is Windows' own (CNG, bcrypt.dll), called through ctypes. The
`cryptography` package does the same sum, but its library is unsigned, and Smart
App Control can refuse an unsigned library from one day to the next: then no box
opens, not even with the recovery words. Everywhere else it is `cryptography`.

Both give the same bytes for the same input, so a box made with one opens with
the other. tests/test_aesgcm.py holds them to that, and to published answers.
"""

from __future__ import annotations

import sys

KEY_LEN = 32
NONCE_LEN = 12
TAG_LEN = 16


class BadTag(Exception):
    """Wrong key, or the text, its label or its nonce was changed."""


def _check_sizes(key: bytes | bytearray, nonce: bytes) -> None:
    if not isinstance(key, (bytes, bytearray)):
        raise TypeError("the key must be bytes")
    if len(key) != KEY_LEN or len(nonce) != NONCE_LEN:
        raise ValueError("AES-256-GCM takes a 32-byte key and a 12-byte nonce")


if sys.platform == "win32":
    import ctypes
    from ctypes import c_uint32, c_uint64, c_void_p
    from typing import Any

    _AES_GCM = c_void_p(0x1E1)  # BCRYPT_AES_GCM_ALG_HANDLE, Windows 10 and newer
    _TAG_MISMATCH = 0xC000A002  # STATUS_AUTH_TAG_MISMATCH

    class _AuthInfo(ctypes.Structure):  # BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO
        _fields_ = [("cbSize", c_uint32), ("dwInfoVersion", c_uint32),
                    ("pbNonce", c_void_p), ("cbNonce", c_uint32),
                    ("pbAuthData", c_void_p), ("cbAuthData", c_uint32),
                    ("pbTag", c_void_p), ("cbTag", c_uint32),
                    ("pbMacContext", c_void_p), ("cbMacContext", c_uint32),
                    ("cbAAD", c_uint32), ("cbData", c_uint64), ("dwFlags", c_uint32)]

    _dll = ctypes.WinDLL("bcrypt.dll", winmode=0x800)  # System32 only
    _crypt_args = [c_void_p, c_void_p, c_uint32, c_void_p, c_void_p, c_uint32,
                   c_void_p, c_uint32, c_void_p, c_uint32]
    for _name, _args in (
        ("BCryptGenerateSymmetricKey", [c_void_p, c_void_p, c_void_p, c_uint32, c_void_p, c_uint32, c_uint32]),
        ("BCryptEncrypt", _crypt_args),
        ("BCryptDecrypt", _crypt_args),
        ("BCryptDestroyKey", [c_void_p]),
    ):
        getattr(_dll, _name).argtypes = _args
        getattr(_dll, _name).restype = c_uint32  # NTSTATUS: 0 is the only success here

    def _buffer(data: bytes | bytearray) -> Any:
        return (ctypes.c_char * max(len(data), 1)).from_buffer_copy(bytes(data) or b"\0")

    def _crypt(name: str, key: bytes | bytearray, nonce: bytes, data: bytes, aad: bytes, tag: Any) -> bytes:
        """One whole message. `tag` is read when decrypting and filled when encrypting."""
        secret, given, out = (ctypes.c_char * KEY_LEN)(), _buffer(data), _buffer(bytes(len(data)))
        handle, done = c_void_p(), c_uint32()
        try:
            ctypes.memmove(secret, (ctypes.c_char * KEY_LEN).from_buffer(key)
                           if isinstance(key, bytearray) else key, KEY_LEN)
            status = _dll.BCryptGenerateSymmetricKey(
                _AES_GCM, ctypes.byref(handle), None, 0, secret, KEY_LEN, 0)
            if status == 0:
                iv, label = _buffer(nonce), _buffer(aad)
                info = _AuthInfo(cbSize=ctypes.sizeof(_AuthInfo), dwInfoVersion=1,
                                 pbNonce=ctypes.addressof(iv), cbNonce=len(nonce),
                                 pbAuthData=ctypes.addressof(label), cbAuthData=len(aad),
                                 pbTag=ctypes.addressof(tag), cbTag=TAG_LEN)
                status = getattr(_dll, name)(handle, given, len(data), ctypes.byref(info), None, 0,
                                             out, len(data), ctypes.byref(done), 0)
            if status == _TAG_MISMATCH:
                raise BadTag
            if status != 0 or done.value != len(data):
                raise OSError(f"Windows' encryption failed ({name}, 0x{status:08X})")
            return ctypes.string_at(out, len(data))
        finally:
            if handle:
                _dll.BCryptDestroyKey(handle)
            for used in (secret, given, out):  # these held the key or the plain value
                ctypes.memset(used, 0, ctypes.sizeof(used))

    def encrypt(key: bytes | bytearray, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        """The encrypted text with its 16-byte tag at the end."""
        _check_sizes(key, nonce)
        tag = (ctypes.c_char * TAG_LEN)()
        return _crypt("BCryptEncrypt", key, nonce, data, aad, tag) + tag.raw

    def decrypt(key: bytes | bytearray, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        _check_sizes(key, nonce)
        if len(data) < TAG_LEN:
            raise BadTag
        return _crypt("BCryptDecrypt", key, nonce, data[:-TAG_LEN], aad, _buffer(data[-TAG_LEN:]))

else:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    def encrypt(key: bytes | bytearray, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        """The encrypted text with its 16-byte tag at the end."""
        _check_sizes(key, nonce)
        return AESGCM(key).encrypt(nonce, data, aad)

    def decrypt(key: bytes | bytearray, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        _check_sizes(key, nonce)
        try:
            return AESGCM(key).decrypt(nonce, data, aad)
        except InvalidTag as exc:
            raise BadTag from exc
