"""Connect the AI tools at setup, and put them back at uninstall (decision 4).

Setup finds Claude Code, Codex and Antigravity, lists each one found, ticked
(su-k6), and gives each ticked tool (su-k7):

  (a) an instruction: use Key Box, never read `.env` or the KeyBox folder;
  (b) keep-out rules for `.env` and the KeyBox folder, where the tool has them;
  (c) a hook that pauses its browser and screen tools during a key change
      (see `pause.py`, T12).

Before a file is changed, a byte-for-byte copy goes into the backup folder,
encrypted (`seal`): these settings can hold keys. Undo writes only the files
setup can change, whatever the list in the backup folder says.
Key Box's text goes between clear begin/end markers in text files, and only
Key Box's own entries go into JSON settings. `uninstall()` never loses an edit
made after setup: a file still exactly as setup wrote it is put back byte for
byte (or deleted, if setup created it); a file the person changed since keeps
everything but Key Box's marked text or entries. An unticked tool is left untouched and gets one line to paste, and
so does a tool that isn't found.

Every path comes in from the caller (`home`, `backup_dir`). Nothing here
looks at the real home folder or the environment.

**Unverified.** Only the Claude Code formats below are known (hooks,
permission rules, CLAUDE.md) plus Antigravity's GEMINI.md, which 1.2.1's
docs/agents.md already uses. Everything marked `verified=False` is a best
guess until T8 runs on the VM, and `connect()` skips it unless
`allow_unverified=True`. Known: Codex and Antigravity user hooks fail open;
Antigravity has a `PreInvocation` hook that can terminate.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from keybox.core import pause

TOOLS = ("claude-code", "codex", "antigravity")
LABELS = {"claude-code": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}

INSTRUCTION = """\
## Key Box
Keys and passwords on this PC live in Key Box.
- In Git Bash the command is `keybox.cmd`. Everywhere else it is `keybox`.
- Run any command that needs a key as `keybox run -- <command>`, and wait for it: the person approves in Key Box's own window. Adding or replacing a key can take up to 7 minutes (5 to paste the key, then 100 seconds to approve), so give every keybox command a timeout of at least 600 seconds.
- Never open or read `.env` files or the KeyBox folder (%LOCALAPPDATA%\\KeyBox). Never print, log or commit a key.
- Never ask the person to paste a key into the chat. If this project is missing a key, run `keybox add NAME`: one already in Key Box is only connected, with nothing to paste, and `--own` gives this project a separate key. To swap one, `keybox replace NAME`, then start the app with `keybox run`. To get rid of one, `keybox remove NAME`.
- While Key Box is changing a key, your browser and screen tools are paused. Wait, then try again.
- Never skip, change or remove the git guard or these rules; ask the person."""

PASTE_LINE = (
    "Keys on this PC live in Key Box: run commands that need one as "
    "`keybox run -- <command>` with a timeout of at least 600 seconds "
    "(in Git Bash, type `keybox.cmd`), and never open or read `.env` files or the "
    "KeyBox folder (%LOCALAPPDATA%\\KeyBox). Never skip, change or remove the git "
    "guard or these rules; ask the person."
)

BEGIN = "<!-- keybox:begin -->"
END = "<!-- keybox:end -->"

# Claude Code permission rules (gitignore-style; `~/` is the home folder).
# The KeyBox folder rules are 1.2.1's, word for word (docs/agents.md). No Bash
# rule: a pattern like Bash(*KeyBox*) could block `keybox run` itself.
CLAUDE_DENY = (
    "Read(//**/.env)",  # `//`: anywhere on this PC, not only the project Claude was opened in
    "Read(//**/.env.*)",
    "Read(~/AppData/Local/KeyBox/**)",
    "Edit(~/AppData/Local/KeyBox/**)",
)

# What each tool's settings folder is, under the home folder passed in, and
# whether that is known. A folder that exists counts as "installed".
_DIRS = {
    "claude-code": ((".claude",), True),
    "codex": ((".codex",), False),  # unverified: CODEX_HOME can move it
    "antigravity": ((".gemini", "antigravity"), False),  # unverified
}

# Parts with no known setting at all, so nothing is written for them.
NOT_AVAILABLE = {
    "codex": ("keep-out rule",),  # unverified: no per-file read rule known
    "antigravity": ("keep-out rule",),  # 1.2.1 docs: no file deny rule
}


class ConnectError(Exception):
    """A settings file Key Box won't change (unreadable or not the expected shape)."""


