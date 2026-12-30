"""The decisions behind the add, replace and remove windows, without Tk.

WORK-04, WORK-05 (paste and shape), WORK-08 to WORK-10 (the old-key watch),
UX-06 (no Done button, the 300 s wait), UX-13 (the sentence), SEC-05 (the
AI's lines never hold a key or its last four), SEC-08 (what the window says
about the clipboard), and the pointer lines Key Box writes (amendment 2).
"""

import pytest

from keybox.core import keychange, moment, pointers, services
from keybox.core.keychange import (
    ADD, FINISH, FORGET, REMOVE, REPLACE, KeyClock, KeyJob, Watcher, check_paste, watch_lines)
from keybox.platform.base import ApprovalRequest, KeyAsk

OPENAI = services.get("openai")
KEY = "sk-test-FAKE-0123456789abcdefghijklmnop"


def job(kind=ADD, service=OPENAI, **more):
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\code\corner-bookshop", action="add OPENAI_API_KEY to the box")
    return KeyJob(kind, "OPENAI_API_KEY", service, request, **more)


# --- the paste: length only, then the shape ----------------------------------------


def test_a_paste_shows_its_length_and_both_ends_and_nothing_between():
    pasted = check_paste(f"  {KEY}\r\n", OPENAI)
    assert pasted.ok and pasted.value == KEY
    assert pasted.line == f"{KEY[:4]} \u2026 {KEY[-4:]}\nPasted {len(KEY)} characters. It looks like an OpenAI key."
    assert not any(KEY[i:i + 4] in pasted.line for i in range(1, len(KEY) - 4))


def test_a_short_paste_shows_only_its_length():  # a PIN or password: its ends would give too much away
    assert check_paste("a" * 9 + "b" * 10, None).line == "Pasted 19 characters."
    assert check_paste("a" * 10 + "b" * 10, None).line == "aaaa \u2026 bbbb\nPasted 20 characters."


def test_a_cut_off_key_or_a_space_inside_can_be_seen():  # the owner's first try, 29 Dec 2026
    whole, cut = "made-up-demo-key-8842-blue-kite", "made-up-demo-key-8842-blue"
    assert "kite" in check_paste(whole, None).line and "blue" in check_paste(cut, None).line
    assert "space or line break inside" in check_paste("made-up demo-key-8842-blue-kite", None).line
    assert "space or line break inside" not in check_paste(f" {whole}\n", None).line


def test_hello_waits_for_enter_after_a_good_paste_and_a_new_paste_takes_its_place():
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(KEY, 10.0)
    assert clock.phase == "look" and clock.line.endswith(keychange.LOOK_CHOICE)
    assert clock.tick(60.0) == "wait"  # Hello never covers what you pasted by itself
    clock.paste(KEY + "x", 61.0)
    assert clock.phase == "look" and clock.pasted.value == KEY + "x"
    assert clock.go_on(70.0) and clock.paste(KEY, 70.1) is None  # after Enter it's settled
    assert clock.tick(72.0) == "start"
    away = KeyClock(job(), shown_at=0.0)
    away.paste(KEY, 10.0)
    assert away.tick(110.0) == "timeout"


@pytest.mark.parametrize("paste, why", [
    ("", "Nothing to paste"),
    ("sk-test-FAKE 0123456789abcdefghij", "That isn't one key"),
    ("sk-1234", "That isn't one key"),
])
def test_ad_k3_a_paste_that_is_not_one_key_is_said_before_any_approval(paste, why):
    pasted = check_paste(paste, OPENAI)
    assert not pasted.ok and not pasted.warn and why in pasted.line
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(paste, 1.0)
    assert clock.phase == "paste" and clock.tick(10.0) == "wait"  # Hello never starts
    assert not clock.go_on(11.0) and clock.tick(20.0) == "wait"  # Enter can't push it on


# Decided in the build, 18 Dec 2026 ET: the shape check warns and never blocks.
# The six shapes are unverified, so a wrong shape says so and offers "Paste
# again" or Enter to test it anyway; the key test decides.
@pytest.mark.parametrize("paste", [
    "sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaa",
    "https://platform.openai.com/api-keys",
])
def test_ad_k3_a_wrong_shape_warns_and_never_blocks(paste):
    pasted = check_paste(paste, OPENAI)
    assert not pasted.ok and pasted.warn
    assert "doesn't look like an OpenAI key" in pasted.line
    assert pasted.line.endswith("Paste again, or press Enter to test it anyway.")
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(paste, 1.0)
    assert clock.phase == "shape" and clock.tick(10.0) == "wait"  # Hello waits for a choice
    assert clock.go_on(20.0) and clock.phase == "approve"
    assert clock.seconds_left(20.0) == keychange.APPROVE_SECONDS
    assert clock.tick(20.5) == "wait" and clock.tick(21.0) == "start"  # Enter, a pause, then Hello


