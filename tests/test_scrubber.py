import base64
import json
import random
import re
import urllib.parse

import pytest

from keybox.core.scrubber import MASK, Scrubber, StreamScrubber, variants

KEY = "sk-test-FAKE-0123456789abcdef"
URL = "postgres://app:p4ss-FAKE-w0rd@db.example.test:5432/app?x=1&y=2"


def test_literal_value_is_masked():
    assert Scrubber([KEY]).scrub(f"token={KEY}!\n".encode()) == b"token=****!\n"


def test_url_encoded_and_base64_forms_are_masked():
    s = Scrubber([URL])
    for form in (
        urllib.parse.quote(URL, safe=""),
        urllib.parse.quote_plus(URL),
        base64.b64encode(URL.encode()).decode(),
        base64.urlsafe_b64encode(URL.encode()).decode().rstrip("="),
        json.dumps(URL)[1:-1],
    ):
        out = s.scrub(f"<{form}>".encode())
        assert out == b"<****>", form


def test_lowercase_percent_escapes_are_masked():
    quoted = urllib.parse.quote(URL, safe="")
    lowered = re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quoted)
    assert "%3a" in lowered and "FAKE" in lowered
    assert Scrubber([URL]).scrub(lowered.encode()) == MASK


@pytest.mark.parametrize("short", ["true", "1234567", "a", ""])
def test_values_under_8_characters_are_not_scrubbed(short):
    assert variants(short) == set()
    text = f"is it {short}? {short}\n".encode()
    assert Scrubber([short]).scrub(text) == text


def test_exactly_8_characters_is_scrubbed():
    assert Scrubber(["12345678"]).scrub(b"x 12345678 y") == b"x **** y"


def test_longest_form_wins_when_secrets_overlap():
    out = Scrubber(["abcdefgh", "abcdefgh-and-more"]).scrub(b"[abcdefgh-and-more] [abcdefgh]")
    assert out == b"[****] [****]"


def test_each_line_of_a_multi_line_secret_is_masked():
    pem = "-----BEGIN FAKE KEY-----\nMIIFAKEFAKEFAKEFAKE0123\nQUJDREVGR0hJSktMTU5PUA\n-----END FAKE KEY-----"
    s = Scrubber([pem])
    assert s.scrub(b"line: MIIFAKEFAKEFAKEFAKE0123\n") == b"line: ****\n"
    assert b"MIIFAKE" not in s.scrub(pem.encode())


def test_no_secrets_passes_everything_through():
    s = StreamScrubber(Scrubber([]))
    assert s.feed(b"hello\nworld") + s.flush() == b"hello\nworld"


def test_stream_catches_a_secret_split_across_reads():
    s = StreamScrubber(Scrubber([KEY]))
    half = len(KEY) // 2
    out = s.feed(f"a {KEY[:half]}".encode()) + s.feed(f"{KEY[half:]} b\n".encode()) + s.flush()
    assert out == b"a **** b\n"


def test_stream_releases_complete_lines_immediately():
    s = StreamScrubber(Scrubber([KEY]))
    assert s.feed(b"first line\nsecond ") == b"first line\n"
    assert s.feed(b"line\r") == b"second line\r"  # \r counts, so progress bars keep moving
    assert s.flush() == b""


def test_stream_with_random_chunking_never_leaks():
    rng = random.Random(1234)
    secrets = [KEY, URL, "another-FAKE-secret-value"]
    text = b"".join(
        f"line {i}: {rng.choice(secrets)} and {base64.b64encode(rng.choice(secrets).encode()).decode()}\n".encode()
        for i in range(200)
    )
    for _ in range(25):
        s = StreamScrubber(Scrubber(secrets))
        out, pos = b"", 0
        while pos < len(text):
            step = rng.randint(1, 40)
            out += s.feed(text[pos : pos + step])
            pos += step
        out += s.flush()
        for secret in secrets:
            assert secret.encode() not in out
            assert base64.b64encode(secret.encode()) not in out
        assert out.count(b"\n") == 200


def test_huge_line_without_newline_is_still_scrubbed_at_the_cut():
    s = StreamScrubber(Scrubber([KEY]))
    filler = b"x" * (64 * 1024 - 10)
    out = s.feed(filler + KEY[:12].encode())  # the secret straddles the 64 KB mark
    out += s.feed(KEY[12:].encode() + b" tail")
    out += s.flush()
    assert KEY.encode() not in out and out.endswith(b"**** tail")
    assert len(out) == len(filler) + len(b"**** tail")


def test_binary_output_survives():
    blob = bytes(range(256)) * 4
    s = StreamScrubber(Scrubber([KEY]))
    assert s.feed(blob) + s.flush() == blob


def test_utf16_output_is_masked_and_stays_valid_utf16():
    text = f"key is {KEY} ok\r\n".encode("utf-16-le")
    out = Scrubber([KEY]).scrub(text)
    assert out.decode("utf-16-le") == "key is **** ok\r\n"
    s = StreamScrubber(Scrubber([KEY]))
    streamed = s.feed(text[:21]) + s.feed(text[21:]) + s.flush()
    assert KEY.encode("utf-16-le") not in streamed and streamed.decode("utf-16-le") == "key is **** ok\r\n"
