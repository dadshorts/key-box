"""Testing a key online (JOURNEY-SPEC decisions 1 and 7; EVALS WORK-05, WORK-12, SEC-06).

Key Box makes exactly one request itself, in one of two ways:

- `check_key`: one of the six built-in services, at its built-in address.
  200 means the key works and 401 means it's dead. Any other refusal (403,
  400 and the rest of 4xx) means "not sure": OpenAI answers 403 to a limited
  key that works, and Google answers 403 to a Gemini key it has blocked, so
  Key Box claims neither. No answer, a redirect, 408, 429 or 5xx means "not
  tested": it may be settled by asking again.
- `check_unknown`: any other service (T13). Your AI writes the test as one
  address plus where the key goes, and you approve the address. The key goes
  to that address only: no redirect is followed and no proxy is used. The
  name is looked up once; if any address it gives is private, loopback,
  link-local, reserved or multicast, nothing is sent. Otherwise Key Box
  connects to the address it checked, with the name as Host and TLS server
  name, so no second lookup can swap in another address. The caller hears
  only "worked" or "failed".

Before anything is sent, an address is refused unless it is https, port 443,
a plain ASCII public host name, with no user part. A test build
(`keybox.build`) may also use http://127.0.0.1, the stub, and nothing else.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from keybox import build, errors
from keybox.core import services

WORKS, DEAD, NOT_TESTED, UNSURE = "works", "dead", "not tested", "not sure"
WORKED, FAILED = "worked", "failed"
TIMEOUT = 15.0  # seconds to wait for the one answer
STUB_HOST = "127.0.0.1"  # test builds only

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TOP_LEVEL = re.compile(r"[a-z]{2,63}")  # letters only, so 127.1 or 0x7f.1 is no host name
_PRIVATE_TOP_LEVEL = {"localhost", "local", "internal", "lan", "home", "corp", "test", "invalid", "example"}
_HEADER_NAME = re.compile(r"[A-Za-z0-9-]{1,64}")
_QUERY_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_NEVER_SET = {"host", "content-length", "transfer-encoding", "connection", "upgrade",
              "te", "expect", "forwarded", "via", "x-real-ip"}
_NEVER_SET_PREFIX = ("proxy-", "x-forwarded-")
_TEST_FIELDS = {"address", "key_in", "name", "prefix"}


class NoAnswer(Exception):
    """The service could not be reached, or the request could not be made."""


@dataclass(frozen=True)
class Address:
    scheme: str
    host: str
    port: int | None
    target: str  # path plus query, as sent

    def shown(self) -> str:
        """The address as the approval window shows it."""
        port = f":{self.port}" if self.port else ""
        return f"{self.scheme}://{self.host}{port}"


def check_address(url: str) -> Address:
    """The one address a key may go to, or an error before anything is sent."""

    def refuse(reason: str) -> errors.KeyboxError:
        return errors.address_is_local(url) if _is_local(url) else errors.address_refused(url, reason)

    if not isinstance(url, str) or not url.isascii():
        raise refuse("it has characters that only look like plain letters or digits")
    if any(c <= " " or c in "\x7f\\" for c in url):
        raise refuse("it has a space, a control character or a backslash")
    parts = urllib.parse.urlsplit(url)
    stub = build.TEST_BUILD and parts.scheme == "http"
    if parts.scheme != "https" and not stub:
        raise refuse("it isn't https")
    if "@" in parts.netloc:
        raise refuse("it has a user part, which hides the real host")
    if parts.fragment or "#" in url:
        raise refuse("it has a # part")
    host, _, port_text = parts.netloc.partition(":")
    host = host.lower()
    if port_text and not (port_text.isdigit() and 0 < int(port_text) < 65536):
        raise refuse("its port isn't a number")
    port = int(port_text) if port_text else None
    if stub:
        if host != STUB_HOST or port is None:
            raise refuse("a test build sends plain http only to the stub at 127.0.0.1")
    else:
        labels = host.split(".")
        if (len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels)
                or not _TOP_LEVEL.fullmatch(labels[-1]) or labels[-1] in _PRIVATE_TOP_LEVEL):
            raise refuse("it isn't a plain public host name")
        if any(label.startswith("xn--") for label in labels):
            raise refuse("it's written in punycode, which can hide a look-alike name")
        if port not in (None, 443):
            raise refuse("it uses a port other than 443")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return Address(parts.scheme, host, port, target)


def _resolve(host: str) -> list[str]:
    """Every address the name gives, from one lookup."""
    return [info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


def _not_public(ip_text: str) -> bool:
    ip = ipaddress.ip_address(ip_text)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified or not ip.is_global)


def _is_local(url: str) -> bool:
    """Whether a refused address is on this PC or its network. It only picks the advice."""
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return False
    try:
        return _not_public(host)
    except ValueError:  # a name, not a number
        return bool(host) and ("." not in host or host.rsplit(".", 1)[1] in _PRIVATE_TOP_LEVEL)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connects to one address already checked; the name stays the Host and
    the TLS server name, so the certificate is still checked for the name."""

    def __init__(self, host: str, ip: str, port: int | None, context: ssl.SSLContext) -> None:
        super().__init__(host, port, timeout=TIMEOUT, context=context)
        self.ip, self.tls = ip, context

    def connect(self) -> None:
        sock = socket.create_connection((self.ip, self.port), self.timeout)
        try:
            self.sock = self.tls.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def _send_once(address: Address, headers: dict[str, str], ip: str | None = None) -> int:
    """One GET, one answer. http.client follows no redirect and uses no proxy.
    With `ip`, the connection goes to that address and no lookup happens."""
    if address.scheme == "https" and ip is not None:
        conn: http.client.HTTPConnection = _PinnedHTTPS(
            address.host, ip, address.port, ssl.create_default_context())
    elif address.scheme == "https":
        conn = http.client.HTTPSConnection(
            address.host, address.port, timeout=TIMEOUT, context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(address.host, address.port, timeout=TIMEOUT)
    try:
        conn.request("GET", address.target, headers=headers)
        return conn.getresponse().status
    except (OSError, ValueError, http.client.HTTPException):
        raise NoAnswer() from None  # the request may carry the key: keep no details
    finally:
        conn.close()


def check_key(service_id: str, key: str) -> str:
    """Test a key with its own built-in service: "works", "dead", "not sure" or "not tested"."""
    service = services.get(service_id)
    url = service.check_url
    if build.TEST_BUILD and build.STUB_BASE:
        url = build.STUB_BASE + urllib.parse.urlsplit(url).path
    address = check_address(url)
    try:
        status = _send_once(address, service.headers(key))
    except NoAnswer:
        return NOT_TESTED
    if status == 200:
        return WORKS
    if status == 401:
        return DEAD
    if 400 <= status < 500 and status not in (408, 429):  # it refused, but not as "bad key"
        return UNSURE
    return NOT_TESTED


def check_test(approved: str, test: dict[str, str]) -> Address:
    """Every check `check_unknown` makes before it sends anything, with no key:
    so a test Key Box would refuse is refused before the window opens."""
    return _prepare(approved, test, "x")[0]


def check_unknown(approved: str, test: dict[str, str], key: str, *,
                  resolve: Callable[[str], list[str]] = _resolve) -> str:
    """Run an AI-written test for a service Key Box doesn't know (T13).

    `approved` is the address the person saw and approved. `test` is the AI's
    test: {"address", "key_in": "header" or "query", "name", "prefix"}.
    `resolve` looks the name up (tests pass their own). Returns "worked" or
    "failed" and nothing else.
    """
    address, headers = _prepare(approved, test, key)
    ip = None
    if address.scheme == "https":  # plain http is only ever the stub, in a test build
        try:
            ips = resolve(address.host)
        except (OSError, UnicodeError):
            return FAILED
        if not ips:
            return FAILED
        if any(_not_public(each) for each in ips):
            raise errors.address_is_local(approved)
        ip = ips[0]
    try:
        status = _send_once(address, headers, ip)
    except NoAnswer:
        return FAILED
    return WORKED if 200 <= status < 300 else FAILED


def _prepare(approved: str, test: dict[str, str], key: str) -> tuple[Address, dict[str, str]]:
    extra = set(test) - _TEST_FIELDS
    if extra:
        raise errors.test_refused(f"it has parts Key Box doesn't use ({', '.join(sorted(extra))})")
    if test.get("address") != approved:
        raise errors.test_refused("its address isn't the one you approved")
    address = check_address(approved)
    headers: dict[str, str] = {}
    name, prefix = test.get("name", ""), test.get("prefix", "")
    if test.get("key_in") == "header":
        if (not _HEADER_NAME.fullmatch(name) or name.lower() in _NEVER_SET
                or name.lower().startswith(_NEVER_SET_PREFIX)):
            raise errors.test_refused(f'"{name}" isn\'t a header a key can go in')
        if len(prefix) > 32 or not all(" " <= c <= "~" for c in prefix):
            raise errors.test_refused("the text before the key is too long or has odd characters")
        headers[name] = prefix + key
    elif test.get("key_in") == "query":
        if not _QUERY_NAME.fullmatch(name) or prefix:
            raise errors.test_refused(f'"{name}" isn\'t a query name a key can go in')
        joiner = "&" if "?" in address.target else "?"
        target = f"{address.target}{joiner}{name}={urllib.parse.quote(key, safe='')}"
        address = Address(address.scheme, address.host, address.port, target)
    else:
        raise errors.test_refused('the key must go in a "header" or the "query"')
    return address, headers