def test_ad_k3_after_a_wrong_shape_another_paste_can_follow_and_the_300_s_keep_running():
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste("sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaa", 100.0)
    assert clock.phase == "shape" and clock.seconds_left(100.0) == 200  # still the paste clock
    clock.paste(KEY, 150.0)
    assert clock.phase == "look" and clock.pasted.value == KEY
    other = KeyClock(job(), shown_at=0.0)
    other.paste("sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaa", 100.0)
    assert other.tick(300.0) == "timeout"  # walking away from the choice is silence


def test_a_service_key_box_does_not_know_takes_any_value_as_it_is():
    assert check_paste("correct horse battery", None).ok  # a passphrase may hold spaces
    assert check_paste("1234", None).line == "Pasted 4 characters."


def test_each_built_in_service_has_a_shape_and_a_name_match():
    assert services.for_name("ANTHROPIC_API_KEY").id == "anthropic"
    assert services.for_name("OPENAI_API_KEY").id == "openai"
    assert services.for_name("GEMINI_API_KEY").id == "gemini"
    assert services.for_name("OPENROUTER_API_KEY").id == "openrouter"
    assert services.for_name("XAI_API_KEY").id == "xai"
    assert services.for_name("SUPABASE_DB_URL") is None
    assert services.get("anthropic").looks_right("sk-ant-api03-" + "a" * 30)
    assert not services.get("openai").looks_right("sk-ant-api03-" + "a" * 30)
    assert services.get("openrouter").looks_right("sk-or-v1-" + "a" * 40)


# --- the sentence and the steps ----------------------------------------------------------


@pytest.mark.parametrize("kind, expected", [
    (ADD, "Claude Code wants to add your OpenAI key as OPENAI_API_KEY for corner-bookshop."),
    # repair 3: before the yes the window names the key and its date, never its last four
    (REPLACE, "Claude Code wants to replace OPENAI_API_KEY, your OpenAI key saved 2026-12-03, "
              "for corner-bookshop."),
    (REMOVE, "Claude Code wants to remove OPENAI_API_KEY, your OpenAI key saved 2026-12-03, and kill it at "
             "OpenAI."),
    (FORGET, "Claude Code wants Key Box to forget OPENAI_API_KEY on this PC only."),
])
def test_ux13_the_sentence_names_who_which_key_what_and_where(kind, expected):
    sentence = job(kind, project="corner-bookshop", saved="2026-12-03").sentence()
    assert sentence == expected
    assert moment.word_count(sentence) <= moment.MAX_WORDS
    assert not any(word in sentence.lower() for word in moment.BANNED_WORDS)


def test_ad_k2_the_link_comes_only_from_the_built_in_list():
    assert job().link == OPENAI.key_page
    assert job(service=None).link == ""  # a service Key Box doesn't know gets no link
    assert keychange.CANT_CHECK in job(service=None).steps()


def test_replace_says_leave_the_old_one_and_remove_says_replace_it_instead_when_in_use():
    assert "Leave the old one for now." in job(REPLACE).steps()[0]
    steps = job(REMOVE, folders=(r"c:\code\app", r"c:\code\api"), in_use=(r"c:\code\app",),
                last_used="2026-12-17T10:00:00").steps()
    assert steps[0] == "Used in app, api. Last used 2026-12-17."
    assert "Replace it instead?" in steps[1]
    assert keychange.HOST_LINE == "If an app online uses this key, update it there first."
    assert keychange.HOST_LINE in steps
    assert job(FINISH).steps() == [keychange.HOST_LINE]
    assert "Replace it instead?" not in " ".join(job(REMOVE).steps())  # only when something uses it


def test_forget_warns_and_asks_for_the_name():
    forget = job(FORGET)
    assert forget.word == "OPENAI_API_KEY" and "doesn't stop it at OpenAI" in forget.steps()[0]
    assert "still works" not in forget.steps()[0]  # Key Box didn't test it, so it doesn't say so
    assert job(REMOVE).word == ""


