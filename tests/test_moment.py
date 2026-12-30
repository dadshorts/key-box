"""The 1.3 approval moment, decided without a display (keybox.core.moment).

UX-10 (typing pause), UX-12 (the typed word stays rare), UX-13 (one sentence),
SEC-04 (every 1.2.1 red case shows), WORK-07 (Esc vs silence), and
spec gaps 5 and 6 with their accepted defaults (EVALS section 9).
"""

import itertools

import pytest

from keybox.core import moment
from keybox.core.moment import Answer, decide
from keybox.platform.base import ApprovalRequest, KeyAsk

EVERYDAY = ApprovalRequest(
    agent="Claude Code", agent_detail="claude.exe (pid 1234)",
    keys=(KeyAsk("OPENAI_API_KEY", False, ("OPENAI_API_KEY",)),),
    command="npm start", program=r"C:\Program Files\nodejs\npm.cmd",
    folder=r"C:\code\corner-bookshop",
)


def change(**fields):
    return ApprovalRequest(**{**EVERYDAY.__dict__, **fields})


# --- which moment (SEC-04, UX-12, gap 5) -------------------------------------


def test_everyday_when_folder_program_and_key_have_met_and_nothing_changed():
    found = decide(EVERYDAY)
    assert found.kind == moment.EVERYDAY and found.reasons == () and found.word == ""
    assert found.sentence == "Claude Code wants OPENAI_API_KEY to run npm start in corner-bookshop."


TYPED = {  # the only three where the folder's name is typed (UX-12)
    "new folder": (dict(keys=(KeyAsk("OPENAI_API_KEY", True),)), moment.FIRST_TIME),
    "public build name": (dict(public_names=("NEXT_PUBLIC_OPENAI_KEY",)), moment.PUBLIC_BUILD),
    "masking off": (dict(no_scrub=True), moment.MASKING_OFF),
}
SAID = {  # the other 1.2.1 red cases: said in the simple window, nothing to type (SEC-04, UX-12)
    "program in the project": dict(program=r"C:\code\corner-bookshop\tool.cmd", program_inside=True, program_new=True,
                                   notes=(r"This program is a file inside this project: C:\code\corner-bookshop\tool.cmd",)),
    "stripped variables": dict(notes=("Left out, because it can make a program load other code: NODE_OPTIONS.",)),
    "changed variables": dict(notes=("New or changed here: API_BASE.",)),
    "PATH added to": dict(notes=("Programs can now also come from: C:\\tmp.",)),
    "KEYBOX_HOME": dict(notes=("Not your normal box: using C:\\elsewhere\\KeyBox (KEYBOX_HOME is set).",)),
}


@pytest.mark.parametrize("case", sorted(SAID))
def test_ux12_what_is_new_is_said_in_the_simple_window_with_nothing_to_type(case):
    found = decide(change(**SAID[case]))
    assert found.kind == moment.EVERYDAY and found.word == "" and Answer(found, shown_at=0.0).ready
    assert found.careful == SAID[case]["notes"]


def test_a_new_program_is_said_with_its_full_path_and_nothing_to_type():
    found = decide(change(program_new=True))
    assert not found.odd and found.careful == (f"First time this program runs here: {EVERYDAY.program}",)


@pytest.mark.parametrize("case", sorted(TYPED))
def test_ux12_the_three_cases_that_are_typed(case):
    fields, reason = TYPED[case]
    found = decide(change(**fields))
    assert found.kind == moment.ODD and found.reasons[0] == reason
    assert found.word == "corner-bookshop"  # the folder's name is typed to go on


def test_first_time_comes_first_when_several_things_are_odd():
    found = decide(change(keys=(KeyAsk("OPENAI_API_KEY", True),), no_scrub=True,
                          public_names=("VITE_OPENAI_KEY",), program_inside=True))
    assert found.reasons == (moment.FIRST_TIME, moment.MASKING_OFF, moment.PUBLIC_BUILD,
                             moment.PROGRAM_HERE)


def test_one_new_key_among_known_ones_makes_the_whole_request_odd():
    keys = (KeyAsk("OPENAI_API_KEY", False), KeyAsk("SUPABASE_DB_URL", True))
    assert decide(change(keys=keys)).odd


# --- the one sentence (UX-13) -------------------------------------------------

AGENTS = ["Claude Code", "an unknown program", "pwsh.exe"]
KEY_SETS = [["OPENAI_API_KEY"], ["OPENAI_API_KEY", "SUPABASE_DB_URL"],
            ["A_API_KEY", "B_API_KEY", "C_API_KEY"], [f"K{i}_API_KEY" for i in range(9)]]
COMMANDS = ["npm start", "node build.js " + "--flag value " * 40,
            "python -c " + "x" * 200, "C:\\Users\\sam\\Downloads\\a very long folder\\tool.exe run"]
FOLDERS = [r"C:\code\corner-bookshop", r"C:\code\my project with many words in its name",
           "C:\\", "/home/sam/travelapp/"]


@pytest.mark.parametrize("agent,keys,command,folder",
                         list(itertools.product(AGENTS, KEY_SETS, COMMANDS, FOLDERS)))
