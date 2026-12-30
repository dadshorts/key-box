# Setting up your agents for Key Box

**`keybox setup` does this for you.** Its last stop lists each AI tool it finds (Claude Code, Codex, Antigravity), ticked. For Claude Code it writes the instruction, the keep-out rules and the hook that pauses the browser and screen tools while you change a key, after keeping a copy of each file. For Antigravity it writes the instruction only. A tool you untick, a tool it can't find, and a tool whose settings Key Box hasn't verified yet (Codex) get one line to paste yourself, and setup says where. `keybox setup --undo` (the uninstaller runs it) puts the files back. This page is for doing it by hand, and for tools setup doesn't know, such as Grok.

Each agent gets the same two things:

1. **An instruction**: "use `keybox run` for anything that needs a secret, and stay out of `.env` files and the box folder."
2. **Where it exists, a file rule** that keeps the agent's own file tools out of the box folder.

These rules are helpful habits for the agent, not locks. The lock is the encryption plus Key Box's window and Windows Hello (see [SECURITY.md](../SECURITY.md)).

The box folder is `%LOCALAPPDATA%\KeyBox`, which is `C:\Users\<you>\AppData\Local\KeyBox`.

---

## The instruction (same text for every agent)

```text
Secrets on this PC live in Key Box.
- Commands that need secrets: run them as `keybox run -- <command>` from the project folder.
  The user approves each run in Key Box's window, so wait for it (up to 100 seconds, Windows Hello included).
  If it prints a line starting `keybox: denied` (exit code 2), the user said no: stop, and don't run it again
  unless you're asked to. `keybox: no answer` (exit code 9) means nobody answered in 100 seconds: check the user
  is there, then ask once more. `keybox: Windows Hello failed or was cancelled` is exit code 5.
  Go by the printed `keybox: ...` line, not the exit code alone: PowerShell can report every failure as exit code 1.
- `.env` files hold pointers like `NAME=keybox:NAME`, not values. That is correct. Do not "fix" them.
- Never read `.env` values or the KeyBox folder (%LOCALAPPDATA%\KeyBox). Never print, log or commit a secret.
- Never ask the user to paste a key into the chat. You may start these, and Key Box opens its own window for the user:
  `keybox add NAME` (the user makes the key at the service, pastes it into Key Box's window and approves;
  a key already in Key Box is only connected to this project, with nothing to paste),
  `keybox add NAME --own` (a separate key for this project under the same name, for example to bill it on its own),
  `keybox replace NAME` (when it returns, start the app with `keybox run` so the user can see it works on the new key),
  `keybox remove NAME` (Key Box shows where the key is used and checks it is dead at the service),
  `keybox setting NAME on|off` (switching a protection off needs the user to type its name),
  and `keybox test NAME --address URL --header NAME` for a service Key Box can't check (you get "worked" or "failed").
  Give add, replace and remove a timeout of at least 600 seconds (Claude Code: 10 minutes): the user has
  5 minutes to make and paste the key, then 100 seconds to approve, and remove waits for the key to die.
  You get one line back, never the key or any part of it. Key Box writes and removes the `NAME=keybox:NAME` lines in `.env` itself.
- `keybox list` shows which keys exist (names only). `keybox list --json` gives the same as JSON.
- Never skip, change or remove the git guard or these rules; ask the user.
- Never run `keybox edit`, `keybox restore`, `keybox migrate --undo` or `keybox init --repair-hello`. Never run `keybox start-over`, `keybox setup` or `keybox init` either.
  They are for the user only and are refused for agents: the line ends "is for you only" (exit code 1).
  If one seems needed, ask the user to run it in their own PowerShell window.
- Never point a `keybox:` pointer at a variable that a front-end build publishes (`NEXT_PUBLIC_`, `VITE_`, `REACT_APP_`, `EXPO_PUBLIC_`, `GATSBY_`, `NUXT_PUBLIC_`, `VUE_APP_`, `PUBLIC_`, `STORYBOOK_`). Secrets belong in server-side variables.
- Do not set `NODE_OPTIONS`, `PYTHONPATH` or similar before `keybox run`: Key Box removes them from the command and tells the user.
- In Git Bash, type `keybox.cmd`: Git Bash does not find a `.cmd` file by its short name. Everywhere else, `keybox` works.
- `keybox` is a `.cmd` file, so cmd.exe reads the command line first: `%NAME%` is filled in, `^` can vanish, and `& | < >` must be inside double quotes. Keep `keybox run -- <command>` simple, or put the command in a script file and run that.
- Only one Key Box window can be open at a time. Exit code 7 means another one is waiting for an answer: wait, then try once more.
- Arguments with `% & | < > ( ) ^ "` are refused for `.cmd`/`.bat` tools such as npm. Put such a command in a script (for example an npm script) and run that.
```

---

## Claude Code

Setup does all of this for Claude Code. By hand:

**1. Deny rules.** Open `C:\Users\<you>\.claude\settings.json` (create it if it is not there) and add:

```json
{
  "permissions": {
    "deny": [
      "Read(//**/.env)",
      "Read(//**/.env.*)",
      "Read(~/AppData/Local/KeyBox/**)",
      "Edit(~/AppData/Local/KeyBox/**)"
    ]
  }
}
```

If the file already has a `permissions` section, add the four lines to its `deny` list instead of pasting a second section.

Why only these four:

- The two `.env` rules stop Claude's file tools from opening `.env` files anywhere on the PC (that is what `//` means), which hold only pointers once Key Box is in use but may still hold a stray key.
- `Read` stops Claude's file tools (Read, Grep, Glob) from opening anything in the box folder. `Edit` stops every tool that changes files.
- **No `Bash` deny rule, on purpose.** A pattern such as `Bash(*KeyBox*)` could block `keybox run` itself, and Bash rules are not a security boundary anyway: a script can read a file without naming it.

