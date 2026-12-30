"""The six services Key Box tests keys for itself (JOURNEY-SPEC decision 7).

For each: a free call that needs a key (200 for a working key, 401 for a dead
one; 403 proves neither, see `online.check_key`), how the key is
sent, and the page where you make a key. A key is only ever sent to its own
service's `check_url` (decision 1).

Written from memory, not checked against the live services. Anything marked
`unverified` must be confirmed before release.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from keybox import errors


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    check_url: str  # GET, free, answers 200 only with a working key
    key_header: str  # the header the key goes in
    key_prefix: str  # put before the key in that header, like "Bearer "
    key_page: str  # where you make a key; opened in your normal browser
    extra_headers: tuple[tuple[str, str], ...] = ()
    # The shape check (ad-k3, rp-k3): a whole-key pattern, and how a key starts,
    # for the one line that says a paste looks wrong. Loose on purpose: the
    # service's own test is what proves a key, this only catches a wrong paste.
    shape: str = r"\S{20,}"
    starts: str = ""
    names: tuple[str, ...] = ()  # words in a key's name that mean this service

    def headers(self, key: str) -> dict[str, str]:
        return {**dict(self.extra_headers), self.key_header: self.key_prefix + key}

    def looks_right(self, key: str) -> bool:
        return re.fullmatch(self.shape, key) is not None


SERVICES: tuple[Service, ...] = (
    Service(
        id="anthropic",
        name="Anthropic",
        check_url="https://api.anthropic.com/v1/models",
        key_header="x-api-key",
        key_prefix="",
        extra_headers=(("anthropic-version", "2023-06-01"),),
        shape=r"sk-ant-[A-Za-z0-9_\-]{20,}", starts="sk-ant-", names=("ANTHROPIC", "CLAUDE"),
        # unverified: the console may have moved to platform.claude.com.
        key_page="https://console.anthropic.com/settings/keys",
    ),
    Service(
        id="openai",
        name="OpenAI",
        check_url="https://api.openai.com/v1/models",
        key_header="Authorization",
        key_prefix="Bearer ",
        # unverified: OpenAI's key page address (JOURNEY-SPEC decision 7).
        # A restricted key without the models scope gets 403 while it still
        # works, so online.check_key reads 403 as "not sure", never dead.
        key_page="https://platform.openai.com/api-keys",
        shape=r"sk-(?!ant-|or-)[A-Za-z0-9_\-]{20,}", starts="sk-", names=("OPENAI",),
    ),
    Service(
        id="gemini",
        name="Google Gemini",
        check_url="https://generativelanguage.googleapis.com/v1beta/models",
        key_header="x-goog-api-key",
        key_prefix="",
        # unverified: the error Gemini returns for a bad key (JOURNEY-SPEC
        # decision 7). It may be 400 with API_KEY_INVALID, not 401, in
        # which case a dead Gemini key shows as "not sure", never "works". A
        # key Google blocked as leaked answers 403: "not sure" too.
        key_page="https://aistudio.google.com/app/apikey",
        shape=r"AIza[A-Za-z0-9_\-]{30,}", starts="AIza", names=("GEMINI", "GOOGLE_GENAI"),  # GOOGLE_API_KEY is too broad: use --service
    ),
    Service(
        id="deepseek",
        name="DeepSeek",
        check_url="https://api.deepseek.com/models",
        key_header="Authorization",
        key_prefix="Bearer ",
        # unverified: key page address.
        key_page="https://platform.deepseek.com/api_keys",
        shape=r"sk-[A-Za-z0-9]{20,}", starts="sk-", names=("DEEPSEEK",),
    ),
    Service(
        id="openrouter",
        name="OpenRouter",
        # OpenRouter's model list answers without any key, so it can't tell a
        # working key from a dead one. This call returns the key's own details.
        # unverified: the path (older docs used /api/v1/auth/key).
        check_url="https://openrouter.ai/api/v1/key",
        key_header="Authorization",
        key_prefix="Bearer ",
        # unverified: key page address.
        key_page="https://openrouter.ai/settings/keys",
        shape=r"sk-or-[A-Za-z0-9_\-]{20,}", starts="sk-or-", names=("OPENROUTER",),
    ),
    Service(
        id="xai",
        name="xAI (Grok)",
        check_url="https://api.x.ai/v1/models",
        key_header="Authorization",
        key_prefix="Bearer ",
        # unverified: key page address (the console may put a team id in it).
        key_page="https://console.x.ai/",
        shape=r"xai-[A-Za-z0-9_\-]{20,}", starts="xai-", names=("XAI", "GROK"),
    ),
)


# unverified: every shape above is from memory, like the addresses. A shape
# that is wrong only stops a paste with one line; it never saves a dead key.


# Words that say nothing about whose key it is. Any other word next to a
# service's name (AZURE_OPENAI_API_KEY) may mean somebody else's key, and that
# service refusing it would read as "dead".
_PLAIN_WORDS = frozenset((
    "API KEY KEYS APIKEY TOKEN SECRET MY APP LOCAL DEV DEVELOPMENT TEST STAGING PROD PRODUCTION LIVE MAIN "
    "DEFAULT PERSONAL WORK NEW OLD BACKUP SERVER BACKEND NEXT PUBLIC VITE REACT EXPO").split())


def for_name(name: str) -> Service | None:
    """The built-in service a key's name points to, or None (a service Key
    Box doesn't know: no link, no test, "can't check this one")."""
    words = f"_{name.upper()}_"
    for service in SERVICES:
        for own in service.names:
            before, found, after = words.partition(f"_{own}_")
            if found:
                rest = [word for word in f"{before}_{after}".split("_") if word]
                return service if all(w.isdigit() or w in _PLAIN_WORDS for w in rest) else None
    return None


def find(service_id: str) -> Service | None:
    return next((service for service in SERVICES if service.id == service_id), None)


def get(service_id: str) -> Service:
    for service in SERVICES:
        if service.id == service_id:
            return service
    raise errors.error(
        f'no built-in key test for "{service_id}".',
        "your AI can write a test for you to approve.",
    )