def test_ux13_sentence_names_who_which_key_what_and_where_in_25_words(agent, keys, command, folder):
    request = change(agent=agent, keys=tuple(KeyAsk(k, False) for k in keys),
                     command=command, folder=folder)
    found = decide(request)
    text = found.sentence
    assert moment.word_count(text) <= moment.MAX_WORDS, text
    lowered = text.lower()
    assert not [word for word in moment.BANNED_WORDS if word.lower() in lowered], text
    assert text.startswith(agent.split()[0])  # who
    assert keys[0] in text  # which key
    assert command.split()[0][:20] in text  # what
    assert moment.folder_name(folder).split()[0] in text  # where
    assert [role for _, role in found.parts].count("exact") >= 3  # key, command, folder in mono


def test_long_command_is_cut_in_the_sentence_and_flagged_so_the_window_shows_all_of_it():
    found = decide(change(command="node build.js " + "--flag value " * 40))
    assert found.command_cut and found.sentence.count("--flag") < 40 and "\u2026" in found.sentence
    assert not decide(EVERYDAY).command_cut


def test_invisible_characters_are_spelled_out_in_the_sentence():
    found = decide(change(command="npm start\u202eevil", folder="C:\\code\\demo\u200b"))
    assert "\\u202e" in found.sentence and "\\u200b" in found.sentence


# --- the typed word (gap 6) ---------------------------------------------------


def test_gap6_a_mistype_says_so_and_releases_nothing():
    odd = decide(change(keys=(KeyAsk("OPENAI_API_KEY", True),)))
    answer = Answer(odd, shown_at=0.0)
    answer.enter("corner-bookhsop", at=1.0)
    assert answer.message == "That doesn't match corner-bookshop. Type it again, or press Esc."
    assert not answer.ready
    assert [answer.tick(t) for t in (2.0, 5.0, 50.0)] == ["wait", "wait", "wait"]  # no Hello


def test_the_folder_name_matches_without_regard_to_case_or_spaces():
    assert moment.matches("  Corner-Bookshop ", "corner-bookshop")
    assert not moment.matches("corner-book", "corner-bookshop")
    assert not moment.matches("", "")  # nothing to type is never a match


def test_typing_the_name_then_pausing_starts_hello_once():
    odd = decide(change(keys=(KeyAsk("OPENAI_API_KEY", True),)))
    answer = Answer(odd, shown_at=0.0)
    answer.enter("corner-bookshop", at=3.0)
    assert answer.ready and answer.message == ""
    assert answer.tick(3.5) == "wait"  # 0.5 s after the Enter: still waiting
    assert answer.tick(3.85) == "wait"
    assert answer.tick(3.95) == "start"  # 0.9 s after the last keypress
    assert answer.tick(4.0) == "started" and answer.tick(200.0) == "started"


# --- the typing pause (UX-10) -------------------------------------------------


def test_ux10_hello_never_starts_until_09s_after_the_last_keypress():
    answer = Answer(decide(EVERYDAY), shown_at=10.0)
    assert answer.tick(10.5) == "wait"  # the window appearing counts as a keypress
    answer.key(10.6)  # typing in this window...
    assert answer.tick(11.0) == "wait"
    assert answer.tick(11.4, input_at=11.3) == "wait"  # ...or anywhere on the PC
    assert answer.tick(12.15) == "wait"
    assert answer.tick(12.25) == "start"


def test_ux10_a_stray_enter_releases_nothing():
    answer = Answer(decide(EVERYDAY), shown_at=0.0)
    answer.enter("", at=0.5)  # Enter while typing elsewhere lands here
    assert answer.tick(1.0) == "wait" and not answer.started
    assert answer.tick(1.35) == "wait"
    assert answer.tick(1.45) == "start"  # only the pause opens Hello, never the key


def test_ux10_someone_typing_without_a_break_never_gets_hello():
    answer = Answer(decide(EVERYDAY), shown_at=0.0)
    states = {answer.tick(t / 10, input_at=t / 10 - 0.05) for t in range(1, 990)}
    assert states == {"wait"}
    assert answer.tick(100.0) == "timeout"


# --- Esc and silence (WORK-07, SEC-10) ----------------------------------------


def test_100s_of_silence_is_timeout_and_esc_is_denied():
    odd = decide(change(no_scrub=True))
    silent = Answer(odd, shown_at=0.0)
    assert silent.tick(99.9) == "wait" and silent.tick(100.0) == "timeout"
    assert moment.APPROVAL_TIMEOUT == 100
    esc = Answer(odd, shown_at=0.0)
    esc.say_no()
    assert esc.tick(1.0) == "denied" and esc.outcome != silent.outcome


def test_esc_after_a_timeout_and_a_late_name_change_nothing():
    odd = decide(change(no_scrub=True))
    answer = Answer(odd, shown_at=0.0)
    assert answer.tick(100.0) == "timeout"
    answer.say_no()
    answer.enter("corner-bookshop", at=101.0)
    assert answer.tick(102.0) == "timeout" and not answer.ready


def test_once_hello_is_open_windows_owns_the_answer():
    answer = Answer(decide(EVERYDAY), shown_at=0.0)
    assert answer.tick(1.0) == "start"
    answer.say_no()  # Esc reaches the Hello prompt, not this clock
    assert answer.outcome is None and answer.tick(150.0) == "started"
