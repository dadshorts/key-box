"""Which build this is (EVALS gap 13, SEC-06).

A release ships `TEST_BUILD = False`. Then a key only ever goes over https to
a public host name, port 443. No setting, environment variable or argument
changes that, so a release has no way to reach the test stub.

The test suite makes a test build by setting both values below inside its own
process (the `test_build` fixture in tests/conftest.py). Only then may a
request go to the stub, and only at http://127.0.0.1.
"""

TEST_BUILD = False

# Test builds only: where the six built-in services are sent instead, as
# "http://127.0.0.1:<port>". Ignored unless TEST_BUILD is True.
STUB_BASE: str | None = None
