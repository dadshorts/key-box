"""A stranger's first hour with Key Box, on a clean Windows PC.

    python tests/stranger/walk.py zip FOLDER_OR_ZIP     (the README's three steps)
    python tests/stranger/walk.py click FOLDER_OR_ZIP   (double-click install.cmd, nothing unblocked)
    python tests/stranger/walk.py fork FOLDER           (a git clone)
    python tests/stranger/walk.py update FOLDER OLD_ZIP (from Key Box 1.2.1, with a key in its box)

Follows README.md and nothing else: install, setup, add a key, use it, refuse
it, move a .env file in, the git guard, the daily check, install again,
uninstall, install again. Then it looks on the disk for every key it used.

Only for a throwaway machine: it refuses to start where a box already is. The
keys are made up. Windows Hello and the person's hands are played by
stand_in.py, which says what that can't show.
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import winreg
import zipfile
from pathlib import Path

LOCAL = Path(os.environ["LOCALAPPDATA"])
PROGRAM, BOX = LOCAL / "Programs" / "KeyBox", LOCAL / "KeyBox"
VENV_SITE = PROGRAM / "venv" / "Lib" / "site-packages"
WORK = Path(os.environ["SYSTEMDRIVE"] + "\\") / "stranger"
SHOP, SECOND = WORK / "corner-bookshop", WORK / "second-shop"
TASK = f"KeyBox Check ({os.environ['USERNAME']})"
ONE = "made-up-demo-key-8842-blue-kite-Qx7"
TWO = "made-up-demo-key-5519-red-boat-Zp3"
MOVED = "made-up-moved-key-7310-green-hat-Lm9"
OPENAI = "sk-proj-" + "MadeUpKeyThatOpensNothing0123456789" * 3
MARK = "[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://codeload.github.com/\r\n"
results: list[tuple[bool, str]] = []


def check(what: str, ok: object, detail: str = "") -> bool:
    results.append((bool(ok), what))
    print(f"  {'ok   ' if ok else 'WRONG'} {what}", flush=True)
    if not ok and detail:
        print("        | " + detail.strip().replace("\n", "\n        | "), flush=True)
    return bool(ok)


def title(text: str) -> None:
    print(f"\n== {text}", flush=True)


def fresh_env() -> dict[str, str]:
    """What a new PowerShell window gets: PATH read again from the registry."""
    paths = []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        with winreg.OpenKey(root, sub) as key:
            try:
                paths.append(winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(key, "Path")[0]))
            except FileNotFoundError:
                pass
    # setup-python puts its Python on this job's PATH only, where a person's installer writes it for good
    here = str(Path(sys.executable).parent)
    return {**os.environ, "PATH": ";".join([here, *reversed(paths)])}


def ps(command: str, folder: Path = WORK, timeout: float = 90, stdin: str = "") -> subprocess.CompletedProcess:
    line = ["powershell.exe", "-NoProfile", "-Command", command + "; exit $LASTEXITCODE"]
    child = subprocess.Popen(line, cwd=folder, env=fresh_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, errors="replace")
    try:
        out, err = child.communicate(stdin, timeout)
    except subprocess.TimeoutExpired:  # with everything it started, or its windows stay open
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
        out, err = child.communicate()
        err += f"\nNO END after {timeout:.0f} s: {command}"
    done = subprocess.CompletedProcess(line, child.returncode, out, err)
    done.text = done.stdout + done.stderr
    return done


def plan(**answers: list[str]) -> None:
    (WORK / "plan.json").write_text(json.dumps(answers), encoding="utf-8")
    (WORK / "seen.jsonl").write_text("", encoding="utf-8")


def seen(kind: str = "") -> list[dict]:
    lines = [json.loads(line) for line in (WORK / "seen.jsonl").read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if not kind or line["kind"] == kind]


def play_the_person() -> None:
    shutil.copy(Path(__file__).with_name("stand_in.py"), VENV_SITE / "sitecustomize.py")
    (VENV_SITE / "stranger.txt").write_text(str(WORK), encoding="utf-8")


def copy_text(text: str) -> None:
    subprocess.run(["clip.exe"], input=text.encode("ascii"), check=True)


def clipboard() -> str:
    return ps("Get-Clipboard -Raw").stdout.strip()


def git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    who = ["-c", "user.name=Stranger", "-c", "user.email=stranger@example.test"]
    return subprocess.run(["git", *who, *args], cwd=folder, env=fresh_env(), capture_output=True, text=True,
                          errors="replace")


def still_running() -> list[str]:
    done = ps("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*-m keybox*' -and "
              "$_.Name -like 'python*' } | ForEach-Object { \"$($_.ProcessId) $($_.CreationDate) $($_.CommandLine)\" }")
    return done.stdout.split("\n") if done.stdout.strip() else []


def leaked(places: list[Path], needles: list[str]) -> list[str]:
    """Files that hold a made-up key in the clear, in any of the ways Windows writes text."""
    wanted = [(n, n.encode(form)) for n in needles for form in ("utf-8", "utf-16-le")]
    found = []
    for place in places:
        for path in ([place] if place.is_file() else place.rglob("*")):
            try:
                data = path.read_bytes() if path.is_file() and path.stat().st_size < 50_000_000 else b""
            except OSError:
                continue
            found += [f"{path}: {name[:16]}..." for name, raw in wanted if raw in data]
    return found


def unpack(how: str, source: Path) -> Path:
    if how == "fork":
        return source
    zipped = source
    if source.is_dir():
        raise SystemExit("give the zip GitHub makes")
    target = WORK / "Downloads" / "keybox-main (1)"  # a second download: a space and brackets
    target.mkdir(parents=True)
    zipped = target.parent / "keybox-main.zip"
    shutil.copy(source, zipped)
    Path(f"{zipped}:Zone.Identifier").write_text(MARK, newline="")
    with zipfile.ZipFile(zipped) as names:
        count = sum(not n.is_dir() for n in names.infolist())
    # Explorer's own "Extract All", which is what carries the mark over
    ps(f"$s = New-Object -ComObject Shell.Application; "
       f"$s.NameSpace('{target}').CopyHere($s.NameSpace('{zipped}').Items(), 20)")
    until = time.time() + 60
    while sum(p.is_file() for p in target.rglob("*")) < count and time.time() < until:
        time.sleep(1)
    top = next(p for p in target.iterdir() if p.is_dir())
    check(f"all {count} files came out of the zip", sum(p.is_file() for p in top.rglob("*")) == count)
    marked = os.path.exists(f"{top / 'install.ps1'}:Zone.Identifier")
    check("the unzipped files carry Windows' came-from-the-internet mark", marked)
    raw = (top / "install.cmd").read_bytes()
    check("install.cmd has Windows line ends in the zip", b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""))
    shutil.rmtree(top / "design", ignore_errors=True)  # private: not in the public copy
    return top


def install(how: str, repo: Path) -> subprocess.CompletedProcess:
    if how == "zip":
        ps("Get-ChildItem -Recurse | Unblock-File", repo)
    if how == "click":
        return ps("cmd.exe /c install.cmd", repo, 600, "\n")
    return ps("powershell -ExecutionPolicy Bypass -File install.ps1", repo, 600)


def update(repo: Path, old_zip: Path) -> int:
    """From 1.2.1, which had other packages, another scheduled task and another way to make a box."""
    phrase = "made-up phrase for a test box"
    title("Key Box 1.2.1, with a box and a key in it")
    with zipfile.ZipFile(old_zip) as files:
        files.extractall(WORK / "old")
    old = next((WORK / "old").iterdir())
    done = install("fork", old)
    if not check("1.2.1 is installed", "keybox 1.2.1" in ps("keybox --version").stdout, done.text):
        return 1
    play_the_person()
    plan(ask_secret=[f"type: {phrase}"])
    done = ps("keybox init")
    check("it made a box", (BOX / "vault.kbx").exists(), done.text + json.dumps(seen()))
    SHOP.mkdir()
    (SHOP / "use_key.py").write_text("import os\nprint('It has', len(os.environ['DEMO_ONE_KEY']), 'characters')\n")
    (SHOP / ".env").write_text("DEMO_ONE_KEY=keybox:DEMO_ONE_KEY\n")
    git(SHOP, "init", "-q")
    for name, value in (("DEMO_ONE_KEY", ONE), ("PAYMENTS_API_KEY", MOVED)):
        plan(ask_secret=[f"type: {value}"])
        done = ps(f"keybox add {name}", SHOP)
        check(f"{name} is in it", name in ps("keybox list").stdout, done.text + json.dumps(seen()))
    ps("keybox guard install", SHOP)
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("1.2.1 gives a command its key", f"It has {len(ONE)} characters" in done.stdout, done.text + json.dumps(seen()))

    title("Update it, as the README says")
    held = {path.name: path.read_bytes() for path in BOX.iterdir() if path.name in ("vault.kbx", "meta.json", "guard.idx")}
    done = install("zip", repo)
    print(done.text)
    check("the installer finished", "DONE. Key Box" in done.stdout, done.text)
    check("it is the new version", "keybox 1.2.1" not in (now := ps("keybox --version").text) and "keybox 1." in now, now)
    check("the box's files are untouched", all((BOX / n).read_bytes() == data for n, data in held.items()))
    names = ps("schtasks /Query /FO CSV /NH | Select-String KeyBox").stdout
    check("one daily check, under the new name", names.count("KeyBox Check") >= 1 and '\\KeyBox Check"' not in names, names)
    play_the_person()
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("the key opens, with one Windows Hello", f"It has {len(ONE)} characters" in done.stdout
          and len(seen("hello")) == 1, done.text + json.dumps(seen()))
    check("both keys are still listed", all(n in ps("keybox list").stdout for n in ("DEMO_ONE_KEY", "PAYMENTS_API_KEY")))
    (SHOP / "config.js").write_text(f"const key = '{ONE}'\n")
    git(SHOP, "add", "config.js")
    done = git(SHOP, "commit", "-m", "oops")
    check("the old git guard still stops a key", done.returncode != 0 and "BLOCKED" in done.stdout + done.stderr,
          done.stdout + done.stderr)
    copy_text(TWO)
    plan()
    done = ps("keybox replace DEMO_ONE_KEY", SHOP)
    plan()
    used = ps("keybox run -- python use_key.py", SHOP)
    check("an old key can be replaced", f"It has {len(TWO)} characters" in used.stdout, done.text + used.text)

    title("Windows Hello is reset: the phrase from 1.2.1 opens the box")
    for path in WORK.glob("hello-*"):
        path.unlink()
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("without Windows Hello's key nothing opens", done.returncode != 0 and "It has" not in done.text, done.text)
    plan(ask_secret=["type: not the right phrase"])
    done = ps("keybox init --repair-hello")
    check("a wrong phrase opens nothing", done.returncode != 0, done.text + json.dumps(seen()))
    plan(ask_secret=[f"type: {phrase}"])
    done = ps("keybox init --repair-hello")
    check("the right one turns it back on", done.returncode == 0, done.text + json.dumps(seen()))
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("the key is there again", f"It has {len(TWO)} characters" in done.stdout, done.text + json.dumps(seen()))
    return 0


def main() -> int:
    how, source = sys.argv[1], Path(sys.argv[2]).resolve()
    if BOX.exists() or PROGRAM.exists():
        print("Stopped: Key Box is already on this PC. This test is for a throwaway machine.")
        return 2
    WORK.mkdir()
    if how == "update":
        return update(source, Path(sys.argv[3]).resolve())
    home = Path.home()
    claude = home / ".claude"
    claude.mkdir(exist_ok=True)
    before = {claude / "settings.json": b'{\r\n  "model": "sonnet"\r\n}\r\n', claude / "CLAUDE.md": b"# My rules\r\nBe kind.\r\n"}
    for path, data in before.items():
        path.write_bytes(data)
    path_before = ps("[Environment]::GetEnvironmentVariable('Path','User')").stdout.strip()

    title(f"Install ({how})")
    repo = unpack(how, source)
    started = time.time()
    done = install(how, repo)
    print(done.text)
    if not check(f"the installer finished ({time.time() - started:.0f} s)", "DONE. Key Box" in done.stdout, done.text):
        return 1
    check("it says to run keybox setup next", "keybox setup" in done.stdout)
    version = ps("keybox --version")
    check("`keybox` works in a new window", version.stdout.startswith("keybox 1."), version.text)
    check("the program holds nothing of the download's path (it can be deleted)",
          not [p for p in leaked([PROGRAM], [str(repo)]) if "direct_url" not in p and "RECORD" not in p],
          "\n".join(leaked([PROGRAM], [str(repo)])))
    none = ps("keybox list")
    check("before setup it says what to do", none.returncode == 4 and "keybox setup" in none.text, none.text)

    title("Setup with no Windows Hello on this PC (the real check, nothing played)")
    bare = ps("keybox setup")
    check("one plain line, nothing made", bare.returncode != 0 and "Windows Hello isn't set up" in bare.text
          and not (BOX / "vault.kbx").exists(), bare.text)
    print("        open windows:", ps("Get-Process | Where-Object MainWindowTitle | ForEach-Object "
                                      "{ \"$($_.ProcessName): $($_.MainWindowTitle)\" }").stdout.split("\n"))
    # GitHub's ARM machine has Windows' own "Microsoft account" screen, then Search, over everything; a person has closed them
    for name in ("SystemSettings.exe", "WWAHost.exe", "ApplicationFrameHost.exe", "SearchHost.exe",
                 "StartMenuExperienceHost.exe"):
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)

    title("Setup")
    play_the_person()
    plan()
    done = ps("keybox setup")
    print(done.text)
    if not check("setup finished", done.returncode == 0 and "Ready." in done.text, done.text + json.dumps(seen())):
        return 1
    check("the box is there", (BOX / "vault.kbx").exists())
    check("Windows Hello was asked three times at most", len(seen("hello")) <= 3, json.dumps(seen("hello")))
    check("every window came to the front", all(w["has_focus"] for w in seen() if "has_focus" in w), json.dumps(seen()))
    check("Claude Code's settings point at Key Box", b"keybox" in (claude / "CLAUDE.md").read_bytes())
    task = subprocess.run(["schtasks", "/Query", "/TN", TASK, "/XML"], capture_output=True, text=True)
    check("the daily check is in Task Scheduler", task.returncode == 0 and "pythonw.exe" in task.stdout, task.stderr)

    title("Add a made-up key, and use it")
    for folder in (SHOP, SECOND):
        folder.mkdir()
        (folder / "use_key.py").write_text("import os\nprint('It has', len(os.environ['DEMO_ONE_KEY']), 'characters')\n")
        (folder / "leak_key.py").write_text("import os\nprint('The key is', os.environ['DEMO_ONE_KEY'])\n")
        git(folder, "init", "-q")
    copy_text(ONE)
    plan()
    done = ps("keybox add DEMO_ONE_KEY --expires +13d", SHOP)
    print(done.text)
    check("the key was added", done.returncode == 0 and "Saved DEMO_ONE_KEY" in done.text, done.text + json.dumps(seen()))
    check("the window kept itself out of screenshots", all(w["hidden"] for w in seen("keychange")), json.dumps(seen()))
    check("the clipboard no longer holds the key", ONE not in clipboard())
    check("the project's .env holds a pointer, not the key",
          (SHOP / ".env").exists() and "DEMO_ONE_KEY=keybox:DEMO_ONE_KEY" in (SHOP / ".env").read_text())
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("a command got the key", f"It has {len(ONE)} characters" in done.stdout, done.text + json.dumps(seen()))
    check("one window, one Windows Hello", len(seen("moment")) == 1 and len(seen("hello")) == 1, json.dumps(seen()))
    print("        window said:", *(w["says"] for w in seen("moment")))
    plan()
    done = ps("keybox run -- python leak_key.py", SHOP)
    check("a printed key shows as ****", "The key is ****" in done.stdout and ONE not in done.text, done.text)
    plan(moment=["esc"])
    done = ps("keybox run -- python use_key.py", SHOP)
    check("Esc means no: nothing ran, exit code 2", done.returncode == 2 and "It has" not in done.text, done.text)
    plan(hello=["no"])
    done = ps("keybox run -- python use_key.py", SHOP)
    check("Windows Hello cancelled: nothing ran, exit code 5", done.returncode == 5 and "It has" not in done.text, done.text)
    (SECOND / ".env").write_text("DEMO_ONE_KEY=keybox:DEMO_ONE_KEY\n")
    plan()
    done = ps("keybox run -- python use_key.py", SECOND)
    check("another project: the look-closely window, its name typed", "characters" in done.stdout
          and [w["odd"] for w in seen("moment")] == [True], done.text + json.dumps(seen()))

    title("A real service refuses a made-up key")
    copy_text(OPENAI)
    plan(keychange=["yes, then esc"])  # the window stays open for another paste
    done = ps("keybox add OPENAI_API_KEY", SHOP)
    check("OpenAI was reached and refused it", done.returncode != 0 and "OpenAI refused the key" in done.text, done.text)
    check("a refused key is not in the box", "OPENAI_API_KEY" not in ps("keybox list").stdout)

    title("Replace it")
    copy_text(TWO)
    plan()
    done = ps("keybox replace DEMO_ONE_KEY", SHOP)
    print(done.text)
    plan()
    used = ps("keybox run -- python use_key.py", SHOP)
    check("the new key is the one used", f"It has {len(TWO)} characters" in used.stdout, done.text + used.text + json.dumps(seen()))

    title("Move a .env file in")
    (SHOP / "old.env").write_text(f"# settings\nPLAIN=2\nPAYMENTS_API_KEY={MOVED}\n")
    plan()
    done = ps("keybox migrate old.env --yes", SHOP)
    text = (SHOP / "old.env").read_text()
    check("the key moved, the plain line stayed", MOVED not in text and "PLAIN=2" in text and "keybox:" in text, done.text)
    plan()
    done = ps("keybox migrate --cleanup", SHOP)
    check("the backup was deleted", done.returncode == 0, done.text + json.dumps(seen()))

    title("The git guard")
    (SHOP / "config.js").write_text(f"const key = '{TWO}'\n")
    git(SHOP, "add", "config.js")
    done = git(SHOP, "commit", "-m", "oops")
    check("a commit with the key in it is stopped", done.returncode != 0 and "BLOCKED" in done.stdout + done.stderr
          and TWO not in done.stdout + done.stderr, done.stdout + done.stderr)
    git(SHOP, "rm", "-q", "--cached", "config.js")
    (SHOP / "config.js").unlink()
    git(SHOP, "add", "use_key.py")
    done = git(SHOP, "commit", "-m", "fine")
    check("a clean commit goes through", done.returncode == 0, done.stdout + done.stderr)

    title("The daily check, started by Task Scheduler")
    plan()
    subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True)
    until = time.time() + 40
    while not seen("notify") and time.time() < until:
        time.sleep(1)
    check("its notice opened", seen("notify"), json.dumps(seen()))
    until = time.time() + 20
    while (left := still_running()) and time.time() < until:
        time.sleep(1)
    check("OK closed it, and it's marked as shown today", not left and (BOX / "daily.json").exists(),
          json.dumps(seen()) + "\n" + "\n".join(left))

    title("The README's 15-minute check, scripts\\acceptance_windows.ps1")
    plan(moment=["esc"], hello=["yes"] * 5 + ["no"])  # A1, A2, A3 twice, A4, then A5 cancels Windows Hello
    says = ["", "", "", "", "", "y", "y", "", "y", "", "", "", "", "n", "", "y", ""]
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", r"scripts\acceptance_windows.ps1"],
        cwd=repo, env=fresh_env(), input="\n".join(says) + "\n", capture_output=True, text=True, errors="replace", timeout=400)
    print(done.stdout)
    check("no step failed", done.returncode == 0 and "No failures." in done.stdout and "Extra checks: all ok." in done.stdout,
          done.stderr + json.dumps(seen()))
    check("it took its own test key out again", "KEYBOX_ACCEPT_TEST_KEY" not in ps("keybox list").stdout)

    title("Install again, on top")
    held = {name: (BOX / name).read_bytes() for name in ("vault.kbx", "guard.idx")}
    done = install(how, repo)
    check("the installer finished", "DONE. Key Box" in done.stdout, done.text)
    check("the vault file is untouched", all((BOX / n).read_bytes() == data for n, data in held.items()))
    play_the_person()
    plan()
    check("the key still opens", "characters" in ps("keybox run -- python use_key.py", SHOP).stdout, json.dumps(seen()))

    title("Uninstall")
    until = time.time() + 20
    while (left := still_running()) and time.time() < until:
        time.sleep(1)
    check("nothing of Key Box is still running", not left, "\n".join(left))
    held = {name: (BOX / name).read_bytes() for name in ("vault.kbx", "meta.json", "guard.idx")}
    done = ps(r"powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -Yes", repo)
    check("the uninstaller finished", "DONE. The Key Box program is removed." in done.stdout, done.text)
    check("the program folder is gone", not PROGRAM.exists())
    check("the keys stayed", all((BOX / n).read_bytes() == data for n, data in held.items()))
    check("the AI tool's settings are back, byte for byte", all(p.read_bytes() == d for p, d in before.items()))
    gone = subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True)
    check("the daily check is gone", gone.returncode != 0)
    after = ps("[Environment]::GetEnvironmentVariable('Path','User')").stdout.strip()
    check("PATH is as it was", after == path_before, f"before: {path_before}\nafter:  {after}")

    title("Install once more, and open the same box")
    done = install(how, repo)
    play_the_person()
    plan()
    done = ps("keybox run -- python use_key.py", SHOP)
    check("the key from before is still there", f"It has {len(TWO)} characters" in done.stdout, done.text + json.dumps(seen()))

    title("Take the keys out")
    for name, extra in (("DEMO_ONE_KEY", "--forget"), ("PAYMENTS_API_KEY", "--forget")):
        plan()
        done = ps(f"keybox remove {name} {extra}", SHOP)
        check(f"{name} removed", name not in ps("keybox list").stdout, done.text + json.dumps(seen()))

    title("Is any key lying around in the clear?")
    places = [BOX, PROGRAM, SHOP, SECOND, home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "PowerShell",
              Path(os.environ["TEMP"]), LOCAL / "Temp", claude, WORK / "seen.jsonl"]
    found = leaked(places, [ONE, TWO, MOVED, OPENAI])
    check("none, in the box, the projects, the program, the temp folders or the PowerShell history", not found, "\n".join(found))
    return 0


if __name__ == "__main__":
    ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    code = main()
    wrong = [what for ok, what in results if not ok]
    lines = [f"**{len(results) - len(wrong)} of {len(results)} checks passed.**", *(f"- WRONG: {what}" for what in wrong)]
    print("\n" + "\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
    sys.exit(code or bool(wrong))