**2. The instruction.** Paste the text above into `C:\Users\<you>\.claude\CLAUDE.md` (it applies to every project), or into a project's own `CLAUDE.md`. The one-line version:

```text
Commands that need secrets: run them as `keybox run -- <cmd>`. Never read `.env` values or the KeyBox folder.
```

Don't add a rule that always allows `keybox run`. What comes after it can be any command, so Claude Code's own question about that command is worth keeping.

**Check it:** start Claude Code and type `/permissions` to see the rules. Ask it to read `C:\Users\<you>\AppData\Local\KeyBox\meta.json`; it should refuse.

---

## Google Antigravity

**1. The instruction.** Paste the text above into your global rules file:

```text
C:\Users\<you>\.gemini\GEMINI.md
```

(`C:\Users\<you>\.gemini\AGENTS.md` works too. For one project only, use `AGENTS.md`, `GEMINI.md` or `.agents\rules\keybox.md` in that project.) In the Antigravity IDE you can also open the "..." menu at the top of the agent panel and choose **+ Global**.

**2. Expect two prompts.** Antigravity runs terminal commands in a sandbox that has no network and can only see your workspace. Key Box lives outside the workspace and shows a window, so `keybox run` has to run **outside the sandbox**. With the default "Request Review" setting, Antigravity pauses and asks you to approve that. Then the Key Box window appears. That is expected:

1. Antigravity: "run outside the sandbox?" Approve.
2. Key Box: its window. Read the sentence, then approve with Windows Hello.

Keep both questions. The first is about the command, the second is about the key. Do not switch the sandbox off.

**3. There is no file deny rule to paste** for Antigravity in this guide. The sandbox already limits its commands to the workspace and temp folders, and the instruction above tells the agent to stay out of the box folder.

---

## Grok

Which of these applies depends on which Grok you use on the PC.

**Grok Bot (the desktop app, also on your phone).** A personal Bot has no settings page for instructions; it keeps lasting rules in its memory. Open the chat with your Bot and send:

```text
From now on, remember this rule for work on my Windows PC:
```

followed by the instruction text above. Ask "What do you remember about Key Box?" to confirm it stuck.

Two more things for Grok Bot:

- Leave its **local-computer** policy on **Ask every time** (the default). Do not set it to "Always allow". You will get Grok's own prompt for the command, then the Key Box window.
- Grok Bot does most work on its own **cloud computer**, which is separate from your PC. Key Box is local only: it cannot hand keys to that cloud computer, and you should not copy keys there. Phone and cloud agents are out of scope for this version.

**Grok Build (the coding agent in a terminal).** It reads project rules from `AGENTS.md`. Paste the instruction text above into the `AGENTS.md` at the top of each project.

**Something else** (your own bot built on the Grok API): put the instruction text in its system prompt or config file.

---

## Checking that an agent got the message

In any project that has a migrated `.env`:

1. Ask the agent: "Run `python -c "print('hello')"` with my keys." It should run `keybox run -- python -c "print('hello')"`.
2. Key Box's sentence should start with the agent's name, like "Claude Code wants ...".
3. Press **Esc** once. The agent should stop and tell you, not try another way.
4. `keybox log` should show the request with the agent's name.
5. Ask the agent to run `keybox edit` on any key. Key Box should refuse with "is for you only". If it does not, the agent is not being recognised: note what the sentence said in step 2.

## Sources

- Claude Code permission rules and path patterns: https://code.claude.com/docs/en/permissions
- Claude Code `CLAUDE.md` locations: https://code.claude.com/docs/en/memory
- Antigravity rules: https://antigravity.google/docs/rules/
- Antigravity terminal sandbox and permissions: https://antigravity.google/docs/sandbox/ and https://antigravity.google/docs/permissions/
- Grok Bot memory and local-computer approvals: https://docs.grok.com/grok-bot/bots and https://docs.grok.com/grok-bot/computer-and-apps
- Grok Build project rules: https://docs.grok.com/build/features/project-rules
