import pytest

from keybox.core.agent import ProcInfo, detect


def chain(*names):
    return [ProcInfo(100 + i, n) for i, n in enumerate(names)]


@pytest.mark.parametrize(
    "names, label",
    [
        (["keybox.exe", "pwsh.exe", "claude.exe", "explorer.exe"], "Claude Code"),
        (["python.exe", "cmd.exe", "Antigravity.exe"], "Antigravity"),
        (["bash.exe", "grok.exe"], "Grok"),
        (["bash", "Antigravity Helper (Plugin)"], "Antigravity"),
        (["sh", "grok-cli"], "Grok"),
    ],
)
def test_known_agents_are_named(names, label):
    found = detect(chain(*names))
    assert found.label == label and found.known


def test_nearest_agent_wins():
    assert detect(chain("pwsh.exe", "grok.exe", "claude.exe")).label == "Grok"


def test_unknown_parent_shows_the_parent_process_name():
    found = detect(chain("keybox.exe", "pwsh.exe", "WindowsTerminal.exe", "explorer.exe"))
    assert found.label == "pwsh.exe" and not found.known
    assert found.detail == "pwsh.exe (pid 101)"


def test_our_own_launcher_is_skipped():
    assert detect(chain("keybox.exe", "keybox", "cmd.exe")).label == "cmd.exe"


def test_agent_running_under_node_is_found_from_its_script_path():
    procs = [
        ProcInfo(1, "bash.exe"),
        ProcInfo(2, "node.exe", ("node.exe", r"C:\Users\x\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\cli.js")),
        ProcInfo(3, "explorer.exe"),
    ]
    found = detect(procs)
    assert found.label == "Claude Code" and found.detail == "node.exe (pid 2)"


def test_plain_node_script_is_not_mistaken_for_an_agent():
    procs = [ProcInfo(2, "node.exe", ("node.exe", r"C:\code\server.js", "--name", "server"))]
    assert detect(procs).label == "node.exe"


def test_mb_the_whole_command_line_is_searched_for_agent_names():
    """v1.2 (review M-b): not only the first two arguments, and not only interpreters."""
    deep = [ProcInfo(2, "node.exe", ("node.exe", "--max-old-space-size=4096", "--enable-source-maps",
                                     "--no-warnings", r"C:\x\@anthropic-ai\claude-code\cli.js"))]
    assert detect(deep).label == "Claude Code" and detect(deep).known
    shell = [ProcInfo(3, "pwsh.exe", ("pwsh.exe", "-NoProfile", "-Command", "antigravity-agent-run 42")),
             ProcInfo(2, "explorer.exe")]
    assert detect(shell).label == "Antigravity"


def test_mb_key_box_own_launcher_line_is_not_read_as_an_agent():
    """`py -m keybox edit CLAUDE_API_KEY` typed by the owner: the key name is not an agent."""
    for launcher in (ProcInfo(5, "py.exe", ("py.exe", "-I", "-m", "keybox", "edit", "CLAUDE_API_KEY")),
                     ProcInfo(5, "python.exe", ("python.exe", r"C:\v\Scripts\keybox.exe", "edit", "GROK_API_KEY")),
                     ProcInfo(5, "keybox.exe", ("keybox.exe", "edit", "CLAUDE_API_KEY")),
                     # 1.2.1: `keybox` is keybox.cmd, which Windows runs through cmd.exe
                     ProcInfo(5, "cmd.exe", ("C:\\WINDOWS\\system32\\cmd.exe", "/c",
                                             r'""C:\Users\sam\AppData\Local\Programs\KeyBox\venv\Scripts\keybox.cmd" edit CLAUDE_API_KEY"'))):
        found = detect([launcher, ProcInfo(4, "powershell.exe"), ProcInfo(3, "explorer.exe")])
        assert not found.known and found.label == "powershell.exe", launcher


def test_mb_no_visible_parent_is_marked_so_owner_only_commands_can_refuse():
    assert detect([]).orphan and not detect([ProcInfo(4, "powershell.exe")]).orphan


def test_no_parents_at_all():
    found = detect([])
    assert found.label == "an unknown program" and not found.known


def test_detail_names_process_and_pid():
    assert detect(chain("claude.exe")).detail == "claude.exe (pid 100)"


def test_v121_an_agent_using_cmd_as_its_shell_is_still_seen():
    """Only the cmd.exe that runs keybox.cmd is skipped, not every cmd.exe."""
    chain = [ProcInfo(6, "cmd.exe", ("cmd.exe", "/c", r'""C:\v\Scripts\keybox.cmd" edit X_API_KEY"')),
             ProcInfo(5, "cmd.exe", ("cmd.exe", "/d", "/s", "/c", "keybox edit X_API_KEY")),
             ProcInfo(4, "claude.exe", ("claude.exe",)), ProcInfo(3, "explorer.exe")]
    assert detect(chain).label == "Claude Code"
    hidden_in_args = [ProcInfo(5, "cmd.exe", ("cmd.exe", "/c", "grok-runner.bat keybox edit X"))]
    assert detect(hidden_in_args).label == "Grok"