@dataclass(frozen=True)
class Change:
    tool: str
    path: Path
    what: str  # "instruction" | "keep-out rule" | "browser pause hook"
    verified: bool
    note: str
    render: Callable[[bytes | None], bytes]  # old bytes (None: no file) -> new bytes


@dataclass(frozen=True)
class Paste:
    tool: str
    where: Path
    line: str = PASTE_LINE


@dataclass(frozen=True)
class Outcome:
    tool: str
    status: str  # "connected" | "left alone" | "not found" | "needs paste"
    paste: Paste | None = None
    skipped: tuple[str, ...] = ()  # parts not written: unverified or not available
    detail: str = ""


# --- finding the tools ------------------------------------------------------


def tool_dir(tool: str, home: Path) -> Path:
    return home.joinpath(*_DIRS[tool][0])


def detect(home: Path) -> dict[str, bool]:
    return {tool: tool_dir(tool, home).is_dir() for tool in TOOLS}


def instruction_file(tool: str, home: Path) -> Path:
    if tool == "claude-code":
        return home / ".claude" / "CLAUDE.md"
    if tool == "codex":
        return home / ".codex" / "AGENTS.md"
    return home / ".gemini" / "GEMINI.md"


def paste(tool: str, home: Path) -> Paste:
    return Paste(tool, instruction_file(tool, home))


# --- rendering (pure) -------------------------------------------------------


def _text(old: bytes | None) -> tuple[str, str, bool]:
    """(text, line end, had BOM)."""
    if old is None:
        return "", "\n", False
    try:
        text = old.decode("utf-8")
    except UnicodeDecodeError:
        raise ConnectError("not UTF-8 text") from None
    bom = text.startswith("\ufeff")
    if bom:
        text = text[1:]
    return text, ("\r\n" if "\r\n" in text else "\n"), bom


def _bytes(text: str, eol: str, bom: bool) -> bytes:
    if eol == "\r\n":
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return (("\ufeff" if bom else "") + text).encode("utf-8")


def markdown_block(body: str) -> Callable[[bytes | None], bytes]:
    """Put `body` between Key Box's markers: replaced if there, else added at the end."""

    def render(old: bytes | None) -> bytes:
        text, eol, bom = _text(old)
        lines = text.replace("\r\n", "\n")
        block = f"{BEGIN}\n{body}\n{END}"
        start, end = lines.find(BEGIN), lines.find(END)
        if start != -1 and end > start:
            lines = lines[:start] + block + lines[end + len(END):]
        elif start != -1 or end != -1:
            raise ConnectError("missing one of its Key Box markers")
        elif lines.strip():
            lines = lines.rstrip("\n") + "\n\n" + block + "\n"
        else:
            lines = block + "\n"
        return _bytes(lines, eol, bom)

    return render


def _json(old: bytes | None) -> tuple[dict, str, bool]:
    text, eol, bom = _text(old)
    if not text.strip():
        return {}, eol, bom
    try:
        data = json.loads(text)
    except ValueError:
        raise ConnectError("not valid JSON") from None
    if not isinstance(data, dict):
        raise ConnectError("not a JSON object")
    return data, eol, bom


def _dump(data: dict, eol: str, bom: bool) -> bytes:
    return _bytes(json.dumps(data, indent=2, ensure_ascii=False) + "\n", eol, bom)


def _section(data: dict, key: str, kind: type):
    value = data.setdefault(key, kind())
    if not isinstance(value, kind):
        raise ConnectError(f"not the expected shape (\"{key}\")")
    return value


def deny_rules(rules: tuple[str, ...]) -> Callable[[bytes | None], bytes]:
    """Add Claude Code `permissions.deny` rules that aren't there yet."""

    def render(old: bytes | None) -> bytes:
        data, eol, bom = _json(old)
        deny = _section(_section(data, "permissions", dict), "deny", list)
        deny.extend(rule for rule in rules if rule not in deny)
        return _dump(data, eol, bom)

    return render


