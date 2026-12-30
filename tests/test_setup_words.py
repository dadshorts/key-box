"""Recovery words and own phrase (1.3 setup; decision 2; SEC-07, su-k3, su-k4)."""

from __future__ import annotations

import base64
import builtins
import hashlib
import io
import json
import os
import pickle
import re
import secrets
import urllib.parse
from pathlib import Path

import pytest

from keybox.core import audit, words

ROOT = Path(__file__).resolve().parents[1]
# sha256 of the 7,776 words joined by "\n", as shipped on 18 Dec 2026.
# "It never goes online and the list never changes" (decision 2).
WORDS_SHA256 = "abae49761b88f3f1ba31ef944bea1f61b795a3cd7e1cfb7d276ed45bf77967ba"


def _forms(value: str) -> list[bytes]:
    """The five forms the eval suite scans for (EVALS.md, transcript scan)."""
    return [
        value.encode("utf-8"),
        urllib.parse.quote(value).encode("ascii"),
        json.dumps(value)[1:-1].encode("utf-8"),
        value.encode("utf-16-le"),
        base64.b64encode(value.encode("utf-8")),
    ]


def test_list_is_the_built_in_7776_words_and_unchanged():
    listed = words.word_list()
    assert len(listed) == 7776 == len(set(listed))
    assert listed[0] == "abacus" and listed[-1] == "zoom"
    digest = hashlib.sha256("\n".join(listed).encode("utf-8")).hexdigest()
    assert digest == WORDS_SHA256


def test_list_ships_in_the_package_with_its_attribution():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    # data/*.json joined it for the brand's tokens.json (BRAND.md, decided 18 Dec 2026 ET)
    assert re.search(r'^keybox = \[[^\]]*"data/\*\.txt"', pyproject, re.M)
    notice = (ROOT / "src" / "keybox" / "data" / "NOTICE.txt").read_text(encoding="utf-8")
    assert "EFF" in notice and "CC BY 3.0 US" in notice


def test_pick_draws_six_words_from_the_list_with_secrets(monkeypatch):
    calls = []
    real_choice = secrets.choice

    def spy(seq):
        calls.append(len(seq))
        return real_choice(seq)

    monkeypatch.setattr(secrets, "choice", spy)
    picked = words.pick().reveal()
    assert len(picked) == 6
    assert set(picked) <= set(words.word_list())
    assert calls == [7776] * 6


def test_two_picks_differ():
    assert words.pick().reveal() != words.pick().reveal()


def test_words_are_hidden_from_str_repr_format_json_and_pickle(tmp_path):
    picked = words.pick()
    shown = [str(picked), repr(picked), f"{picked}", "%s" % picked]
    for text in shown:
        for word in picked.reveal():
            assert word not in text
    with pytest.raises(TypeError):
        json.dumps({"words": picked})
    with pytest.raises(TypeError):
        pickle.dumps(picked)

    # A slip that logs the object still writes nothing readable.
    log, lock = tmp_path / "audit.log", tmp_path / "audit.lock"
    audit.append(log, lock, action="setup", result="allowed", command=str(picked), folder=f"{picked}")
    data = log.read_bytes()
    for word in picked.reveal():
        for form in _forms(word):
            assert form not in data


def test_picker_and_check_write_no_file(tmp_path, monkeypatch):
    """Words never on disk: picking, showing and checking back open no file for
    writing anywhere. Then every file under the test folder (with an audit
    line for the setup) is scanned for every word in five forms."""
    words.word_list()  # load the list first; reading it is allowed
    writes = []
    real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

    def spy_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            writes.append(str(file))
        return real_open(file, mode, *args, **kwargs)

    def spy_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
            writes.append(str(path))
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(os, "open", spy_os_open)
    picked = words.pick()
    typed = " ".join(picked.reveal()).upper()
    assert words.check_back(picked, typed)
    assert not words.check_back(picked, "wrong " * 6)
    phrase = picked.phrase()
    monkeypatch.setattr(builtins, "open", real_open)
    monkeypatch.setattr(io, "open", real_io_open)
    monkeypatch.setattr(os, "open", real_os_open)
    assert writes == []

    audit.append(tmp_path / "audit.log", tmp_path / "audit.lock", action="setup", result="allowed")
    for path in tmp_path.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            for word in phrase.split():
                for form in _forms(word):
                    assert form not in data, (path, word)


def test_module_never_touches_clipboard_log_or_print():
    source = (ROOT / "src" / "keybox" / "core" / "words.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    body = code.split('"""', 2)[2]  # skip the module docstring
    for banned in ("clipboard", "print(", "logging", "audit", "write", "ctypes", "subprocess"):
        assert banned not in body, banned


def test_check_back_needs_all_six_in_order():
    picked = words.RecoveryWords(("abacus", "drop-down", "zoom", "felt-tip", "yo-yo", "t-shirt"))
    assert words.check_back(picked, "abacus drop-down zoom felt-tip yo-yo t-shirt")
    assert words.check_back(picked, "  Abacus,  DROP-DOWN zoom\tfelt-tip yo-yo T-shirt \n")
    assert not words.check_back(picked, "abacus drop-down zoom felt-tip yo-yo")  # five
    assert not words.check_back(picked, "drop-down abacus zoom felt-tip yo-yo t-shirt")  # order
    assert not words.check_back(picked, "abacus drop down zoom felt-tip yo-yo t-shirt")  # split word
    assert not words.check_back(picked, "abacus drop-down zoom felt-tip yo-yo t-shirts")  # typo
    assert not words.check_back(picked, "")


def test_canonical_matches_the_phrase_used_for_the_recovery_wrap():
    picked = words.RecoveryWords(("abacus", "drop-down", "zoom", "felt-tip", "yo-yo", "t-shirt"))
    assert words.canonical("ABACUS, drop-down zoom felt-tip  yo-yo t-shirt") == picked.phrase()


@pytest.mark.parametrize(
    "first, second, ok",
    [
        ("twelve chars", "twelve chars", True),  # exactly 12
        ("eleven char", "eleven char", False),  # 11
        ("   eleven char   ", "   eleven char   ", False),  # spaces at the ends don't count
        ("a long own phrase", "a long own phrase.", False),  # mismatch
        ("a long own phrase", "  a long own phrase ", True),  # same after trimming
    ],
)
def test_own_phrase_twelve_or_more_typed_twice(first, second, ok):
    problem = words.own_phrase_problem(first, second)
    assert (problem is None) is ok
    if not ok:
        assert "\n" not in problem
