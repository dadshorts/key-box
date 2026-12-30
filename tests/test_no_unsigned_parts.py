"""Smart App Control must not be able to lock anyone out of their keys (29 Dec 2026).

On Windows, Key Box loads nothing that isn't Windows' or Python's own, and it
opens the boxes that older versions made with the `cryptography` package.
`old_boxes.json` holds two of those, made by the untouched code of 1.2.1 and of
1.3.0 before the change, with made-up keys, made-up words and a stand-in for Hello.
"""

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

from keybox.core import crypto
from keybox.core.vault import Vault, data_key_from_passphrase, data_key_from_signature

OLD = json.loads((Path(__file__).parent / "old_boxes.json").read_text(encoding="utf-8"))
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="about Windows")


@pytest.fixture(params=sorted(OLD["boxes"]))
def old_box(request, plat):
    made = OLD["boxes"][request.param]
    plat.data_dir.mkdir(parents=True)
    for name, content in made["files"].items():
        (plat.data_dir / name).write_text(json.dumps(content), encoding="utf-8")
    plat.hello.store.write_text(json.dumps(made["fake-tpm.json"]))
    return plat


def hello_key(plat):
    sealed = Vault(plat.data_dir).load_sealed()
    signature = plat.hello.sign(sealed.hello["credential"], crypto.b64d(sealed.hello["challenge"]), None)
    return data_key_from_signature(sealed, signature)


def test_old_boxes_open_with_hello_and_with_the_recovery_words(old_box):
    vault = Vault(old_box.data_dir)
    by_hello, by_words = hello_key(old_box), data_key_from_passphrase(vault.load_sealed(), OLD["words"])
    assert by_hello == by_words
    assert vault.decrypt(by_words, list(OLD["keys"])) == OLD["keys"]
    with pytest.raises(crypto.WrongKey):
        data_key_from_passphrase(vault.load_sealed(), OLD["words"] + "x")


def test_an_old_box_in_use_can_still_be_read_by_the_old_library(old_box, capsys):
    """Going back to an older Key Box after this one has written to the box."""
    aead = pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead", exc_type=ImportError)
    from keybox.cli import main

    old_box.ui.secrets.append("made-up-FAKE-value-0123456789")
    assert main(["add", "ACME_TOKEN"], old_box) == 0, capsys.readouterr().err
    data_key, sealed = hello_key(old_box), Vault(old_box.data_dir).load_sealed()
    read = {}
    for name, blob in sealed.entries.items():
        label = f"keybox/v1/entry|{sealed.vault_id}|{name}".encode()
        read[name] = aead.AESGCM(data_key).decrypt(
            base64.b64decode(blob["nonce"]), base64.b64decode(blob["ct"]), label).decode()
    assert read == {**OLD["keys"], "ACME_TOKEN": "made-up-FAKE-value-0123456789"}


@windows_only
def test_nothing_is_loaded_that_is_not_windows_or_pythons_own():
    """Every module of Key Box, then the calls that use a library, in a fresh process."""
    code = """if True:
        import importlib, pkgutil, sys
        import keybox
        for module in pkgutil.walk_packages(keybox.__path__, "keybox."):
            if module.name != "keybox.__main__":
                importlib.import_module(module.name)
        import tkinter
        from keybox.core import crypto
        from keybox.platform.windows import dpapi, proctree
        key = crypto.recovery_wrapping_key("made up words here", b"s" * 16, 2**14, 8, 1)
        assert crypto.decrypt_value(key, "v", "A", crypto.encrypt_value(key, "v", "A", "FAKE")) == "FAKE"
        assert dpapi.unseal(dpapi.seal(b"FAKE")) == b"FAKE" and proctree.Processes().ancestors()
        import ctypes
        from ctypes import wintypes
        found, size = (wintypes.HMODULE * 4096)(), wintypes.DWORD()
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.K32EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        assert kernel.K32EnumProcessModules(kernel.GetCurrentProcess(), found, ctypes.sizeof(found), ctypes.byref(size))
        for module in found[: size.value // ctypes.sizeof(wintypes.HMODULE)]:
            path = ctypes.create_unicode_buffer(1024)
            kernel.GetModuleFileNameW(module, path, 1024)
            print(path.value)
        third = {"cryptography", "cffi", "_cffi_backend", "psutil", "winrt"} & {m.split(".")[0] for m in sys.modules}
        assert not third, third
    """
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    files = done.stdout.splitlines()
    assert any(f.lower().endswith("_tkinter.pyd") for f in files) and any("bcrypt.dll" in f.lower() for f in files)
    assert [f for f in files if "site-packages" in f.lower()] == []


def test_a_refused_part_of_python_is_explained_and_the_keys_are_named_intact():
    code = """if True:
        import runpy, sys
        class Refuse:
            def find_spec(name, path=None, target=None):
                if name == "_hashlib" or name == "_ctypes":
                    raise ImportError("DLL load failed while importing " + name +
                                      ": An Application Control policy has blocked this file.")
        sys.meta_path.insert(0, Refuse)
        sys.argv = ["keybox", "list"]
        runpy.run_module("keybox", run_name="__main__")
    """
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 1 and done.stdout == ""
    line = done.stderr
    assert line.count("\n") == 1 and line.startswith("keybox: ") and " Next: " in line
    assert "Your keys are still in the box" in line and "python.org" in line and "Application Control" in line


@windows_only
def test_the_process_tree_is_the_one_psutil_sees():
    pytest.importorskip("psutil", exc_type=ImportError)
    from keybox.platform.windows import proctree

    assert proctree._from_windows() == proctree._from_psutil() != []


@windows_only
def test_a_reused_process_number_is_not_a_parent(monkeypatch):
    from keybox.platform.windows import proctree

    real, asked = proctree._look, []

    def newer(kernel, pid):
        asked.append(pid)
        born, line = real(kernel, pid)
        return (born if len(asked) == 1 else 2**63), line  # every "parent" started after us

    assert proctree._LIMITED == 0x1000  # more than this, and programs run as administrator go unread
    monkeypatch.setattr(proctree, "_look", newer)
    assert proctree._from_windows() == [] and len(asked) == 2


def test_the_installer_makes_a_refused_python_folder_again():
    """Running it again is the advice when a part of Python is refused, so it must not keep that Python."""
    script = (Path(__file__).parent.parent / "install.ps1").read_text(encoding="utf-8")
    assert '"import pip, ctypes, ssl; from hashlib import scrypt"' in script and '"; import tkinter"' in script