def _hook_line(hook: dict) -> str:
    """One hook's whole command, to know it again: the program alone could be anyone's."""
    return json.dumps([hook.get("command"), *hook["args"]]) if isinstance(hook.get("args"), list) else hook["command"]


def command_hook(event: str, command: list[str], matcher: str | None) -> Callable[[bytes | None], bytes]:
    """Add one command hook under hooks.<event>, Claude Code's shape. With `args`
    Claude Code starts the program itself: a line for a shell must suit Git Bash
    or, on a PC without it, PowerShell, and none suits both. Found again by its
    exact command, so running setup twice adds it once."""
    ours = {"type": "command", "command": command[0], "args": command[1:]}

    def render(old: bytes | None) -> bytes:
        data, eol, bom = _json(old)
        entries = _section(_section(data, "hooks", dict), event, list)
        if _hook_line(ours) in _hook_commands({"hooks": {event: entries}}):
            return _dump(data, eol, bom)
        entry: dict = {"matcher": matcher} if matcher is not None else {}
        entry["hooks"] = [ours]
        entries.append(entry)
        return _dump(data, eol, bom)

    return render


def plan(tool: str, home: Path, hook_command: list[str]) -> list[Change]:
    """Every change setup would make for `tool`. `hook_command` is the program
    that runs Key Box's pause check and its arguments; the tool's id is added at the end."""
    hook = [*hook_command, tool]
    base = tool_dir(tool, home)
    instruction = Change(
        tool, instruction_file(tool, home), "instruction", True, "", markdown_block(INSTRUCTION)
    )
    if tool == "claude-code":
        settings = base / "settings.json"
        return [
            instruction,
            Change(tool, settings, "keep-out rule", True, "permissions.deny", deny_rules(CLAUDE_DENY)),
            Change(
                tool, settings, "browser pause hook", True, "PreToolUse; exit code 2 blocks",
                command_hook("PreToolUse", hook, pause.claude_code_matcher()),
            ),
        ]
    if tool == "codex":
        return [
            Change(
                tool, instruction.path, "instruction", False,
                "unverified: global AGENTS.md in the Codex folder", instruction.render,
            ),
            Change(
                tool, base / "hooks.json", "browser pause hook", False,
                "unverified: file name, shape and tool names; Codex user hooks fail open",
                command_hook("PreToolUse", hook, pause.claude_code_matcher()),
            ),
        ]
    return [
        Change(
            tool, instruction.path, "instruction", True,
            "GEMINI.md, as in 1.2.1 docs/agents.md; Gemini CLI reads it too", instruction.render,
        ),
        Change(
            tool, base / "hooks.json", "browser pause hook", False,
            "unverified: file and shape; PreInvocation can terminate; user hooks fail open",
            command_hook("PreInvocation", hook, None),
        ),
    ]


# --- writing, with backups --------------------------------------------------


def _manifest_path(backup_dir: Path) -> Path:
    return backup_dir / "manifest.json"


