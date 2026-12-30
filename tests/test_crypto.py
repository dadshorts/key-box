import json

import pytest

from keybox.core import crypto


def test_value_round_trip():
    key = crypto.new_data_key()
    blob = crypto.encrypt_value(key, "vault1", "OPENAI_API_KEY", "sk-test-FAKE-value")
    assert crypto.decrypt_value(key, "vault1", "OPENAI_API_KEY", blob) == "sk-test-FAKE-value"
    assert "sk-test-FAKE-value" not in json.dumps(blob)


def test_fresh_nonce_every_time():
    key = crypto.new_data_key()
    blobs = [crypto.encrypt_value(key, "v", "A_B", "same value here") for _ in range(50)]
    assert len({b["nonce"] for b in blobs}) == 50
    assert len({b["ct"] for b in blobs}) == 50
    assert all(len(crypto.b64d(b["nonce"])) == 12 for b in blobs)


def test_name_is_bound_as_associated_data():
    key = crypto.new_data_key()
    blob = crypto.encrypt_value(key, "v", "OPENAI_API_KEY", "sk-test-FAKE-value")
    with pytest.raises(crypto.WrongKey):
        crypto.decrypt_value(key, "v", "OTHER_API_KEY", blob)  # moved to another name
    with pytest.raises(crypto.WrongKey):
        crypto.decrypt_value(key, "other-vault", "OPENAI_API_KEY", blob)  # moved to another box


def test_wrong_data_key_and_tampering_fail():
    key = crypto.new_data_key()
    blob = crypto.encrypt_value(key, "v", "A_B", "sk-test-FAKE-value")
    with pytest.raises(crypto.WrongKey):
        crypto.decrypt_value(crypto.new_data_key(), "v", "A_B", blob)
    raw = bytearray(crypto.b64d(blob["ct"]))
    raw[0] ^= 1
    with pytest.raises(crypto.WrongKey):
        crypto.decrypt_value(key, "v", "A_B", {**blob, "ct": crypto.b64e(bytes(raw))})


def test_data_key_is_256_bits_and_random():
    keys = {crypto.new_data_key() for _ in range(20)}
    assert len(keys) == 20 and all(len(k) == 32 for k in keys)


def test_hello_wrapping_key_is_deterministic_and_separated():
    sig = b"\x01" * 256
    salt = b"s" * 16
    a = crypto.hello_wrapping_key(sig, salt, "vault1")
    assert a == crypto.hello_wrapping_key(sig, salt, "vault1")
    assert len(a) == 32
    assert a != crypto.hello_wrapping_key(sig, b"t" * 16, "vault1")
    assert a != crypto.hello_wrapping_key(sig, salt, "vault2")
    assert a != crypto.hello_wrapping_key(b"\x02" * 256, salt, "vault1")


def test_wrap_and_unwrap():
    data_key = crypto.new_data_key()
    wrapping = crypto.hello_wrapping_key(b"sig" * 80, b"s" * 16, "v")
    blob = crypto.wrap_key(wrapping, data_key, crypto.hello_wrap_aad("v"))
    assert data_key.hex() not in json.dumps(blob) and crypto.b64e(data_key) not in json.dumps(blob)
    assert crypto.unwrap_key(wrapping, blob, crypto.hello_wrap_aad("v")) == data_key
    with pytest.raises(crypto.WrongKey):
        crypto.unwrap_key(wrapping, blob, crypto.recovery_wrap_aad("v"))  # wrong purpose
    with pytest.raises(crypto.WrongKey):
        crypto.unwrap_key(crypto.new_data_key(), blob, crypto.hello_wrap_aad("v"))


def test_recovery_key_with_real_scrypt_cost(monkeypatch):
    monkeypatch.undo()  # this one test pays for the production cost
    assert crypto.SCRYPT_N == 2**17
    salt = b"0" * 16
    a = crypto.recovery_wrapping_key("five random words go here", salt, crypto.SCRYPT_N, 8, 1)
    b = crypto.recovery_wrapping_key("five random words go here", salt, crypto.SCRYPT_N, 8, 1)
    c = crypto.recovery_wrapping_key("five random words go herf", salt, crypto.SCRYPT_N, 8, 1)
    assert a == b and a != c and len(a) == 32


def test_passphrase_is_normalised():
    salt = b"0" * 16
    a = crypto.recovery_wrapping_key("café passphrase", salt, 2**14, 8, 1)
    b = crypto.recovery_wrapping_key("  café passphrase\n", salt, 2**14, 8, 1)
    assert a == b


@pytest.mark.parametrize("n, r, p", [(2**10, 8, 1), (2**21, 8, 1), (2**14 + 1, 8, 1), (2**14, 0, 1), (2**14, 8, 99)])
def test_unreasonable_scrypt_parameters_are_refused(n, r, p):
    with pytest.raises(ValueError):
        crypto.recovery_wrapping_key("whatever passphrase", b"0" * 16, n, r, p)
