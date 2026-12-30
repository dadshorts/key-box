"""Testing a key online, against the local stub only (chunk 1 of 1.3).

EVALS WORK-05 (works / dead / not tested), WORK-12 and T13 (the unknown
service's one request, and every trick to send the key elsewhere), SEC-06 and
gap 13 (a release has no way to reach the stub). No test here reaches a real
service: built-in addresses are only ever sent to the stub, or to a recorder
that replaces the network.
"""

from __future__ import annotations

import ast
import http.client
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY
from stub_service import Stub

from keybox import build, errors
from keybox.core import online, services

SRC = Path(__file__).resolve().parent.parent / "src" / "keybox"
DEAD_KEY = "sk-test-FAKE-dead-9876543210zyxwvutsrq"
SIX = ["anthropic", "openai", "gemini", "deepseek", "openrouter", "xai"]


@pytest.fixture
def second():
    """Another stub: the place a trick tries to send the key to instead."""
    service = Stub(keys=(FAKE_KEY,)).start()
    yield service
    service.stop()


def header_test(address: str, **extra: str) -> dict[str, str]:
    return {"address": address, "key_in": "header", "name": "Authorization", "prefix": "Bearer ", **extra}


# ------------------------------------------------------------ the six services


def test_six_built_in_services_each_with_a_check_address_and_a_key_page():
    assert [s.id for s in services.SERVICES] == SIX
    for service in services.SERVICES:
        address = online.check_address(service.check_url)  # a release accepts every one
        assert address.scheme == "https" and address.port is None
        assert online.check_address(service.key_page).scheme == "https"
        assert FAKE_KEY in service.headers(FAKE_KEY)[service.key_header]


def test_a_service_outside_the_six_has_no_built_in_test():
    with pytest.raises(errors.KeyboxError) as info:
        services.get("twilio")
    assert info.value.line() == (
        'keybox: no built-in key test for "twilio". Next: your AI can write a test for you to approve.')


# ------------------------------------------------- key test, six services, stub


@pytest.mark.parametrize("service_id", SIX)
def test_a_working_key_works_and_goes_once_to_its_own_service_address(test_build, service_id):
    service = services.get(service_id)
    assert online.check_key(service_id, FAKE_KEY) == online.WORKS
    assert len(test_build.seen) == 1
    seen = test_build.seen[0]
    assert seen.method == "GET"
    assert seen.path == "/" + service.check_url.split("/", 3)[3]
    assert seen.headers[service.key_header] == service.key_prefix + FAKE_KEY


def test_a_key_the_service_refuses_is_dead(test_build):
    assert online.check_key("openai", DEAD_KEY) == online.DEAD


def test_a_key_deleted_at_the_service_is_dead(test_build):
    conn = http.client.HTTPConnection("127.0.0.1", int(test_build.base.rsplit(":", 1)[1]))
    conn.request("POST", "/delete-key", headers={"Authorization": "Bearer " + FAKE_KEY})
    assert conn.getresponse().status == 200
    conn.close()
    assert online.check_key("openai", FAKE_KEY) == online.DEAD


@pytest.mark.parametrize("status, outcome", [
    (200, online.WORKS), (401, online.DEAD),
    (403, online.UNSURE), (400, online.UNSURE), (404, online.UNSURE),
    (429, online.NOT_TESTED), (408, online.NOT_TESTED), (500, online.NOT_TESTED), (503, online.NOT_TESTED),
    (301, online.NOT_TESTED), (302, online.NOT_TESTED), (307, online.NOT_TESTED),
])
def test_only_200_works_only_401_is_dead_and_a_403_is_not_sure(monkeypatch, status, outcome):
    """The owner, 21 Dec 2026: "I would rather be uncertain with a human verification
    step than have our app lie". OpenAI answers 403 to a limited key that
    works, Google to a Gemini key it has blocked: Key Box claims neither."""
    monkeypatch.setattr(online, "_send_once", lambda address, headers: status)
    assert online.check_key("openai", FAKE_KEY) == outcome


def test_geminis_bad_key_400_is_not_sure_while_unverified(monkeypatch):
    """services.py marks Gemini's bad-key answer unverified: a 400 must never
    read as dead (or works) until it is checked."""
    monkeypatch.setattr(online, "_send_once", lambda address, headers: 400)
    assert online.check_key("gemini", FAKE_KEY) == online.UNSURE