# --- the clock: 300 s to paste, 100 s to approve -------------------------------------------


def test_ux06_the_paste_step_waits_300_seconds_with_no_done_button():
    clock = KeyClock(job(), shown_at=0.0)
    assert clock.tick(299.0) == "wait"
    assert clock.tick(300.0) == "timeout"


def test_a_good_paste_starts_100_seconds_for_the_yes_and_hello_waits_for_a_pause():
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(KEY, 250.0)
    assert clock.phase == "look" and clock.seconds_left(250.0) == 100
    assert clock.go_on(260.0) and clock.seconds_left(260.0) == 90  # one clock for the look and the yes
    assert clock.tick(260.5) == "wait"  # Enter was a keypress
    assert clock.tick(261.0) == "start"
    assert clock.tick(261.1) == "started"


def test_walking_away_after_the_paste_is_silence_and_esc_is_a_no():
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(KEY, 10.0)
    clock.key(10.5)
    for at in (10.6, 10.7):  # still typing somewhere
        clock.key(at)
    assert clock.tick(110.0) == "timeout"
    no = KeyClock(job(), shown_at=0.0)
    no.say_no()
    assert no.tick(1.0) == "denied"


def test_a_refused_key_goes_back_to_the_paste_and_needs_a_new_yes():
    clock = KeyClock(job(), shown_at=0.0)
    clock.paste(KEY, 5.0)
    clock.go_on(5.0)
    assert clock.tick(6.0) == "start"
    clock.again(20.0, "OpenAI refused this key.")
    assert clock.phase == "paste" and clock.line == "OpenAI refused this key."
    assert clock.tick(21.0) == "wait"
    clock.paste(KEY, 22.0)
    clock.go_on(22.0)
    assert clock.tick(23.0) == "start"  # a second Hello for a second key (SEC-03)


def test_forget_needs_the_name_typed_before_hello():
    clock = KeyClock(job(FORGET), shown_at=0.0)
    assert clock.tick(5.0) == "wait"
    clock.enter("OPENAI_KEY", 6.0)
    assert clock.line == "That doesn't match OPENAI_API_KEY. Type it again, or press Esc."
    assert clock.tick(9.0) == "wait"
    clock.enter("openai_api_key", 10.0)
    assert clock.tick(11.0) == "start"


def test_remove_has_no_paste_and_waits_only_for_the_pause():
    clock = KeyClock(job(REMOVE), shown_at=0.0)
    assert clock.paste(KEY, 0.5) is None  # a paste means nothing here
    assert clock.tick(2.0) == "start"


def test_remove_of_a_key_in_use_waits_for_a_click_so_replace_instead_can_be_chosen():
    clock = KeyClock(job(REMOVE, in_use=(r"c:\code\app",)), shown_at=0.0)
    assert clock.tick(30.0) == "wait"  # Hello doesn't open by itself
    clock.choose(31.0)
    assert clock.tick(31.5) == "wait" and clock.tick(32.0) == "start"
    walked = KeyClock(job(REMOVE, in_use=(r"c:\code\app",)), shown_at=0.0)
    assert walked.tick(100.0) == "timeout"


# --- the old-key watch ---------------------------------------------------------------


def test_the_retest_schedule_slow_before_the_link_then_fast_then_steady():
    watcher = Watcher(REPLACE, started=0.0)
    assert watcher.limit == 600 and Watcher(REMOVE, 0.0).limit == 300
    assert watcher.next_at() == 30.0  # every 30 s until the delete link is clicked
    watcher.record(30.0, "works", "works")
    watcher.link_opened(40.0)
    assert watcher.next_at() == 45.0  # 5 s after the click
    watcher.record(45.0, "works", "works")
    assert watcher.next_at() == 50.0  # every 5 s for a minute
    watcher.record(100.0, "works", "works")
    assert watcher.next_at() == 115.0  # then every 15 s


@pytest.mark.parametrize("old, new, outcome", [
    ("dead", "works", keychange.DEAD),
    ("dead", None, keychange.DEAD),
    ("works", "dead", keychange.BACK),  # the new key was deleted by mistake
    ("dead", "dead", keychange.BOTH_DEAD),
    ("works", "works", None),
    ("not tested", "dead", None),  # no proof either way: keep trying
    ("not sure", "works", None),
    ("not sure", "not sure", None),
    ("not sure", "dead", keychange.BACK),
    ("dead", "not sure", keychange.DEAD),
])
def test_each_round_says_what_the_service_proved(old, new, outcome):
    assert Watcher(REPLACE, 0.0).record(5.0, old, new) == outcome


