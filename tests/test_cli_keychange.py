"""Add, replace and remove through the CLI, on the fakes and the local stub.

WORK-04, WORK-05, WORK-08, WORK-09, WORK-10, SEC-03, SEC-05, SEC-11, SEC-13,
SEC-14, UX-05, UX-07, and the pause of the AI's browser tools (T12) for the
whole key change. Every key here is fake; the stub stands in for the service.
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN
from transcript_scan import FORMS, LAST4, Hit, forms

from keybox import errors, keyflows
from keybox.core import keychange, moment, pause, pointers, services
from keybox.core.vault import Vault

PY = sys.executable
NEW_KEY = "sk-test-FAKE-9876543210zyxwvutsrqponm9c1e"
THIRD_KEY = "sk-test-FAKE-third-aaaaaaaaaaaaaaaa77aa"


@pytest.fixture
def ai(box, tmp_path, monkeypatch):
    """Claude Code asks, from inside a project folder."""
    folder = tmp_path / "corner-bookshop"
    folder.mkdir()
    (folder / ".git").mkdir()
    monkeypatch.chdir(folder)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.requests.clear()
    box.folder = folder
    return box


def scan_text(text, values):
    """transcript_scan's five forms plus the last four, on one text."""
    data = text.encode("utf-8")
    hits = []
    for label, value in values.items():
        table = forms(value)
        hits += [Hit("text", label, form) for form in FORMS if any(b in data for b in table[form])]
        if value[-4:].encode("utf-8") in data:
            hits.append(Hit("text", label, LAST4))
    return hits


def entry(box, name="OPENAI_API_KEY"):
    return Vault(box.dir).load_meta().entries.get(name)


def events(box, action=None):
    lines = [json.loads(line) for line in (box.dir / "audit.log").read_text().splitlines()]
    return [e for e in lines if action is None or e["action"] == action]


def signs(box):
    return len(box.plat.hello.sign_calls)


def add(box, value=FAKE_KEY, *flags):
    box.plat.ui.secrets.append(value)
    return box.cli("add", "OPENAI_API_KEY", *flags)


def everything_the_ai_saw(box, *outputs):
    return "\n".join([*outputs, (box.dir / "audit.log").read_text(), (box.dir / "meta.json").read_text()])


# --- WORK-04: add, start to finish -----------------------------------------------------


def test_work04_add_start_to_finish(ai, test_build):
    before = signs(ai)
    code, out, err = add(ai)
    assert code == 0, err
    job = ai.plat.ui.jobs[-1]
    assert job.kind == keychange.ADD and job.link == services.get("openai").key_page  # built-in list
    assert job.sentence() == "Claude Code wants to add your OpenAI key as OPENAI_API_KEY for corner-bookshop."
    assert ai.plat.ui.paste_lines == [f"{FAKE_KEY[:4]} \u2026 {FAKE_KEY[-4:]}\nPasted {len(FAKE_KEY)} characters. It looks like an OpenAI key."]
    assert signs(ai) - before == 1  # one Hello
    assert test_build.holds(FAKE_KEY)  # tested with the service, test first
    saved = entry(ai)
    assert saved.tested == "works" and saved.service == "openai"  # repair 3: no last four in meta
    assert ai.plat.ui.clipboard_cleared == 1
    assert (ai.folder / ".env").read_text() == "OPENAI_API_KEY=keybox:OPENAI_API_KEY\n"  # amendment 2
    assert out.startswith("Saved OPENAI_API_KEY. It works.")
    # the project's first run is everyday (decision 5)
    code, _, err = ai.cli("run", "--", PY, "-c", "pass")
    assert code == 0, err
    assert moment.decide(ai.plat.ui.requests[-1]).kind == moment.EVERYDAY
    hits = scan_text(everything_the_ai_saw(ai, out, err), {"OPENAI_API_KEY": FAKE_KEY})
    assert [h for h in hits if h.form != "last4"] == []
    assert not [h for h in scan_text(out + err, {"k": FAKE_KEY}) if h.form == "last4"]


def test_add_outside_a_project_saves_without_a_pointer(box, test_build, tmp_path, monkeypatch):
    (tmp_path / "Downloads").mkdir()  # a shared folder is not a project
    monkeypatch.chdir(tmp_path / "Downloads")
    box.plat.ui.secrets.append(FAKE_KEY)
    assert box.cli("add", "OPENAI_API_KEY")[0] == 0
    assert not Path(".env").exists() and entry(box).folders == []


# --- WORK-05: the "if not" paths -------------------------------------------------------


def test_work05_a_wrong_shape_is_said_before_any_approval(ai, test_build):
    before = signs(ai)
    ai.plat.ui.secrets += ["sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaaaa", FAKE_KEY]
    assert ai.cli("add", "OPENAI_API_KEY")[0] == 0
    assert "doesn't look like an OpenAI key" in ai.plat.ui.paste_lines[0]
    assert signs(ai) - before == 1  # the wrong paste never reached Hello
    assert not test_build.holds("sk-ant-api03")  # and was never sent anywhere