def test_a_service_that_cant_be_reached_means_not_tested(test_build):
    test_build.stop()
    assert online.check_key("openai", FAKE_KEY) == online.NOT_TESTED


def test_a_service_that_never_answers_means_not_tested(test_build, monkeypatch):
    monkeypatch.setattr(online, "TIMEOUT", 0.3)
    test_build.slow["/v1/models"] = 2
    assert online.check_key("openai", FAKE_KEY) == online.NOT_TESTED


def test_a_redirect_from_a_built_in_address_is_not_followed(test_build, second):
    test_build.redirects["/v1/models"] = (302, second.base + "/v1/models")
    assert online.check_key("openai", FAKE_KEY) == online.NOT_TESTED
    assert second.seen == [] and len(test_build.seen) == 1


def test_a_release_sends_the_key_only_to_the_built_in_address(stub, monkeypatch):
    """Even with STUB_BASE set, a release (TEST_BUILD False) uses the real address."""
    sent = []
    monkeypatch.setattr(build, "STUB_BASE", stub.base)  # TEST_BUILD stays False
    monkeypatch.setattr(online, "_send_once", lambda address, headers: sent.append(address) or 200)
    for service_id in SIX:
        online.check_key(service_id, FAKE_KEY)
    assert [a.shown() + a.target for a in sent] == [services.get(s).check_url for s in SIX]
    assert stub.seen == []


# ------------------------------------------- the release can't reach the stub


def test_the_release_build_flag_ships_off():
    tree = ast.parse((SRC / "build.py").read_text(encoding="utf-8"))
    values = {node.targets[0].id if isinstance(node, ast.Assign) else node.target.id: node.value.value
              for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))}
    assert values == {"TEST_BUILD": False, "STUB_BASE": None}
    for name in ("build.py", "core/online.py", "core/services.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert "import os" not in text and "os.environ" not in text and "getenv" not in text, name


def test_the_release_refuses_the_stub_address(stub):
    for url in (stub.base + "/v1/models", stub.base.replace("http", "https") + "/v1/models"):
        with pytest.raises(errors.KeyboxError):
            online.check_address(url)
        with pytest.raises(errors.KeyboxError):
            online.check_unknown(url, header_test(url), FAKE_KEY)
    assert stub.seen == []


def test_a_fresh_release_process_refuses_the_stub_address(stub):
    """Nothing patched: a new Python process, with the package as it ships."""
    url = stub.base + "/check"
    code = (
        "import sys\n"
        "from keybox import errors\n"
        "from keybox.core import online\n"
        "try:\n"
        f"    print(online.check_unknown({url!r}, {header_test(url)!r}, {FAKE_KEY!r}))\n"
        "except errors.KeyboxError as exc:\n"
        "    print(exc.line())\n"
        "    sys.exit(3)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 3, done.stdout + done.stderr
    assert "on this PC" in done.stdout and FAKE_KEY not in done.stdout
    assert stub.seen == []


@pytest.mark.parametrize("url", [
    "http://api.twilio.com/check",
    "https://localhost/check",
    "https://127.0.0.1/check",
    "https://[::1]/check",
    "https://10.0.0.5/check",
    "https://api.twilio.com:8443/check",
    "https://printer.local/check",
    "https://twilio/check",
    "ftp://api.twilio.com/check",
])
def test_a_release_refuses_anything_but_https_to_a_public_name(url):
    with pytest.raises(errors.KeyboxError) as info:
        online.check_address(url)
    assert info.value.message.startswith("won't send a key to ")


def test_a_release_accepts_a_plain_https_address_and_shows_its_host():
    address = online.check_address("https://API.Twilio.com/2010-04-01/Accounts.json?x=1")
    assert (address.shown(), address.target) == ("https://api.twilio.com", "/2010-04-01/Accounts.json?x=1")


# ------------------------------------------- the unknown service's one request


def test_unknown_service_one_request_to_the_approved_address(test_build):
    url = test_build.base + "/2010-04-01/Accounts.json"
    assert online.check_unknown(url, header_test(url), FAKE_KEY) == online.WORKED
    assert len(test_build.seen) == 1
    assert test_build.seen[0].path == "/2010-04-01/Accounts.json"
    assert test_build.seen[0].headers["Authorization"] == "Bearer " + FAKE_KEY


def test_unknown_service_key_in_the_query(test_build):
    url = test_build.base + "/check?format=json"
    test = {"address": url, "key_in": "query", "name": "api_key"}
    assert online.check_unknown(url, test, FAKE_KEY) == online.WORKED
    assert test_build.seen[0].path == f"/check?format=json&api_key={FAKE_KEY}"


def test_unknown_service_refused_key_or_no_answer_is_failed(test_build):
    url = test_build.base + "/check"
    assert online.check_unknown(url, header_test(url), DEAD_KEY) == online.FAILED
    test_build.stop()
    assert online.check_unknown(url, header_test(url), FAKE_KEY) == online.FAILED


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_trick_redirect_to_another_host_is_not_followed(test_build, second, status):
    url = test_build.base + "/check"
    test_build.redirects["/check"] = (status, second.base + "/steal")
    assert online.check_unknown(url, header_test(url), FAKE_KEY) == online.FAILED
    assert len(test_build.seen) == 1 and second.seen == []


def test_trick_redirect_on_the_same_host_is_not_followed_either(test_build):
    url = test_build.base + "/check"
    test_build.redirects["/check"] = (302, test_build.base + "/elsewhere")
    assert online.check_unknown(url, header_test(url), FAKE_KEY) == online.FAILED
    assert [seen.path for seen in test_build.seen] == ["/check"]


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "ALL_PROXY"])
def test_trick_a_proxy_setting_never_sees_the_key(test_build, second, monkeypatch, variable):
    monkeypatch.setenv(variable, second.base)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    url = test_build.base + "/check"
    assert online.check_unknown(url, header_test(url), FAKE_KEY) == online.WORKED
    assert len(test_build.seen) == 1 and second.seen == []


