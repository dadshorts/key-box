import os
import sys

import pytest

from keybox import errors
from keybox.core import runner

SECRET = "sk-test-FAKE-0123456789abcdef"
PY = sys.executable
NL = os.linesep  # a Windows program ends its lines with \r\n; Key Box passes that on unchanged


def run(code, env_extra=None, scrub=(SECRET,), args=()):
    env = dict(os.environ)
    env.update(env_extra or {})
    argv = [PY, "-c", code, *args]
    return runner.run_child(runner.resolve_program(argv), argv, env, None if scrub is None else list(scrub))


def test_secret_reaches_the_child_through_its_environment(capsys):
    code = run("import os; print(len(os.environ['MY_API_KEY']))", {"MY_API_KEY": SECRET})
    assert code == 0 and capsys.readouterr().out.strip() == str(len(SECRET))


def test_secret_is_not_put_in_the_parent_environment_or_command_line():
    before = dict(os.environ)
    code = run(
        "import os, sys; sys.exit(0 if os.environ['MY_API_KEY'] not in ' '.join(sys.argv) else 9)",
        {"MY_API_KEY": SECRET},
    )
    assert code == 0
    assert dict(os.environ) == before and SECRET not in "".join(os.environ.values())


def test_a4_printed_secret_shows_as_stars(capsys):
    code = run(
        "import os, sys; print('key is', os.environ['K']); print('err', os.environ['K'], file=sys.stderr)",
        {"K": SECRET},
    )
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == f"key is ****{NL}" and captured.err == f"err ****{NL}"
    assert SECRET not in captured.out + captured.err


def test_base64_and_url_forms_from_a_real_child_are_masked(capsys):
    run(
        "import os, base64, urllib.parse as u; k=os.environ['K'];"
        "print(base64.b64encode(k.encode()).decode()); print(u.quote(k, safe=''))",
        {"K": "p@ss/FAKE word+1&2"},
        scrub=("p@ss/FAKE word+1&2",),
    )
    assert capsys.readouterr().out == f"****{NL}****{NL}"


@pytest.mark.parametrize("wanted", [0, 1, 3, 42, 255])
def test_exit_code_passes_through_unchanged(wanted):
    assert run(f"import sys; sys.exit({wanted})") == wanted


def test_output_written_without_newline_is_flushed_at_exit(capsys):
    run("import sys, os; sys.stdout.write('no newline ' + os.environ['K'])", {"K": SECRET})
    assert capsys.readouterr().out == "no newline ****"


def test_large_output_is_streamed_completely(capsys):
    code = run("import os\nfor i in range(20000): print(i, os.environ['K'])", {"K": SECRET})
    out = capsys.readouterr().out
    assert code == 0 and out.count("\n") == 20000 and SECRET not in out
    assert out.splitlines()[-1] == "19999 ****"


def test_no_scrub_leaves_output_alone(capfd):
    code = run("import os; print(os.environ['K'])", {"K": SECRET}, scrub=None)
    assert code == 0 and capfd.readouterr().out.strip() == SECRET


def test_short_values_are_not_masked(capsys):
    run("import os; print('debug is', os.environ['DEBUG'])", {"DEBUG": "true"}, scrub=("true",))
    assert capsys.readouterr().out == f"debug is true{NL}"


def test_stdin_is_passed_to_the_child(monkeypatch, tmp_path, capfd):
    source = tmp_path / "in.txt"
    source.write_text("typed line\n")
    with source.open() as handle:
        monkeypatch.setattr(sys, "stdin", handle)
        old = os.dup(0)
        os.dup2(handle.fileno(), 0)
        try:
            code = run("import sys; print(sys.stdin.read().upper(), end='')", scrub=None)
        finally:
            os.dup2(old, 0)
            os.close(old)
    assert code == 0 and capfd.readouterr().out == f"TYPED LINE{NL}"


def test_unknown_program_is_a_clear_error():
    with pytest.raises(errors.KeyboxError) as info:
        runner.resolve_program(["definitely-not-a-real-program-xyz"])
    assert info.value.code == errors.EXIT_ERROR and "command not found" in info.value.message


def test_child_killed_by_a_signal_gives_a_nonzero_code():
    # Windows has no signals: the program ends with the number itself (15), not 128 + 15
    wanted = 15 if sys.platform == "win32" else 143
    assert run("import os, signal; os.kill(os.getpid(), signal.SIGTERM)") == wanted