# Decided in the build, 18 Dec 2026 ET: the shape check warns, the key test decides.
def test_work05_a_wrong_shape_can_be_tested_anyway_and_the_service_decides(ai, test_build):
    odd = "sk-ant-api03-FAKE-newshape-cccccccccccccccc"  # a new OpenAI key shape, say
    test_build.keys.add(odd)
    ai.plat.ui.test_anyway = True
    code, out, err = add(ai, odd)
    assert code == 0, err
    assert ai.plat.ui.paste_lines[0].endswith("Paste again, or press Enter to test it anyway.")
    assert test_build.holds(odd) and entry(ai).tested == "works"


def test_work05_a_wrong_shape_tested_anyway_and_refused_is_never_saved(ai, test_build):
    ai.plat.ui.test_anyway = True
    code, _, err = add(ai, "sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert code == errors.EXIT_ERROR and "refused the key you pasted" in err
    assert entry(ai) is None


def test_work05_a_key_the_service_refuses_is_never_saved(ai, test_build):
    revoked = "sk-test-FAKE-revoked-bbbbbbbbbbbbbbbbbb"
    code, out, err = add(ai, revoked)
    assert code == errors.EXIT_ERROR and out == ""
    assert err.strip() == ("keybox: OpenAI refused the key you pasted, so nothing was saved. "
                           "Next: make a new key, then ask again.")
    assert entry(ai) is None and revoked not in ai.files_text()
    assert ai.plat.ui.results == ["OpenAI refused this key. Nothing was saved. Copy the right key and paste again."]
    assert not (ai.folder / ".env").exists()


def test_work05_refused_then_the_right_key_needs_a_second_yes(ai, test_build):
    before = signs(ai)
    ai.plat.ui.secrets += ["sk-test-FAKE-revoked-bbbbbbbbbbbbbbbbbb", FAKE_KEY]
    assert ai.cli("add", "OPENAI_API_KEY")[0] == 0
    assert signs(ai) - before == 2 and entry(ai).tested == "works"


def test_work05_offline_saves_not_tested_and_tests_at_first_use(ai, test_build):
    test_build.stop()  # OpenAI can't be reached
    code, out, _ = add(ai)
    assert code == 0 and "Key Box got no clear answer from OpenAI" in out
    assert entry(ai).tested == "not tested"
    test_build.start()
    import keybox.build as build

    build.STUB_BASE = test_build.base
    assert ai.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert entry(ai).tested == "works"
    assert [e["answer"] for e in events(ai, "test")][-1] == "works"


@pytest.mark.parametrize("answer, code", [("deny", errors.EXIT_DENIED), ("timeout", errors.EXIT_NO_ANSWER)])
def test_work05_esc_or_walking_away_saves_nothing(ai, test_build, answer, code):
    ai.plat.ui.answer = answer
    ai.plat.ui.secrets.append(FAKE_KEY)
    assert ai.cli("add", "OPENAI_API_KEY")[0] == code
    assert entry(ai) is None and not test_build.seen
    assert events(ai)[-1]["result"] == "denied"


def test_add_a_service_key_box_does_not_know_says_it_cannot_check(ai, test_build):
    ai.plat.ui.secrets.append("hunter2-FAKE-pass")
    code, out, _ = ai.cli("add", "ROUTER_ADMIN_PASSWORD", "--kind", "password")
    assert code == 0 and "can't check this one" in out
    assert "Use it once to see if it works." in out  # the owner, 21 Dec: what we can't check, we advise on
    assert ai.plat.ui.jobs[-1].link == "" and not test_build.seen
    assert entry(ai, "ROUTER_ADMIN_PASSWORD").tested == "can't check"


# --- WORK-08: replace, start to finish ------------------------------------------------------


@pytest.fixture
def swapping(ai, test_build):
    """OPENAI_API_KEY in the box and working; NEW_KEY made at the service too."""
    add(ai)
    test_build.keys.add(NEW_KEY)
    ai.plat.ui.results.clear()
    return ai


def test_work08_replace_start_to_finish(swapping, test_build):
    box = swapping
    before = signs(box)
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)  # you delete the old key
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    assert code == 0, err
    window = box.plat.ui.jobs[-1]
    assert window.kind == keychange.REPLACE and window.old_last4 == ""  # rp-k1, repair 3: name and date
    assert signs(box) - before == 1  # one yes covers the swap and both tests (SEC-03)
    saved = entry(box)
    assert saved.old_dead is not None and saved.old_state == ""
    assert saved.replaced is not None
    sealed = json.loads((box.dir / "vault.kbx").read_text())
    assert "retired" not in sealed  # the old copy is erased
    assert FAKE_KEY[-4:] in box.plat.ui.results[0] or "The old key is dead." in box.plat.ui.results[-1]
    assert box.plat.ui.results[-1].startswith("The old key is dead. Key Box erased its copy.")
    dead = events(box, "dead")[-1]
    assert dead["proof"] == "proven dead" and dead["which"] == "old"
    assert "4f2a" not in out and FAKE_KEY[-4:] not in out and NEW_KEY[-4:] not in out
    # the run after it uses the new key
    (box.folder / "show.py").write_text("import os; print(os.environ['OPENAI_API_KEY'] == %r)" % NEW_KEY)
    assert box.cli("run", "--", PY, "show.py")[1].strip() == "True"


