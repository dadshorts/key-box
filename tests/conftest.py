from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import make_platform  # noqa: E402
from stub_service import Stub  # noqa: E402

from keybox import build  # noqa: E402
from keybox.cli import main  # noqa: E402
from keybox.core import crypto  # noqa: E402


class _NoRealHello:
    """No test may reach the real Windows Hello on this PC. The module with the
    Hello calls can't be loaded here; a test's stand-in goes into sys.modules,
    where Python looks first."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        if name == "keybox.platform.windows.winrt_hello":
            raise ModuleNotFoundError("tests never load the real Windows Hello", name=name)
        return None


sys.meta_path.insert(0, _NoRealHello)

PASSPHRASE = "correct horse battery staple FAKE"
FAKE_KEY = "sk-test-FAKE-0123456789abcdefghijklmnop"
FAKE_URL = "postgres://app:p4ss-FAKE-w0rd@db.example.test:5432/app?sslmode=require"


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch):
    """Tests start without the code-loading variables keybox strips from a run
    (this container sets NODE_OPTIONS and friends), so windows show no extra note."""
    from keybox.core import runner

    for name in list(os.environ):
        if runner.loads_code(name):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def away_from_the_repo(monkeypatch, tmp_path_factory):
    """Each test starts in an empty folder of its own that is no project (a shared
    one, see keyflows._project): a key added from a project writes a pointer line
    to that project's .env (1.3, amendment 2), and the repo itself is a project."""
    folder = tmp_path_factory.mktemp("cwd") / "Downloads"
    folder.mkdir()
    monkeypatch.chdir(folder)


@pytest.fixture(autouse=True)
def stub_only(monkeypatch):
    """No network but the local stub (BUILD-PLAN rules): a key test that would
    reach a real service gets no answer, as if offline. And the old-key watch
    after a replace never starts its own process here: it runs in-process,
    on the fakes."""
    local_only(monkeypatch.setattr)


def local_only(setattr_):
    import socket

    from keybox import keyflows

    real = socket.create_connection

    def connect(address, *args, **kwargs):
        if address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise OSError("tests reach no network but the local stub")
        return real(address, *args, **kwargs)

    setattr_(socket, "create_connection", connect)
    setattr_(keyflows, "_start_watcher", lambda plat, payload: False)
    setattr_(keyflows, "_own_process", lambda what, payload: False)


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    """Keep the suite quick. One test in test_crypto uses the real cost."""
    monkeypatch.setattr(crypto, "SCRYPT_N", 2**14)


@pytest.fixture
def plat(tmp_path):
    plat = make_platform(tmp_path)
    plat.ui.words_default = "own"  # so PASSPHRASE is the recovery phrase
    return plat


class Box:
    """A ready vault plus shortcuts for driving the CLI in-process."""

    def __init__(self, plat, capsys):
        self.plat = plat
        self.capsys = capsys

    @property
    def dir(self) -> Path:
        return self.plat.data_dir

    def cli(self, *argv: str) -> tuple[int, str, str]:
        self.capsys.readouterr()
        code = main(list(argv), self.plat)
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def add(self, name: str, value: str, *flags: str) -> None:
        self.plat.ui.secrets.append(value)
        code, _, err = self.cli("add", name, *flags)
        assert code == 0, err

    def files_text(self) -> str:
        """Everything Key Box has written to its folder, as text."""
        chunks = []
        for path in sorted(self.dir.rglob("*")):
            if path.is_file():
                chunks.append(path.read_bytes().decode("utf-8", "replace"))
        return "\n".join(chunks)


@pytest.fixture
def box(plat, capsys):
    plat.ui.secrets.append(PASSPHRASE)
    assert main(["setup"], plat) == 0
    plat.ui.notices.clear()  # "Key Box is ready" is not what tests count
    plat.ui.offers.clear()
    return Box(plat, capsys)


@pytest.fixture
def stub():
    """The local stand-in service, with FAKE_KEY on its list of working keys."""
    service = Stub(keys=(FAKE_KEY,)).start()
    yield service
    service.stop()


@pytest.fixture
def test_build(monkeypatch, stub):
    """A test build (keybox.build): the six services go to the stub instead."""
    monkeypatch.setattr(build, "TEST_BUILD", True)
    monkeypatch.setattr(build, "STUB_BASE", stub.base)
    return stub
