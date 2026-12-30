"""All cryptography (SPEC 3.1): AES from `aesgcm.py`, scrypt and HMAC from Python itself.

Layout:

* A random 256-bit data key encrypts every value on its own with AES-256-GCM
  (fresh 96-bit nonce per encryption; the vault id and entry name are the
  associated data, so a ciphertext cannot be moved to another name or box).
* The data key is never stored in the clear. It is stored wrapped (AES-256-GCM)
  under two independent wrapping keys:
    - Hello wrap:    HKDF-SHA256 over a Windows Hello signature of a fixed
                     per-vault challenge.
    - Recovery wrap: scrypt over the recovery passphrase.
"""

from __future__ import annotations

import ctypes
import sys
import base64
import hmac
import os
import unicodedata
from hashlib import scrypt  # here, so a refused OpenSSL says so at the start (__main__.py)

from keybox.core import aesgcm

KEY_LEN = 32
NONCE_LEN = 12
SALT_LEN = 16
CHALLENGE_LEN = 32

# scrypt cost for the recovery wrap: about 128 MB and a fraction of a second.
# (OWASP's suggested scrypt floor is N=2**17, r=8, p=1.)
SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
_SCRYPT_N_MAX = 2**20  # refuse absurd costs read from a tampered file

MIN_PASSPHRASE_LEN = 12

_ENTRY_AAD = b"keybox/v1/entry"
_HELLO_INFO = b"keybox/v1/wrap/hello"
_RECOVERY_AAD = b"keybox/v1/wrap/recovery"


class WrongKey(Exception):
    """A wrapping key or data key did not authenticate the ciphertext."""


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def random_bytes(n: int) -> bytes:
    return os.urandom(n)


def new_data_key() -> bytes:
    return os.urandom(KEY_LEN)


# --- values -----------------------------------------------------------------


def _entry_aad(vault_id: str, name: str) -> bytes:
    return b"|".join([_ENTRY_AAD, vault_id.encode("utf-8"), name.encode("utf-8")])


def encrypt_blob(data_key: bytes, aad: bytes, data: bytes) -> dict[str, str]:
    nonce = os.urandom(NONCE_LEN)  # fresh for every encryption
    return {"nonce": b64e(nonce), "ct": b64e(aesgcm.encrypt(data_key, nonce, data, aad))}


def decrypt_blob(data_key: bytes | bytearray, aad: bytes, blob: dict[str, str]) -> bytes:
    try:
        return aesgcm.decrypt(data_key, b64d(blob["nonce"]), b64d(blob["ct"]), aad)
    except aesgcm.BadTag as exc:
        raise WrongKey("blob") from exc


def encrypt_value(data_key: bytes, vault_id: str, name: str, value: str) -> dict[str, str]:
    return encrypt_blob(data_key, _entry_aad(vault_id, name), value.encode("utf-8"))


def decrypt_value(data_key: bytes | bytearray, vault_id: str, name: str, blob: dict[str, str]) -> str:
    return decrypt_blob(data_key, _entry_aad(vault_id, name), blob).decode("utf-8")


def backup_aad(vault_id: str, original_path: str) -> bytes:
    return b"|".join(
        [b"keybox/v1/migrate-backup", vault_id.encode("utf-8"), original_path.encode("utf-8")]
    )


# --- memory hygiene (best effort) -------------------------------------------


def wipe(*buffers: object) -> None:
    """Overwrite key material with zeros, as far as Python allows.

    A bytearray is zeroed in place. A bytes object cannot be changed by Python
    code, so on CPython its buffer is zeroed directly; anywhere else it is
    left to the garbage collector. Only ever call this on a buffer that holds
    a secret and is about to be dropped. It cannot reach copies made inside
    Windows, OpenSSL or the interpreter (SECURITY.md says so).
    """
    for buffer in buffers:
        if isinstance(buffer, bytearray):
            for i in range(len(buffer)):
                buffer[i] = 0
        elif isinstance(buffer, bytes) and len(buffer) > 1 and sys.implementation.name == "cpython":
            try:
                ctypes.memset(id(buffer) + bytes.__basicsize__ - 1, 0, len(buffer))
            except Exception:
                pass


def held(secret: bytes | bytearray) -> bytearray:
    """Move key material into a bytearray that can be zeroed later; wipe the original."""
    copy = bytearray(secret)
    wipe(secret)
    return copy


# --- wrapping the data key --------------------------------------------------


def hello_wrapping_key(signature: bytes | bytearray, salt: bytes, vault_id: str) -> bytes:
    """Deterministic Hello signature -> HKDF-SHA256 -> 256-bit wrapping key."""
    return _hkdf_sha256(signature, salt, _HELLO_INFO + b"|" + vault_id.encode("utf-8"))


def _hkdf_sha256(secret: bytes | bytearray, salt: bytes, info: bytes) -> bytes:
    """RFC 5869 for 32 bytes, which is one SHA-256 block: extract, then expand once."""
    middle = hmac.digest(salt, secret, "sha256")
    try:
        return hmac.digest(middle, info + b"\x01", "sha256")
    finally:
        wipe(middle)


def normalize_passphrase(passphrase: str) -> str:
    return unicodedata.normalize("NFKC", passphrase).strip()


def recovery_wrapping_key(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if n < 2**14 or n > _SCRYPT_N_MAX or n & (n - 1) or not 1 <= r <= 16 or not 1 <= p <= 4:
        raise ValueError("unreasonable scrypt parameters")
    try:
        return scrypt(  # maxmem: the most Python takes, well above the 128 MB this needs
            normalize_passphrase(passphrase).encode("utf-8"),
            salt=salt, n=n, r=r, p=p, dklen=KEY_LEN, maxmem=2**31 - 1,
        )
    except ValueError as exc:  # the costs were fine, so it's memory: not a damaged box
        raise MemoryError("not enough free memory; close some programs and try again") from exc


def wrap_key(wrapping_key: bytes, data_key: bytes, aad: bytes) -> dict[str, str]:
    nonce = os.urandom(NONCE_LEN)
    return {
        "nonce": b64e(nonce),
        "wrapped": b64e(aesgcm.encrypt(wrapping_key, nonce, data_key, aad)),
    }


def unwrap_key(wrapping_key: bytes, blob: dict[str, str], aad: bytes) -> bytes:
    try:
        return aesgcm.decrypt(wrapping_key, b64d(blob["nonce"]), b64d(blob["wrapped"]), aad)
    except aesgcm.BadTag as exc:
        raise WrongKey("wrap") from exc


def hello_wrap_aad(vault_id: str) -> bytes:
    return _HELLO_INFO + b"|" + vault_id.encode("utf-8")


def recovery_wrap_aad(vault_id: str) -> bytes:
    return _RECOVERY_AAD + b"|" + vault_id.encode("utf-8")