def test_ux07_one_ask_gives_the_date_and_proven_dead(swapping, test_build):
    swapping.plat.ui.secrets.append(NEW_KEY)
    swapping.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    swapping.cli("replace", "OPENAI_API_KEY")
    item = json.loads(swapping.cli("list", "--json")[1])["items"][0]
    assert item["replaced"] and item["old_key"] == "proven dead" and item["old_key_dead"]
    assert FAKE_KEY[-4:] not in json.dumps(item) and NEW_KEY[-4:] not in json.dumps(item)


def test_the_old_key_is_kept_and_guarded_until_proven_dead(swapping, test_build):
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False  # never deleted
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    saved = entry(box)
    assert saved.old_state == "still works"
    assert "retired" in json.loads((box.dir / "vault.kbx").read_text())
    index = json.loads((box.dir / "guard.idx").read_text())["hashes"]
    assert "OPENAI_API_KEY (old)" in index  # the git guard still watches the old key
    assert box.plat.ui.results[-1].startswith("The old key, the one ending in "
                                              f"{FAKE_KEY[-4:]}, still works.")
    assert json.loads(box.cli("list", "--json")[1])["items"][0]["old_key"] == "still works"


# --- WORK-09: replace, broken on purpose ----------------------------------------------------------


def test_work09_cancel_before_the_yes_changes_nothing(swapping):
    box = swapping
    before = (box.dir / "vault.kbx").read_bytes()
    box.plat.ui.answer = "deny"
    assert box.cli("replace", "OPENAI_API_KEY")[0] == errors.EXIT_DENIED
    assert (box.dir / "vault.kbx").read_bytes() == before


def test_work09_deleting_the_new_key_puts_you_back_on_the_old(swapping, test_build):
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.on_watch = lambda: test_build.keys.discard(NEW_KEY)  # the wrong one deleted
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    saved = entry(box)
    assert saved.old_state == "" and saved.replaced is None
    (box.folder / "show.py").write_text("import os; print(os.environ['OPENAI_API_KEY'] == %r)" % FAKE_KEY)
    assert box.cli("run", "--", PY, "show.py")[1].strip() == "True"  # back on the old key
    assert box.plat.ui.results[-1].startswith(f"The new key ending in {NEW_KEY[-4:]} was refused, "
                                              f"so you're back on the one ending in {FAKE_KEY[-4:]}")
    assert NEW_KEY not in box.files_text()


def test_work09_a_third_key_deleted_says_the_old_one_still_works(swapping, test_build):
    box = swapping
    test_build.keys.add(THIRD_KEY)
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.on_watch = lambda: test_build.keys.discard(THIRD_KEY)
    box.cli("replace", "OPENAI_API_KEY")
    assert "still works. If you deleted a different key, that one is gone for good." in box.plat.ui.results[-1]
    assert entry(box).old_state == "still works"


def test_sec03_finishing_later_needs_a_new_yes(swapping, test_build):
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False
    box.cli("replace", "OPENAI_API_KEY")
    before = signs(box)
    box.plat.ui.watch_link = True
    box.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    code, out, err = box.cli("replace", "OPENAI_API_KEY")  # the old key is still kept: finish
    assert code == 0, err
    assert box.plat.ui.jobs[-1].kind == keychange.FINISH and signs(box) - before == 1
    assert entry(box).old_dead is not None


def test_the_watch_refuses_without_the_token_from_the_replace(swapping, test_build):
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False
    box.cli("replace", "OPENAI_API_KEY")
    with pytest.raises(errors.KeyboxError):
        keyflows._run_watch(box.plat, {"name": "OPENAI_API_KEY", "token": "guessed", "old": "x",
                                       "new": "y", "service": "openai"})


# --- WORK-10: remove, every path ----------------------------------------------------------------