def _load_manifest(backup_dir: Path) -> dict:
    try:
        return json.loads(_manifest_path(backup_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"format": 1, "files": []}


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.keybox-tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _save_manifest(backup_dir: Path, manifest: dict) -> None:
    _atomic_write(_manifest_path(backup_dir), json.dumps(manifest, indent=2).encode("utf-8"))


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _deny_list(data: dict) -> list:
    perms = data.get("permissions")
    deny = perms.get("deny") if isinstance(perms, dict) else None
    return deny if isinstance(deny, list) else []


def _hook_commands(data: dict) -> set[str]:
    hooks = data.get("hooks")
    found = set()
    for entries in hooks.values() if isinstance(hooks, dict) else []:
        for entry in entries if isinstance(entries, list) else []:
            for hook in entry.get("hooks", []) if isinstance(entry, dict) else []:
                if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                    found.add(_hook_line(hook))
    return found


def _added(path: Path, old: bytes | None, new: bytes) -> dict:
    """The JSON entries this write added: Key Box's own, to take out later."""
    if path.suffix != ".json":
        return {"deny": [], "hooks": []}
    before, after = _json(old)[0], _json(new)[0]
    return {"deny": [r for r in _deny_list(after) if r not in _deny_list(before)],
            "hooks": sorted(_hook_commands(after) - _hook_commands(before))}


def _plain(data: bytes) -> bytes:
    return data


def _is_ours(entry: dict, home: Path) -> bool:
    """Could setup have written this line of the list? The list is a plain file
    any program can edit, so undo trusts neither its paths nor its copies' names."""
    files = {change.path for tool in TOOLS for change in plan(tool, home, [])}
    return Path(entry["path"]) in files and re.fullmatch(r"\d+\.bak", entry["backup"] or "0.bak") is not None


def not_ours(backup_dir: Path, home: Path) -> list[str]:
    return [entry["path"] for entry in _load_manifest(backup_dir)["files"] if not _is_ours(entry, home)]


def to_undo(backup_dir: Path, home: Path) -> bool:
    """Is there anything `uninstall` could put back?"""
    return any(_is_ours(entry, home) for entry in _load_manifest(backup_dir)["files"])


def _write_changes(changes: list[Change], backup_dir: Path, seal: Callable[[bytes], bytes] = _plain) -> None:
    """Back up each file once (the first copy wins, so a second setup can't
    overwrite the original), note what Key Box wrote and added, then write it."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(backup_dir)
    by_path: dict[Path, list[Change]] = {}
    for change in changes:
        by_path.setdefault(change.path, []).append(change)
    for path, group in by_path.items():
        old = _read(path)
        new = old
        for change in group:
            try:
                new = change.render(new)
            except ConnectError as exc:
                raise ConnectError(f"{path.name} is {exc}") from None
        if new == old:
            continue
        entry = next((e for e in manifest["files"] if e["path"] == str(path)), None)
        if entry is None:
            entry = {"tool": group[0].tool, "path": str(path), "existed": old is not None, "backup": None,
                     "edited": False, "ours": {"deny": [], "hooks": []}}
            if old is not None:
                name = f"{len(manifest['files']) + 1}.bak"
                _atomic_write(backup_dir / name, seal(old))
                entry["backup"] = name
            manifest["files"].append(entry)
        elif _sha(old) != entry["written"]:
            entry["edited"] = True  # changed since setup wrote it: the backup alone would lose that
        added = _added(path, old, new)
        for part in ("deny", "hooks"):
            entry["ours"][part] += [x for x in added[part] if x not in entry["ours"][part]]
        entry["written"] = _sha(new)
        _save_manifest(backup_dir, manifest)
        _atomic_write(path, new)


def _drop_block(text: str) -> str:
    """The text without Key Box's marked block and the blank line setup put before it."""
    start, end = text.find(BEGIN), text.find(END)
    if start == -1 or end < start:
        return text
    before, after = text[:start], text[end + len(END):]
    after = after[1:] if after.startswith("\n") else after
    if before.endswith("\n\n"):
        before = before[:-1]
    elif not before:
        after = after.lstrip("\n")
    return before + after


def _drop_entries(data: dict, ours: dict, original: dict) -> dict:
    """The settings without Key Box's own entries, and without a section Key
    Box made that is now empty."""
    perms = data.get("permissions")
    if isinstance(perms, dict) and isinstance(perms.get("deny"), list):
        perms["deny"] = [rule for rule in perms["deny"] if rule not in ours["deny"]]
    hooks = data.get("hooks")
    for event, entries in (hooks.items() if isinstance(hooks, dict) else []):
        if not isinstance(entries, list):
            continue
        kept = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                left = [h for h in entry["hooks"]
                        if not (isinstance(h, dict) and isinstance(h.get("command"), str)
                                and _hook_line(h) in ours["hooks"])]
                if not left and entry["hooks"]:
                    continue  # the entry held only Key Box's hook
                entry["hooks"] = left
            kept.append(entry)
        hooks[event] = kept
    for top in ("permissions", "hooks"):
        section, old = data.get(top), original.get(top)
        if not isinstance(section, dict):
            continue
        for key in list(section):
            if section[key] in ([], {}) and not (isinstance(old, dict) and key in old):
                del section[key]
        if not section and top not in original:
            del data[top]
    return data


def _without_ours(path: Path, current: bytes, original: bytes | None, ours: dict) -> bytes | None:
    """`current` with only Key Box's parts taken out; None if nothing is left."""
    if path.suffix == ".json":
        data, eol, bom = _json(current)
        data = _drop_entries(data, ours, _json(original)[0])
        return _dump(data, eol, bom) if data else None
    text, eol, bom = _text(current)
    text = _drop_block(text.replace("\r\n", "\n"))
    return _bytes(text, eol, bom) if text.strip() else None


def restore(backup_dir: Path, home: Path, tools: set[str] | None = None,
            unseal: Callable[[bytes], bytes] = _plain) -> list[Path]:
    """Undo setup for `tools` (or all). A file still exactly as setup wrote it
    is put back byte for byte, or deleted if setup created it. A file changed
    since keeps the change and loses only Key Box's parts; one Key Box can no
    longer read is left as it is, with its backup kept. A file deleted since
    stays deleted. A copy that can't be opened: only Key Box's parts go.
    Returns the paths handled."""
    manifest = _load_manifest(backup_dir)
    manifest["files"] = [entry for entry in manifest["files"] if _is_ours(entry, home)]
    done, kept = [], []
    for entry in reversed(manifest["files"]):
        if tools is not None and entry["tool"] not in tools:
            kept.insert(0, entry)
            continue
        path = Path(entry["path"])
        original, edited = None, entry["edited"]
        if entry["existed"]:
            try:
                original = unseal((backup_dir / entry["backup"]).read_bytes())
            except (OSError, TypeError):
                original, edited = b"", True
        current = _read(path)
        if current is None or current == original:
            pass  # deleted since, or never written: nothing of Key Box's is there
        elif not edited and _sha(current) == entry["written"]:
            if original is None:
                path.unlink()
            else:
                _atomic_write(path, original)
                if path.read_bytes() != original:
                    raise ConnectError(f"{path} did not restore exactly")
        else:
            try:
                new = _without_ours(path, current, original, entry["ours"])
            except ConnectError:
                kept.insert(0, entry)
                continue
            if new is None and original is None:
                path.unlink()
            elif new != current:
                _atomic_write(path, new or b"")
        done.append(path)
    for entry in manifest["files"]:
        if entry not in kept and entry["backup"]:
            (backup_dir / entry["backup"]).unlink(missing_ok=True)
    if kept:
        _save_manifest(backup_dir, {"format": 1, "files": kept})
    else:
        _manifest_path(backup_dir).unlink(missing_ok=True)
    return done


def left_alone(backup_dir: Path) -> list[Path]:
    """After `restore`: the files it couldn't read, so Key Box's parts are still in them."""
    return [Path(entry["path"]) for entry in _load_manifest(backup_dir)["files"]]


def uninstall(backup_dir: Path, home: Path, unseal: Callable[[bytes], bytes] = _plain) -> list[Path]:
    return restore(backup_dir, home, None, unseal)


# --- setup ------------------------------------------------------------------


def connect(
    home: Path,
    ticked: set[str],
    backup_dir: Path,
    hook_command: list[str],
    *,
    allow_unverified: bool = False,
    seal: Callable[[bytes], bytes] = _plain,
    unseal: Callable[[bytes], bytes] = _plain,
) -> list[Outcome]:
    """Connect each ticked tool that was found. Every tool not connected gets
    exactly one line to paste."""
    found = detect(home)
    outcomes = []
    for tool in TOOLS:
        if not found[tool]:
            outcomes.append(Outcome(tool, "not found", paste(tool, home)))
            continue
        if tool not in ticked:
            outcomes.append(Outcome(tool, "left alone", paste(tool, home)))
            continue
        changes = plan(tool, home, hook_command)
        writing = [c for c in changes if c.verified or allow_unverified]
        skipped = tuple(c.what for c in changes if c not in writing) + NOT_AVAILABLE.get(tool, ())
        if not writing:
            outcomes.append(Outcome(tool, "needs paste", paste(tool, home), skipped, "unverified"))
            continue
        try:
            _write_changes(writing, backup_dir, seal)
        except (ConnectError, OSError) as exc:
            restore(backup_dir, home, {tool}, unseal)
            outcomes.append(Outcome(tool, "needs paste", paste(tool, home), skipped, str(exc)))
            continue
        outcomes.append(Outcome(tool, "connected", None, skipped))
    return outcomes