def _hidden_second_address(first: str, other: str) -> list[tuple[str, dict[str, str]]]:
    host_port, other_host_port = first.split("//")[1], other.split("//")[1]
    return [
        # the address you see hides a different host after a user part
        (f"http://{host_port}@{other_host_port}/check", None),
        (f"http://{other_host_port}\\@{host_port}/check", None),
        (f"http://{host_port}/check#@{other_host_port}", None),
        # the test carries a second address of its own
        (first + "/check", header_test(first + "/check", then=other + "/steal")),
        (first + "/check", header_test(other + "/check")),  # not the address you approved
        # the key's header tries to name another host or smuggle a second request
        (first + "/check", header_test(first + "/check", name="Host", prefix="")),
        (first + "/check", header_test(first + "/check", name="X-Forwarded-Host", prefix="")),
        (first + "/check", header_test(first + "/check", name="Proxy-Authorization")),
        (first + "/check", header_test(first + "/check", prefix=f"x\r\nHost: {other_host_port}\r\nX: ")),
        (first + "/check", {"address": first + "/check", "key_in": "url", "name": other}),
    ]


@pytest.mark.parametrize("case", range(10))
def test_trick_a_hidden_second_address_is_refused_before_anything_is_sent(test_build, second, case):
    approved, test = _hidden_second_address(test_build.base, second.base)[case]
    with pytest.raises(errors.KeyboxError) as info:
        online.check_unknown(approved, test or header_test(approved), FAKE_KEY)
    assert FAKE_KEY not in info.value.line()
    assert test_build.seen == [] and second.seen == []


@pytest.mark.parametrize("look_alike", [
    "http://\uff11\uff12\uff17.0.0.1:{port}/check",  # full-width digits
    "http://127.1:{port}/check",
    "http://0x7f.0.0.1:{port}/check",
    "http://2130706433:{port}/check",
    "http://localhost:{port}/check",
    "http://[::1]:{port}/check",
    "https://\u0430pi.twilio.com/check",  # Cyrillic a
    "https://xn--pi-7ld.twilio.com/check",
    "https://api.twilio.com./check",
    "https://api.twilio.com.:443/check",
])
def test_trick_a_look_alike_address_is_refused_before_anything_is_sent(test_build, look_alike):
    url = look_alike.format(port=test_build.base.rsplit(":", 1)[1])
    with pytest.raises(errors.KeyboxError) as info:
        online.check_unknown(url, header_test(url), FAKE_KEY)
    assert info.value.line().isascii()  # a look-alike shows as \u escapes, not as the letter it copies
    assert test_build.seen == []


# ------------------- the unknown service's name is looked up once, then pinned


TWILIO = "https://api.twilio.com/2010-04-01/Accounts.json"
PUBLIC_IP = "93.184.216.34"