def test_work10_remove_lists_folders_proves_dead_and_takes_the_pointer_out(ai, test_build):
    add(ai)
    assert ai.cli("run", "--", PY, "-c", "pass")[0] == 0
    (ai.folder / ".env").write_text("DEBUG=1\nOPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    ai.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    before = signs(ai)
    code, out, err = ai.cli("remove", "OPENAI_API_KEY")
    assert code == 0, err
    window = ai.plat.ui.jobs[-1]
    assert window.steps()[0].startswith("Used in corner-bookshop. Last used ")
    assert window.in_use and "Replace it instead?" in window.steps()[1]
    assert keychange.HOST_LINE in window.steps()
    assert signs(ai) - before == 1
    assert entry(ai) is None and FAKE_KEY not in ai.files_text()
    assert (ai.folder / ".env").read_text() == "DEBUG=1\n"  # amendment 2: Key Box took it out
    assert events(ai, "dead")[-1]["proof"] == "proven dead"
    assert out.startswith("OPENAI_API_KEY is dead at OpenAI and gone from Key Box (")


def test_work10_never_deleted_says_still_works_and_keeps_the_copy(ai, test_build):
    add(ai)
    code, out, err = ai.cli("remove", "OPENAI_API_KEY")
    assert code == errors.EXIT_ERROR and out == ""
    assert err.startswith("keybox: OPENAI_API_KEY still works at OpenAI, so Key Box kept it. Next:")
    assert entry(ai) is not None and (ai.folder / ".env").exists()


def test_work10_replace_it_instead_switches_flows(ai, test_build):
    add(ai)
    test_build.keys.add(NEW_KEY)
    ai.plat.ui.replace_instead = True
    ai.plat.ui.secrets.append(NEW_KEY)
    ai.plat.ui.watch_link = False
    code, out, err = ai.cli("remove", "OPENAI_API_KEY")
    assert code == 0, err
    assert [j.kind for j in ai.plat.ui.jobs[-2:]] == [keychange.REMOVE, keychange.REPLACE]
    assert entry(ai).replaced is not None  # repair 3: the four are no longer in meta


def test_work10_forget_on_this_pc_warns_and_needs_the_name_typed(ai, test_build):
    add(ai)
    ai.plat.ui.typed = "OPENAI_KEY"  # a wrong name: nothing happens
    assert ai.cli("remove", "OPENAI_API_KEY", "--forget")[0] == errors.EXIT_DENIED
    assert entry(ai) is not None
    ai.plat.ui.typed = None
    code, out, _ = ai.cli("remove", "OPENAI_API_KEY", "--forget")
    assert code == 0 and "It wasn't stopped at OpenAI" in out
    window = ai.plat.ui.jobs[-1]
    assert window.word == "OPENAI_API_KEY" and "doesn't stop it at OpenAI" in window.steps()[0]
    assert entry(ai) is None and not (ai.folder / ".env").read_text().strip()
    assert events(ai, "forget")[-1]["result"] == "allowed"
    assert FAKE_KEY not in (ai.dir / "vault.kbx.bak").read_text()  # no copy left behind


def test_remove_a_service_key_box_does_not_know_is_on_your_word(ai):
    ai.plat.ui.secrets.append("hunter2-FAKE-pass")
    ai.cli("add", "ROUTER_ADMIN_PASSWORD", "--kind", "password")
    code, out, _ = ai.cli("remove", "ROUTER_ADMIN_PASSWORD")
    assert code == 0 and "you told me" in out
    assert events(ai, "dead")[-1]["proof"] == "you told me"


# --- SEC-11, SEC-13, UX-05 -------------------------------------------------------------------


def test_sec11_the_ai_may_start_add_replace_remove_but_not_edit_undo_or_repair(ai, test_build):
    assert add(ai)[0] == 0  # Claude Code started it
    for argv in (["edit", "OPENAI_API_KEY"], ["migrate", "--undo"], ["init", "--repair-hello"]):
        code, _, err = ai.cli(*argv)
        assert code == errors.EXIT_ERROR and "for you only" in err, argv


def test_sec11_no_key_value_changes_without_the_paste_and_hello(swapping):
    box = swapping
    box.plat.hello.fail_sign = "cancelled"
    box.plat.ui.secrets.append(NEW_KEY)
    before = (box.dir / "vault.kbx").read_bytes()
    assert box.cli("replace", "OPENAI_API_KEY")[0] == errors.EXIT_UNLOCK_FAILED
    assert (box.dir / "vault.kbx").read_bytes() == before


def test_sec13_no_address_can_be_given_only_a_built_in_service(ai):
    ai.plat.ui.secrets.append(FAKE_KEY)
    for chosen in ("https://evil.example/keys", "evil"):
        code, _, err = ai.cli("add", "OPENAI_API_KEY", "--service", chosen)
        assert code == errors.EXIT_ERROR and "takes no address" in err
    assert ai.plat.ui.jobs == []


def test_ux05_hello_prompts_per_flow(ai, test_build):
    counts = {}
    before = signs(ai)
    add(ai)
    counts["add"] = signs(ai) - before
    test_build.keys.add(NEW_KEY)
    ai.plat.ui.secrets.append(NEW_KEY)
    ai.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    before = signs(ai)
    ai.cli("replace", "OPENAI_API_KEY")
    ai.cli("run", "--", PY, "-c", "pass")  # stop 5: the app run
    counts["replace"] = signs(ai) - before
    ai.plat.ui.on_watch = lambda: test_build.keys.discard(NEW_KEY)
    before = signs(ai)
    ai.cli("remove", "OPENAI_API_KEY")
    counts["remove"] = signs(ai) - before
    assert counts == {"add": 1, "replace": 2, "remove": 1}


# --- SEC-14: every approve, deny, test, proof and forget is logged, never a value ----------------


def test_sec14_every_event_has_a_line_and_no_value(ai, test_build):
    ai.plat.ui.answer = "deny"
    add(ai)
    ai.plat.ui.answer = "allow"
    ai.plat.ui.secrets.clear()
    add(ai)
    test_build.keys.add(NEW_KEY)
    ai.plat.ui.secrets.append(NEW_KEY)
    ai.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    ai.cli("replace", "OPENAI_API_KEY")
    ai.plat.ui.on_watch = None
    ai.cli("remove", "OPENAI_API_KEY", "--forget")
    seen = {(e["action"], e["result"]) for e in events(ai)}
    assert {("add", "denied"), ("add", "allowed"), ("test", "allowed"), ("replace", "allowed"),
            ("dead", "allowed"), ("forget", "allowed")} <= seen
    assert {e.get("answer") for e in events(ai, "test")} >= {"works", "dead"}
    hits = scan_text((ai.dir / "audit.log").read_text(), {"old": FAKE_KEY, "new": NEW_KEY})
    assert [h for h in hits if h.form != "last4"] == []


# --- the AI's browser and screen tools are paused for the whole change (T12) ------------------


def test_the_pause_marker_is_set_for_the_change_and_gone_after(ai, test_build):
    marker = pause.marker_path(ai.dir)
    seen = []
    real = ai.plat.ui.change_key

    def spying(job, unlock, after_yes):
        seen.append(pause.key_change_in_progress(marker))
        return real(job, unlock, after_yes)

    ai.plat.ui.change_key = spying
    assert add(ai)[0] == 0
    assert seen == [True] and not pause.markers(marker)


def test_with_the_pause_setting_off_the_pause_ends_after_the_yes(ai, test_build):
    ai.plat.ui.typed = None
    code, out, err = ai.cli("setting", "pause-ai-browser", "off")
    assert code == 0, err
    assert ai.plat.ui.jobs[-1].word == "pause-ai-browser"  # amendment 5: the name typed first
    marker = pause.marker_path(ai.dir)
    states = []
    real_after = keyflows._test

    def spying(*args, **kw):
        states.append(pause.key_change_in_progress(marker))
        return real_after(*args, **kw)

    keyflows._test = spying
    try:
        assert add(ai)[0] == 0
    finally:
        keyflows._test = real_after
    assert states == [False]  # after the yes Key Box could read the setting


def test_the_settings_command_lets_the_ai_ask_and_logs_it(ai):
    # Repair 2 (the owner: settings stay open to the AI): the AI's browser and screen
    # tools are paused for the whole window, as for add, replace and remove.
    marker = pause.marker_path(ai.dir)
    during = []
    real_window = keyflows._window

    def spying(*args, **kw):
        during.append(pause.key_change_in_progress(marker))
        return real_window(*args, **kw)

    keyflows._window = spying
    try:
        code, out, _ = ai.cli("setting", "git-guard", "off")
    finally:
        keyflows._window = real_window
    assert during == [True] and not pause.key_change_in_progress(marker)
    assert code == 0 and out.strip() == "The git guard won't be added to new projects. Projects that have it keep it."
    assert events(ai, "setting")[-1]["agent"] == "Claude Code"
    ai.plat.ui.typed = "git guard"  # a wrong name: nothing changes
    assert ai.cli("setting", "git-guard", "on")[0] == 0  # switching on needs no name
    assert ai.cli("setting", "git-guard", "off")[0] == errors.EXIT_DENIED


def test_the_watch_process_reads_its_job_from_a_pipe_and_refuses_a_wrong_token(tmp_path):
    """The detached watch after a replace gets the keys through stdin, never a
    file or an argument, and does nothing without the replace's token."""
    import os
    import subprocess

    launcher = str(Path(__file__).with_name("kb_fake_cli.py"))
    env = dict(os.environ, KB_ROOT=str(tmp_path), KB_AGENT="none")
    from conftest import PASSPHRASE

    assert subprocess.run([PY, launcher, "init"], env=dict(env, KB_SECRETS=PASSPHRASE),
                          capture_output=True, text=True).returncode == 0
    assert subprocess.run([PY, launcher, "add", "OPENAI_API_KEY"], env=dict(env, KB_SECRETS=FAKE_KEY),
                          capture_output=True, text=True, cwd=tmp_path).returncode == 0
    payload = json.dumps({"name": "OPENAI_API_KEY", "token": "guessed", "old": FAKE_KEY, "new": NEW_KEY,
                          "service": "openai"})
    done = subprocess.run([PY, launcher, "_watch"], env=env, input=payload, capture_output=True, text=True)
    assert done.returncode == errors.EXIT_ERROR
    assert "this watch wasn't started by a replace" in done.stderr
    assert FAKE_KEY not in done.stderr + done.stdout and NEW_KEY not in done.stderr + done.stdout


# --- repair 3: the last four live only inside the encrypted box --------------------------------


def plain_fours(box):
    """Every last-four field left in the plain files beside the box."""
    found = []
    for path in (box.dir / "meta.json", box.dir / "meta.json.bak"):
        if path.exists():
            for raw in json.loads(path.read_text(encoding="utf-8"))["entries"].values():
                found += [raw[k] for k in ("last4", "old_last4") if k in raw]
    return found


def test_repair3_no_last_four_in_meta_or_its_backup(swapping, test_build):
    box = swapping
    assert plain_fours(box) == []  # after add
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False  # the old key is kept
    assert box.cli("replace", "OPENAI_API_KEY")[0] == 0
    assert plain_fours(box) == []  # after replace, old key kept
    for path in (box.dir / "meta.json", box.dir / "meta.json.bak"):
        text = path.read_text(encoding="utf-8")
        assert FAKE_KEY[-4:] not in text  # not hex: can't turn up by chance


def test_repair3_replace_shows_name_and_date_before_the_yes_and_the_four_only_after(swapping, test_build):
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False
    box.cli("replace", "OPENAI_API_KEY")
    window = box.plat.ui.jobs[-1]
    assert window.kind == keychange.REPLACE and window.old_last4 == ""  # rp-k1: before the yes
    assert window.sentence() == (f"Claude Code wants to replace OPENAI_API_KEY, your OpenAI key saved "
                                 f"{entry(box).added.isoformat()}, for corner-bookshop.")
    assert FAKE_KEY[-4:] in box.plat.ui.results[-1]  # rp-k7: which key to delete, after the yes
    box.plat.ui.watch_link = False
    box.cli("replace", "OPENAI_API_KEY")  # finish: the window before its yes has no four either
    finish = box.plat.ui.jobs[-1]
    assert finish.kind == keychange.FINISH and FAKE_KEY[-4:] not in finish.sentence()


def test_repair3_an_older_box_loses_its_plain_fours_on_open(ai):
    add(ai)
    for path in (ai.dir / "meta.json", ai.dir / "meta.json.bak"):
        obj = json.loads((ai.dir / "meta.json").read_text(encoding="utf-8"))
        obj["entries"]["OPENAI_API_KEY"].update(last4=FAKE_KEY[-4:], old_last4="zz99")
        path.write_text(json.dumps(obj), encoding="utf-8")
    assert len(plain_fours(ai)) == 4
    assert ai.cli("list")[0] == 0
    assert plain_fours(ai) == []


# --- repair 4: the key is saved but its .env line can't be written -------------------------------


def test_repair4_pointer_not_written_still_clears_the_clipboard_and_logs_saved(ai, test_build, monkeypatch):
    def broken(*args, **kw):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(keyflows.pointers, "add_pointer", broken)
    code, out, err = add(ai)
    assert code == 0, err
    assert entry(ai) is not None  # the key is in the box
    assert ai.plat.ui.clipboard_cleared == 1
    assert events(ai, "add")[-1]["result"] == "saved, pointer not written"
    assert "OPENAI_API_KEY=keybox:OPENAI_API_KEY" in out  # how to add the line by hand


# --- repair 7: an agent's replace may not change which service a key belongs to ------------------


def test_repair7_replace_service_from_an_agent_is_refused_and_changes_nothing(ai, test_build):
    add(ai)
    windows = len(ai.plat.ui.jobs)
    code, _, err = ai.cli("replace", "OPENAI_API_KEY", "--service", "anthropic")
    assert code == errors.EXIT_ERROR and "is for you only" in err
    assert len(ai.plat.ui.jobs) == windows  # no window opened
    assert entry(ai).service == "openai"
    ai.plat.ui.secrets.append(None)  # the same service named again is no change: allowed (then cancelled)
    ai.cli("replace", "OPENAI_API_KEY", "--service", "openai")
    assert len(ai.plat.ui.jobs) == windows + 1


def test_repair7_the_owner_may_still_change_the_service(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.secrets.append(None)  # opens the window, then cancelled
    box.cli("replace", "OPENAI_API_KEY", "--service", "anthropic")
    assert box.plat.ui.jobs[-1].service.id == "anthropic"


# --- "not sure": the service answers, but won't say (the owner, 21 Dec 2026) -----------------------
# "if there is a problem, I want to know what it is, how to fix it and then not
# have to worry about the effects later": what happened, why, what next, and
# Key Box remembers it until it's settled.


def list_line(box):
    return "\n".join(line for line in box.cli("list")[1].splitlines() if "OPENAI_API_KEY" in line)


def old_key(box):
    return json.loads(box.cli("list", "--json")[1])["items"][0]["old_key"]


def has_old_copy(box):
    return "retired" in json.loads((box.dir / "vault.kbx").read_text())


def runs_on(box, key):
    (box.folder / "show.py").write_text("import os; print(os.environ['OPENAI_API_KEY'] == %r)" % key)
    return box.cli("run", "--", PY, "show.py")[1].strip() == "True"


def test_add_when_the_service_wont_say_claims_nothing_and_gives_the_next_step(ai, test_build):
    test_build.wont_say.add(FAKE_KEY)
    code, out, err = add(ai)
    assert code == 0, err
    assert "It works" not in out and "it works." not in out
    assert "won't say if it works" in out  # what
    assert "may be limited, or blocked" in out  # why
    assert "Next:" in out and "keybox replace OPENAI_API_KEY" in out  # what to do, either way
    window = ai.plat.ui.results[-1]
    assert "won't say if it works" in window and "Start your app" in window
    assert entry(ai).tested == "not sure" and entry(ai).unsure_on == date.today()
    assert "won't say if it works. Next:" in list_line(ai)


def test_a_not_sure_key_is_asked_about_again_once_a_day_and_settles_by_itself(ai, test_build):
    test_build.wont_say.add(FAKE_KEY)
    add(ai)
    asked = len(test_build.seen)
    assert ai.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert len(test_build.seen) == asked  # already asked today
    test_build.wont_say.clear()

    def yesterday(current):
        current.unsure_on = date.today() - timedelta(days=1)
        return current

    Vault(ai.dir).update_entry("OPENAI_API_KEY", yesterday)
    assert ai.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert entry(ai).tested == "works" and entry(ai).unsure_on is None
    assert "won't say" not in list_line(ai)


def test_first_use_of_an_untested_key_says_not_sure_once_with_the_next_step(ai, test_build):
    test_build.stop()
    add(ai)
    test_build.start()
    import keybox.build as build

    build.STUB_BASE = test_build.base
    test_build.wont_say.add(FAKE_KEY)
    err = ai.cli("run", "--", PY, "-c", "pass")[2]
    assert "won't say if OPENAI_API_KEY works" in err and "keybox replace OPENAI_API_KEY" in err
    assert entry(ai).tested == "not sure"
    assert "won't say" not in ai.cli("run", "--", PY, "-c", "pass")[2]  # said once


def test_replace_when_the_service_wont_say_keeps_the_old_key_and_offers_the_way_back(swapping, test_build):
    box = swapping
    test_build.wont_say.add(NEW_KEY)
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.watch_link = False
    out = box.cli("replace", "OPENAI_API_KEY")[1]
    assert "won't say if it works" in out and "and it works" not in out
    assert "keybox replace OPENAI_API_KEY --back" in out
    assert entry(box).tested == "not sure" and has_old_copy(box)


def test_the_old_key_can_still_be_proven_dead_when_the_new_one_is_not_sure(swapping, test_build):
    box = swapping
    test_build.wont_say.add(NEW_KEY)
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    assert box.cli("replace", "OPENAI_API_KEY")[0] == 0
    assert entry(box).old_dead is not None and not has_old_copy(box)


@pytest.fixture
def stuck(swapping, test_build):
    """Replaced, and the service won't say if the old key is dead."""
    test_build.wont_say.add(FAKE_KEY)
    swapping.plat.ui.secrets.append(NEW_KEY)
    out = swapping.cli("replace", "OPENAI_API_KEY")[1]
    assert "won't say if the old OPENAI_API_KEY key is dead" in out
    assert "keybox replace OPENAI_API_KEY --old-deleted" in out
    return swapping


def test_an_old_key_the_service_wont_speak_for_is_neither_dead_nor_working(stuck):
    assert old_key(stuck) == "not sure" and has_old_copy(stuck)
    assert "old key isn't proven dead. Next:" in list_line(stuck)
    assert events(stuck, "dead") == []


def test_old_deleted_erases_the_copy_on_your_word_with_one_yes(stuck):
    before = signs(stuck)
    code, out, err = stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")
    assert code == 0, err
    assert signs(stuck) - before == 1
    assert "It can't prove the key is dead" in out
    assert not has_old_copy(stuck) and FAKE_KEY not in stuck.files_text()
    assert old_key(stuck) == keychange.TOLD_OLD and entry(stuck).old_dead is None
    assert events(stuck, "dead")[-1]["proof"] == "you told me"
    assert "proven dead" not in list_line(stuck)
    assert runs_on(stuck, NEW_KEY)


@pytest.mark.parametrize("answer", ["deny", "timeout"])
def test_old_deleted_without_the_yes_changes_nothing(stuck, answer):
    stuck.plat.ui.answer = answer
    assert stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")[0] != 0
    assert has_old_copy(stuck) and old_key(stuck) == "not sure"


def test_a_clear_answer_from_the_service_wins_over_your_word(stuck, test_build):
    test_build.wont_say.clear()  # the old key plainly still works
    code, out, err = stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")
    assert code == errors.EXIT_ERROR and "still works at OpenAI, so Key Box kept it" in err
    assert has_old_copy(stuck) and old_key(stuck) == "still works"
    test_build.keys.discard(FAKE_KEY)
    assert stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")[0] == 0
    assert old_key(stuck) == "proven dead" and events(stuck, "dead")[-1]["proof"] == "proven dead"


def test_no_answer_never_erases_on_your_word(stuck, test_build):
    test_build.stop()
    code, _, err = stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")
    assert code == errors.EXIT_ERROR and "no clear answer" in err and has_old_copy(stuck)


def test_back_puts_the_old_key_in_again_and_says_only_what_it_knows(stuck):
    code, out, err = stuck.cli("replace", "OPENAI_API_KEY", "--back")
    assert code == 0, err
    assert "back on the old key. Key Box can't tell if it works" in out
    saved = entry(stuck)
    assert saved.tested == "not sure" and saved.old_state == "" and saved.replaced is None
    assert not has_old_copy(stuck) and NEW_KEY not in stuck.files_text()
    assert runs_on(stuck, FAKE_KEY)


def test_back_is_refused_when_the_old_key_is_dead(stuck, test_build):
    test_build.keys.discard(FAKE_KEY)
    code, _, err = stuck.cli("replace", "OPENAI_API_KEY", "--back")
    assert code == errors.EXIT_ERROR and "nothing to go back to" in err
    assert runs_on(stuck, NEW_KEY)


@pytest.mark.parametrize("flag", ["--back", "--old-deleted"])
def test_settling_with_no_old_key_opens_no_window(swapping, flag):
    windows = len(swapping.plat.ui.jobs)
    code, _, err = swapping.cli("replace", "OPENAI_API_KEY", flag)
    assert code == errors.EXIT_ERROR and "keeps no old OPENAI_API_KEY key" in err
    assert len(swapping.plat.ui.jobs) == windows and entry(swapping).tested == "works"


def test_a_watch_whose_old_key_was_settled_another_way_stops_and_changes_nothing(swapping, test_build):
    """`--back` while the watch still runs: the watch must not act on it."""
    box = swapping
    box.plat.ui.secrets.append(NEW_KEY)

    def settle():
        test_build.keys.discard(FAKE_KEY)
        Vault(box.dir).back_to_old("OPENAI_API_KEY", lambda current: current)

    box.plat.ui.on_watch = settle
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    assert code == 0 and "already settled" in out, err
    assert events(box, "dead") == [] and runs_on(box, FAKE_KEY)


def test_remove_when_the_service_wont_say_keeps_the_copy_and_gives_the_next_step(ai, test_build):
    add(ai)
    test_build.wont_say.add(FAKE_KEY)
    code, out, err = ai.cli("remove", "OPENAI_API_KEY")
    assert code == errors.EXIT_ERROR and entry(ai) is not None
    assert "won't say if OPENAI_API_KEY is dead" in err and "--forget" in err


def test_a_pointer_line_key_box_couldnt_take_out_is_named_not_claimed(ai, monkeypatch):
    add(ai)

    def locked(path, name):
        raise PermissionError(13, "locked")

    monkeypatch.setattr(pointers, "remove_pointers", locked)
    out = ai.cli("remove", "OPENAI_API_KEY", "--forget")[1]
    assert "took its pointer lines out" not in out
    assert "Next: take the OPENAI_API_KEY line out of" in out and ".env" in out


# --- the rest of the 21 Dec check: nothing claimed that wasn't checked, nothing dropped unsaid ---


def test_remove_is_refused_while_an_old_key_is_not_proven_dead(stuck):
    windows = len(stuck.plat.ui.jobs)
    code, _, err = stuck.cli("remove", "OPENAI_API_KEY")
    assert code == errors.EXIT_ERROR and "old key that isn't proven dead" in err and "keybox replace" in err
    assert len(stuck.plat.ui.jobs) == windows and has_old_copy(stuck)


def test_forget_says_the_old_key_goes_too(stuck):
    code, out, _ = stuck.cli("remove", "OPENAI_API_KEY", "--forget")
    assert code == 0 and "Its old key wasn't proven dead either" in out
    assert "old key isn't proven dead either" in stuck.plat.ui.jobs[-1].steps()[0]


def test_the_window_says_forgot_only_after_it_was(ai, monkeypatch):
    add(ai)

    def busy(self, name, scrub_backup=False):
        raise errors.error("the box is busy.", "try again.")

    monkeypatch.setattr(Vault, "remove", busy)
    assert ai.cli("remove", "OPENAI_API_KEY", "--forget")[0] != 0
    assert not any("forgot" in line for line in ai.plat.ui.results)
    assert events(ai, "forget")[-1]["result"] == "failed"


def test_forget_names_the_copy_left_in_migrates_backup(ai):
    add(ai)
    backups = Vault(ai.dir).paths.migrate_backups
    backups.mkdir()
    (backups / "x-1.kbxbak").write_text("{}")
    out = ai.cli("remove", "OPENAI_API_KEY", "--forget")[1]
    assert "migrate backups" in out and "keybox migrate --cleanup" in out


def test_going_back_restores_the_marks_the_replace_reset_and_the_list_says_so(swapping, test_build):
    box = swapping
    due = date.today() + timedelta(days=3)

    def leaked(current):
        current.replace_soon, current.replace_by = True, due
        return current

    Vault(box.dir).update_entry("OPENAI_API_KEY", leaked)
    box.plat.ui.secrets.append(NEW_KEY)
    box.plat.ui.on_watch = lambda: test_build.keys.discard(NEW_KEY)
    out = box.cli("replace", "OPENAI_API_KEY")[1]
    assert "up to 10 minutes" in out and "restart the app" in out
    saved = entry(box)
    assert saved.replace_soon and saved.replace_by == due and saved.went_back == date.today()
    assert "back on its old key since" in list_line(box) and "replace soon" in list_line(box)


def test_a_refused_key_is_said_at_every_run(ai, test_build):
    test_build.stop()
    add(ai)
    assert "still isn't tested" in ai.cli("run", "--", PY, "-c", "pass")[2]
    test_build.start()
    import keybox.build as build

    build.STUB_BASE = test_build.base
    test_build.keys.discard(FAKE_KEY)
    for _ in range(2):
        assert "refused" in ai.cli("run", "--", PY, "-c", "pass")[2]
    assert "its service refused it. Next: keybox replace" in list_line(ai)


def test_the_log_shows_how_a_key_ended(stuck):
    stuck.cli("replace", "OPENAI_API_KEY", "--old-deleted")
    assert "proof=you told me" in stuck.cli("log")[1]
    items = json.loads(stuck.cli("log", "--json")[1])["items"]
    assert any(i.get("proof") == "you told me" and i.get("which") == "old" for i in items)


def test_a_pause_that_could_not_start_is_said(ai, test_build, monkeypatch):
    def locked(*_args):
        raise PermissionError(13, "locked")

    monkeypatch.setattr(pause, "start_key_change", locked)
    assert "couldn't pause your AI's browser" in add(ai)[2]
