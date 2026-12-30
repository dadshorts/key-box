"""Screenshots of the setup windows: the six words and the AI tools.

Run by hand on Windows (not collected by pytest):

    .venv\\Scripts\\python tests\\screens_setup.py

Fake words and fake tools only; no setting file is read or written. Each
window closes itself within 5 seconds. The words window asks Windows to keep
it out of screenshots; for this shot that request is undone. Writes PNGs to
build/screens/ and setup-summary.json.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from screens_approval import OUT, grab, write_png  # noqa: E402

from keybox.platform.windows import dialogs, keywindow  # noqa: E402

CLOSE_BY_MS = 4500
WORDS = ("harbor", "maple", "violet", "copper", "lantern", "meadow")  # fake: not from the word list
TOOLS = [("claude-code", "Claude Code", True), ("codex", "Codex", True), ("antigravity", "Antigravity", False)]


def shoot(name: str, run) -> dict:
    shot: dict = {}
    started = time.monotonic()
    keywindow.hide_from_capture = lambda root: False  # so the shot can see it

    def hook(kind, parts):
        root = parts["root"]
        root.after(CLOSE_BY_MS, root.destroy)

        def capture():
            root.update()
            width, height, rgb = grab(dialogs._hwnd(root))
            path = OUT / f"setup-{name}.png"
            write_png(path, width, height, rgb)
            shot.update(file=path.name, size=[width, height])
            root.after(100, root.destroy)

        root.after(600, capture)

    dialogs._test_hook = hook
    run()
    shot["closed_after_s"] = round(time.monotonic() - started, 2)
    return shot


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ui = dialogs.TkUI()
    summary = {
        "words": shoot("words", lambda: ui.show_words(WORDS)),
        "tools": shoot("tools", lambda: ui.choose_tools(TOOLS)),
    }
    (OUT / "setup-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
