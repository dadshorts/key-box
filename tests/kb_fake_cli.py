"""Test-only launcher: the real CLI in a real process, on the fake platform.

Used by the end-to-end tests so that exit codes, pipes, the git hook and
several keybox processes at once are exercised for real. It is not part of
the installed package.

    KB_ROOT    folder holding the fake box and the fake TPM (required)
    KB_ANSWER  allow | deny | timeout          (default allow)
    KB_SECRETS answers for secret windows, separated by \\x1f
    KB_HELLO   ok | fail | absent               (default ok)
    KB_AGENT   claude | none: who appears to be running keybox (default claude)
    KB_NOTE    text for the "not your normal box" note (as if KEYBOX_HOME were set)
    KB_SLOW    seconds each approval window stays open (and log when it was open)
    KB_HOOK_PYTHON  interpreter path to write into the git hook
    KB_SABOTAGE     noscrub = behave like a keybox whose output masking is broken
                    exitcode = a keybox whose Hello failure exits 1 instead of 5
                    twolines = a keybox that prints a second line after a Hello failure
    KB_MEMSCAN      file to write to: instead of starting the approved command, search this
                    process's own memory for the data key, the Hello signature and the
                    values named in KB_MEMSCAN_NEEDLES (JSON: label -> hex of the value with
                    every byte XOR 0xFF, so the test never plants what it looks for)
    KB_MEMSCAN_HOLD 1 = keep the data key alive on purpose (proves the search can find it)
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fakes import CLAUDE_CHAIN, PLAIN_CHAIN, make_platform  # noqa: E402

from keybox.cli import main  # noqa: E402
from keybox.core import crypto  # noqa: E402

crypto.SCRYPT_N = 2**14  # keep tests quick

from conftest import local_only  # noqa: E402

local_only(setattr)  # no network but the stub; the old-key watch stays in this process

plat = make_platform(Path(os.environ["KB_ROOT"]))
plat.ui.words_default = "own"  # so the first of KB_SECRETS is the recovery phrase
plat.ui.answer = os.environ.get("KB_ANSWER", "allow")
plat.ui.secrets = [s for s in os.environ.get("KB_SECRETS", "").split("\x1f") if s]
# `init` is for the owner only (v1.2), so test set-up runs it as the owner unless told otherwise
_who = os.environ.get("KB_AGENT") or ("none" if sys.argv[1:] == ["init"] else "claude")
plat.processes.chain = list(PLAIN_CHAIN if _who == "none" else CLAUDE_CHAIN)
if os.environ.get("KB_NOTE"):
    plat.data_dir_note = os.environ["KB_NOTE"]
hello = os.environ.get("KB_HELLO", "ok")
if hello == "fail":
    plat.hello.fail_sign = "cancelled"
elif hello == "absent":
    plat.hello.is_available = False

if os.environ.get("KB_SLOW"):  # a window that stays open a while, and notes when it was open
    import time

    quick = plat.ui.approve

    def slow(request, unlock):
        opened = time.time()
        time.sleep(float(os.environ["KB_SLOW"]))
        result = quick(request, unlock)
        with open(Path(os.environ["KB_ROOT"]) / "windows.log", "a") as log:
            log.write(f"{opened} {time.time()}\n")
        return result

    plat.ui.approve = slow

if os.environ.get("KB_HOOK_PYTHON"):  # what `guard install` writes into the hook
    from keybox import cli

    cli.sys.executable = os.environ["KB_HOOK_PYTHON"]

if os.environ.get("KB_MEMSCAN"):
    import json

    from keybox import cli as _cli

    FLIP = bytes(b ^ 0xFF for b in range(256))
    needles = {label: bytes.fromhex(text)
               for label, text in json.loads(os.environ.get("KB_MEMSCAN_NEEDLES", "{}")).items()}
    kept = []
    real_key_from_signature = _cli._key_from_signature

    def noting(sealed, signature):
        key = real_key_from_signature(sealed, signature)
        # remembered flipped, byte by byte, so no second plain copy is ever made here
        needles["signature"] = bytes(b ^ 0xFF for b in signature)
        needles["data_key"] = bytes(b ^ 0xFF for b in key)
        if os.environ.get("KB_MEMSCAN_HOLD"):
            kept.append(bytes(bytearray(key)))  # its own copy: the original gets zeroed
        return key

    def scan_instead_of_running(program, command, env, scrub):
        import gc

        gc.collect()
        found = {label: False for label in needles}
        with open("/proc/self/maps") as maps, open("/proc/self/mem", "rb", buffering=0) as mem:
            for line in maps.read().splitlines():
                span, perms = line.split()[:2]
                if not perms.startswith("rw") or "[v" in line:
                    continue
                start, end = (int(x, 16) for x in span.split("-"))
                try:
                    mem.seek(start)
                    flipped = mem.read(end - start).translate(FLIP)
                except (OSError, ValueError, OverflowError):
                    continue
                for label, needle in needles.items():
                    if needle in flipped:
                        found[label] = True
                del flipped
        with open(os.environ["KB_MEMSCAN"], "w") as report:
            json.dump(found, report)
        return 0

    _cli._key_from_signature = noting
    _cli.runner.run_child = scan_instead_of_running

argv = sys.argv[1:]
if os.environ.get("KB_SABOTAGE") == "noscrub" and argv[:1] == ["run"]:
    argv.insert(1, "--no-scrub")  # a deliberately broken keybox, to prove the checks can fail

code = main(argv, plat)
if code == 5 and os.environ.get("KB_SABOTAGE") == "exitcode":
    code = 1
if code == 5 and os.environ.get("KB_SABOTAGE") == "twolines":
    print("Exception ignored in: something at shutdown", file=sys.stderr)
sys.exit(code)