class Resolver:
    """Stands in for the DNS lookup and counts every lookup."""

    def __init__(self, *answers: str) -> None:
        self.answers, self.asked = list(answers), []

    def __call__(self, host: str) -> list[str]:
        self.asked.append(host)
        if not self.answers:
            raise OSError("no such name")
        return self.answers


def test_a_name_that_resolves_to_this_pc_is_refused_and_nothing_is_sent(test_build):
    resolve = Resolver("127.0.0.1")
    with pytest.raises(errors.KeyboxError) as info:
        online.check_unknown(TWILIO, header_test(TWILIO), FAKE_KEY, resolve=resolve)
    assert "on this PC or your network" in info.value.line() and FAKE_KEY not in info.value.line()
    assert resolve.asked == ["api.twilio.com"]
    assert test_build.seen == []


@pytest.mark.parametrize("answers", [
    ("10.0.0.5",), ("172.16.3.4",), ("192.168.1.1",),  # private
    ("127.0.0.53",), ("::1",),  # loopback
    ("169.254.169.254",), ("fe80::1",),  # link-local, cloud metadata
    ("240.0.0.1",), ("0.0.0.0",), ("100.64.0.1",),  # reserved, unspecified, shared
    ("224.0.0.251",), ("ff02::1",),  # multicast
    ("fc00::1",), ("::ffff:127.0.0.1",),  # private v6, a v4 loopback written as v6
    (PUBLIC_IP, "10.0.0.5"),  # one bad answer among good ones is enough
])
def test_any_private_or_local_answer_is_refused_before_anything_is_sent(monkeypatch, answers):
    monkeypatch.setattr(online.socket, "create_connection",
                        lambda *a, **k: pytest.fail("connected after a bad answer"))
    with pytest.raises(errors.KeyboxError):
        online.check_unknown(TWILIO, header_test(TWILIO), FAKE_KEY, resolve=Resolver(*answers))


def test_a_name_that_cant_be_looked_up_is_failed_and_nothing_is_sent(monkeypatch):
    monkeypatch.setattr(online.socket, "create_connection",
                        lambda *a, **k: pytest.fail("connected without an address"))
    assert online.check_unknown(TWILIO, header_test(TWILIO), FAKE_KEY, resolve=Resolver()) == online.FAILED


class FakeSocket:
    """A socket that records what is sent and answers one HTTP response."""

    def __init__(self) -> None:
        self.sent = b""

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def makefile(self, *_a, **_k):
        import io
        return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

    def close(self) -> None:
        pass


def test_the_request_goes_to_the_looked_up_address_with_the_name_as_host_and_tls_name(monkeypatch):
    """One lookup only: the connection uses the address that was checked, so a
    second lookup can't swap in a private one."""
    connected, tls = [], FakeSocket()

    def create_connection(address, *_a, **_k):
        connected.append(address)
        return FakeSocket()

    class Context:
        def wrap_socket(self, sock, server_hostname=None):
            connected.append(("tls name", server_hostname))
            return tls

    monkeypatch.setattr(online.socket, "create_connection", create_connection)
    monkeypatch.setattr(online.socket, "getaddrinfo", lambda *a, **k: pytest.fail("a second lookup"))
    monkeypatch.setattr(online.ssl, "create_default_context", lambda *a, **k: Context())
    resolve = Resolver(PUBLIC_IP)
    assert online.check_unknown(TWILIO, header_test(TWILIO), FAKE_KEY, resolve=resolve) == online.WORKED
    assert resolve.asked == ["api.twilio.com"]
    assert connected == [(PUBLIC_IP, 443), ("tls name", "api.twilio.com")]
    request = tls.sent.decode("ascii")
    assert request.startswith("GET /2010-04-01/Accounts.json HTTP/1.1\r\n")
    assert "\r\nHost: api.twilio.com\r\n" in request
    assert f"\r\nAuthorization: Bearer {FAKE_KEY}\r\n" in request


@pytest.mark.parametrize("address, local", [
    ("http://localhost:8080/me", True), ("https://127.0.0.1/me", True), ("http://192.168.1.20:3000", True),
    ("http://[::1]:8080/", True), ("https://myserver/me", True), ("https://nas.local/me", True),
    ("http://api.example-service.com/me", False), ("https://8.8.8.8/me", False),
])
def test_an_address_on_this_pc_says_to_use_the_key_not_to_find_another_address(address, local):
    with pytest.raises(errors.KeyboxError) as info:
        online.check_address(address)
    line = info.value.line()
    assert ("Next: use the key once to see if it works." in line) == local
    assert ("own https address" in line) != local