def test_no_proof_by_the_limit_is_still_works_or_unreachable():
    answered = Watcher(REMOVE, 0.0)
    answered.record(30.0, "works")
    assert answered.give_up(299.0) is None and answered.give_up(300.0) == keychange.STILL_WORKS
    silent = Watcher(REMOVE, 0.0)
    silent.record(30.0, "not tested")
    assert silent.give_up(300.0) == keychange.UNREACHABLE


@pytest.mark.parametrize("answers, outcome", [
    (["works", "not tested"], keychange.UNREACHABLE),  # it worked once; now nobody knows
    (["works", "not sure"], keychange.UNSURE),
    (["not sure", "works"], keychange.STILL_WORKS),
    (["not sure"], keychange.UNSURE),
])
def test_time_up_claims_only_what_the_last_answer_showed(answers, outcome):
    watcher = Watcher(REMOVE, 0.0)
    for at, answer in enumerate(answers):
        watcher.record(30.0 * (at + 1), answer)
    assert watcher.give_up(300.0) == outcome


@pytest.mark.parametrize("kind", [REPLACE, REMOVE])
@pytest.mark.parametrize("outcome", [keychange.DEAD, keychange.BACK, keychange.BOTH_DEAD,
                                     keychange.STILL_WORKS, keychange.UNSURE, keychange.UNREACHABLE])
def test_sec05_the_ai_hears_plain_words_never_the_last_four(kind, outcome):
    said = watch_lines(job(kind, old_last4="4f2a"), outcome, new_last4="9c1e")
    assert "4f2a" not in said.say and "9c1e" not in said.say and said.say
    assert said.line  # the window's line may hold them: only the person sees it
    if not said.ok:
        assert "Next:" in said.say  # UX-14: what happened, then the one next step


def test_wrong_key_deleted_says_the_old_one_still_works_and_the_other_is_gone():
    said = watch_lines(job(REPLACE, old_last4="4f2a"), keychange.STILL_WORKS)
    assert said.line.startswith("The old key, the one ending in 4f2a, still works. If you deleted "
                                "a different key, that one is gone for good.")


def test_sec08_the_window_says_plainly_what_it_could_not_clear():
    assert keychange.clipboard_line(False, False) == "Key Box cleared the clipboard."
    assert "Windows+V" in keychange.clipboard_line(True, False)
    assert "other devices" in keychange.clipboard_line(True, True)
    assert "Windows+V" in keychange.clipboard_line(None, None)  # can't tell: say it


# --- pointer lines (amendment 2) --------------------------------------------------------


def test_key_box_adds_and_takes_out_pointer_lines_and_leaves_the_rest(tmp_path):
    env = tmp_path / ".env"
    assert pointers.add_pointer(env, "OPENAI_API_KEY", "OPENAI_API_KEY") == "added"
    assert env.read_text() == "OPENAI_API_KEY=keybox:OPENAI_API_KEY\n"
    env.write_bytes(b"# mine\r\nDEBUG=1\r\nOPENAI_API_KEY=keybox:OPENAI_API_KEY\r\nPORT=3000")
    assert pointers.add_pointer(env, "OPENAI_API_KEY", "OPENAI_API_KEY") == "already"
    assert pointers.add_pointer(env, "STRIPE_KEY", "STRIPE_KEY") == "added"
    assert env.read_bytes() == (b"# mine\r\nDEBUG=1\r\nOPENAI_API_KEY=keybox:OPENAI_API_KEY\r\n"
                                b"PORT=3000\r\nSTRIPE_KEY=keybox:STRIPE_KEY\r\n")
    assert pointers.points_at(env, "OPENAI_API_KEY")
    assert pointers.remove_pointers(env, "OPENAI_API_KEY") == 1
    assert env.read_bytes() == b"# mine\r\nDEBUG=1\r\nPORT=3000\r\nSTRIPE_KEY=keybox:STRIPE_KEY\r\n"
    assert not pointers.points_at(env, "OPENAI_API_KEY")


def test_a_name_that_already_holds_something_is_left_alone(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=sk-loose-FAKE-value\n")
    assert pointers.add_pointer(env, "OPENAI_API_KEY", "OPENAI_API_KEY") == "taken"
    assert env.read_text() == "OPENAI_API_KEY=sk-loose-FAKE-value\n"
