# Key Box reference

The details: the window, the commands, the settings, and every error. For short steps, use the [guide](guide.md). New here? Start with the [README](../README.md).

## Everyday use

Your AI runs anything that needs keys like this, from the project folder:

```powershell
keybox run -- npm run dev
```

Key Box reads the `keybox:` pointers in `.env`, shows its window, waits for Windows Hello, then runs the command with the real values in that command's environment only. If the command prints a key, you see `****`.

### The window

Every day it is **one sentence**: who is asking, which keys, what runs and in which folder, like "Claude Code wants OPENAI_API_KEY to run npm run dev in corner-bookshop." If it's right, do nothing: Windows Hello opens by itself once you haven't pressed a key for 0.9 seconds, so a stray Enter releases nothing. Approve with your PIN or fingerprint. If it isn't right, press Esc. Nothing happens.

**If something is new, the window says so in a plain line**: a program that hasn't used the key here before, a program that is a file inside the project, or something new that could send your key to another address. There's nothing to type. If you didn't expect it, press Esc.

**The look-closely moment.** Three rare cases turn the window magenta, show every detail, and ask you to type the project's name (it's on the screen) before Windows Hello opens:

- a key goes to another project for the first time,
- output masking is off (`--no-scrub`),
- a key would go into a name a public website build publishes (`NEXT_PUBLIC_...`, `VITE_...` and similar).

Adding a key while you work in a project, or moving one in from its `.env`, already lets that project use it, so there's nothing to type there. Typed the name wrong? "That doesn't match corner-bookshop. Type it again, or press Esc."

Esc, closing the window, or 100 seconds with no answer (Windows Hello included) all mean no. Only one Key Box window can be open at a time; a second request waits for the first to be answered.

The first time you approve a key in a git project, the window also says that Key Box will add its git guard there, with a "Don't add it here" button. It says so once per project.

### Adding, replacing and removing a key

Ask your AI. It runs the command; Key Box opens **its own window**, on top of everything, and the rest stays with you.

- **Add** ("Add my OpenAI key."): the window has a link to the service's key page (from Key Box's built-in list only). Make the key there, copy it, click Key Box's window and paste. The window shows how many characters you pasted, the first and last four, and whether it looks like that service's key (under 20 characters: only how many). You have 5 minutes for this. If it matches what you copied, press Enter; if not, paste again. Then approve with Windows Hello. Key Box tests the key with the service first and saves it second: a refused key is never saved. If Key Box gets no clear answer (offline, or the service is busy), the key is saved as "not tested" and tested the first time it is used. If the service answers but won't say, Key Box says "not sure", why, and what to do: start your app, and if it fails on the key, replace it. Key Box empties the clipboard and takes the key out of clipboard history where it can. Added from inside a project, Key Box also writes the `NAME=keybox:NAME` line into that project's `.env`.
- **One key, or one per project? You choose.** Ask for a key you already have ("Use my OpenAI key here too.") and Key Box connects this project to it: nothing to paste, and one replace later reaches every project. Want to see each project's bill on its own? "Give this project its own OpenAI key." The app still reads `OPENAI_API_KEY`; the box keeps the new key as `CORNER_BOOKSHOP_OPENAI_API_KEY`, and "replace" or "remove my OpenAI key" said in that project means that one.
- **Replace** ("Replace my OpenAI key."): the window names the key and the day it was saved. Make a new key, paste it, approve once. That one yes covers saving and testing the new key and, later, testing the old one. Your AI then starts your app so you can see it works on the new key. If an app online uses this key, update it there first. Then delete the old key at the service when the window says so: Key Box checks by itself until the service refuses it, then erases its copy and records the date. Delete the new key by mistake, and Key Box puts you back on the old one. If the new key fails in your app: `keybox replace NAME --back`. If the service won't say whether the old key is dead and you deleted it there: `keybox replace NAME --old-deleted`, and the record says "you told me", not proven. Until the old key is settled, `keybox list` shows it and Key Box reminds you.
- **Remove** ("Remove my OpenAI key."): the window shows where the key is used and when it was last used. If a project still uses it, the window offers "Replace it instead". After your yes, delete the key at the service; Key Box checks until the service refuses it, then erases its copy and takes the pointer lines out of your projects. `keybox remove NAME --forget` forgets it on this PC only: it keeps working at the service (for a key shared with a team), so you type its name first.
- **A service Key Box doesn't know** gets no link and no test: Key Box says "Key Box can't check this one" and to use it once to see if it works. Your AI can write a test as one address (`keybox test`); you see the address and approve, Key Box sends the key there once, and your AI hears only "worked" or "failed".

While Key Box changes a key, your AI's browser and screen tools are paused (Claude Code; others as they are verified).

### Settings

There is no settings screen. Ask your AI, and Key Box opens a one-line window:

- `keybox setting git-guard on|off`: add the git guard to new projects by itself (on by default).
- `keybox setting pause-ai-browser on|off`: pause your AI's browser and screen tools while you change a key (on by default).

Switching one back on is a plain yes with Windows Hello. Switching a protection off needs its name typed first, then Windows Hello. Key Box says once what that means, then stays quiet.

### Commands

| Command | What it does |
|---|---|
| `keybox setup` | Set up Key Box: six recovery words, Windows Hello, your AI tools. **You only.** `--undo` puts your AI tools' settings back (the uninstaller runs it). |
| `keybox list` | Names, kinds, dates, days left, last used. Never values. `--json` for other programs. |
| `keybox add NAME [--own] [--service ID] [--expires DATE] [--replace-by DATE] [--kind K]` | Add a key in Key Box's window. A key already in the box is connected to this project instead, with nothing to paste. `--own` gives this project a separate key under the same name. Dates are `YYYY-MM-DD` or `+90d`. With no date, "replace by" is set to 180 days from today. |
| `keybox replace NAME` | Swap a key for a new one. Run it again to finish once the old key is deleted, if Key Box couldn't check it the first time. |
| `keybox remove NAME` | Kill a key at its service and take it out of the box. `--forget` drops it on this PC only. |
| `keybox test NAME --address URL --header NAME [--prefix TEXT]` | Test a key for a service Key Box doesn't know, once, at one address you approve (`--query NAME` instead of `--header` for a key in the address). |
| `keybox setting NAME on\|off` | Switch a setting. Switching a protection off needs its name typed, then Windows Hello. |
| `keybox run [--env-file PATH] -- <command>` | Run a command with keys, after you approve. |
| `keybox check` | The daily notice. Runs by itself every day at 09:00 and at login, at most one notice a day. "Replace it now" starts the replace. `--json` only reports what is due: no pop-up, nothing marked. |
| `keybox migrate PATH...` | Move values from `.env` files into the box. `--cleanup` deletes the backups. `--undo` puts the files back (**you only**). |
| `keybox edit NAME` | See or change a value (tick **Show** in the window), or change dates with `--expires` / `--replace-by`. **You only.** |
| `keybox guard install` | Add the git guard to the repo you are in by hand. `keybox guard history` checks every old commit. `keybox guard refresh` re-points the hooks in your known repos after Key Box moves (the installer runs it for you). |
| `keybox log` | Who asked for what, when, and what you answered. `masking=off` marks a run with `--no-scrub`. `--json` for other programs. |
| `keybox restore` | Put the keys back to how they were before the last change. Your settings stay as they are. **You only.** |
| `keybox start-over` | Lost the paper with your six words? New words, or a new box if Windows Hello was reset too. **You only.** |
| `keybox init --repair-hello` | Turn Windows Hello back on for the box with your recovery words. **You only.** |

`add`, `replace`, `remove`, `setting` and `test` use Key Box's own window, then Windows Hello; your AI may start them. `edit`, `migrate` and `migrate --undo` use the older approval window (it says what the command wants to do), then Windows Hello. `list`, `check`, `log` and the git guard never need Hello.

`--json` prints one JSON object for a front end or a script. It holds names, dates and the audit log, and never a value or anything worked out from one. The format is in [json.md](json.md).

**"You only"** means Key Box refuses the command when an agent started it, because each one would let it supply a value, show a value, write values back into plain files, take your recovery words, drop a key or switch a protection off: `setup`, `setup --undo`, `start-over`, `init`, `init --repair-hello`, `edit`, `migrate --undo` and `restore`. The line it prints ends "is for you only". Run them in a PowerShell window you opened yourself, not in a terminal inside Claude Code or Antigravity.

### Names

All caps, words joined by underscores, at least two words: `OPENAI_API_KEY`, `SUPABASE_DB_URL`, `TRAVEL_ADMIN_TOKEN`. If you type a name that does not fit, Key Box suggests a fixed one.

### Kinds, and why `password` is special

`--kind` is one of `api_key`, `password`, `token`, `db_url`, `other`. A key of kind `password` is masked in output like any other, but the git guard does not cover it. `add` picks this kind itself when the name says password (`ADMIN_PASSWORD`). The guard works from fingerprints, and a short, human-made password could be guessed from its fingerprint. `add` and `migrate` tell you when this applies, and also for values that are short, simple, on several lines or in more than 24 pieces. If something `migrate` called a password is really a long random key, switch it: `keybox edit NAME --kind api_key`.

## When something goes wrong

Every failure is one line that says what happened and what to do next.

| Exit code | You see | Do this |
|---|---|---|
| 2 | `keybox: denied: you said no, so nothing was released.` | Nothing. Your AI stops. Ask it again if that was a mistake. |
| 9 | `keybox: no answer, so nothing was released.` (100 seconds of silence, Windows Hello included) | Your AI checks you are at the PC, then asks once more. |
| 5 | `keybox: Windows Hello failed or was cancelled.` | Try again. If Hello is broken for good, see below. |
| 1 | `keybox: ... is for you only, and this looks like it was started by Claude Code.` | Run it yourself, in a PowerShell window you opened. |
| 3 | `keybox: unknown key NAME.` | Ask your AI to add it (`keybox add NAME`). |
| 4 | `keybox: no vault yet.` | `keybox setup` |
| 6 | `keybox: bad name "..."` | Use the suggested name. |
| 7 | `keybox: vault is busy ...` or `another Key Box window is still waiting for an answer.` | Answer the open window, or try again in a few seconds. |
| 8 | `keybox: vault file damaged.` | `keybox restore` |
| 1 | Anything else, with its own "Next:" hint. | |

Otherwise the exit code is whatever your command returned.

**The Windows Hello prompt does not appear, or hides behind another window.** Look for a flashing icon on the taskbar and click it. If it keeps happening, note your Windows build (run `winver`) and open an issue.

**You see two Windows Hello prompts, or one you did not ask for.** Cancel it. Key Box asks for Hello exactly once per window, while its window shows the sentence. See [SECURITY.md](../SECURITY.md).

**Windows Hello stopped working for the box** (Windows reset, new PC, Hello turned off and on again) **and you have the paper.** The box stays locked until you run this yourself, in your own PowerShell window:

```powershell
keybox init --repair-hello
```

It asks for your recovery words, then sets Hello up for the box again. There is no way to open the box with the words alone, so a PC where Windows Hello cannot be turned on at all cannot use Key Box.

**You lost the paper.** Run `keybox start-over` yourself. If Windows Hello still opens the box, you get new words and nothing is lost. (The lost words still open an older copy of the `KeyBox` folder, such as a PC backup. If someone could have both, replace your keys.) If Hello was reset too, the old box is set aside (never deleted; the old words still open it if the paper turns up), a new one is made, and Key Box lists your old keys by name so your AI can add each one again under the same name.

**"is for you only, and this looks like it was started by ..."** You ran `setup`, `start-over`, `init`, `edit`, `restore`, `migrate --undo` or `init --repair-hello` from a terminal that belongs to an agent. Open PowerShell from the Start menu and run it there.

**"... is a .cmd/.bat file and argument N contains ..."** Tools such as `npm` are `.cmd` files on Windows, and Windows re-reads their arguments in a way that characters like `& | % ^ ( ) "` can abuse. Key Box refuses those rather than guess. Put the command in a script (for example an npm script in `package.json`) and run that.

**Interactive or colourful commands look odd.** Output is passed through line by line so that keys can be masked. That means a prompt that does not end its line shows up late. Run that command with `keybox run --no-scrub -- <command>`. The window then asks you to type the folder's name first, because nothing will be masked.

**Output shows up late, or all at once at the end.** Many programs hold their output back when it is not going straight to a screen. That is the program's choice, not a hang. For Python add `-u` (`keybox run -- python -u script.py`); for anything else, `--no-scrub` gives it the screen directly.

**"An Application Control policy has blocked this file".** That is Windows Smart App Control. In the folder that holds `install.ps1`, run `Get-ChildItem -Recurse | Unblock-File`, then run `install.ps1` again. If it still happens, install Python from python.org and run `install.ps1` once more: Key Box needs a Python whose files are signed. Your keys stay in the box, locked and unchanged. [More about this](../SECURITY.md#if-windows-refuses-a-file).

**A command with odd characters arrives changed.** `keybox` is a `.cmd` file, so Windows' old command processor reads the line first. It fills in `%NAME%`, can drop `^`, and treats `& | < >` as its own unless they are inside double quotes; a `\"` inside a quoted argument confuses it. Everyday commands (`keybox run -- npm run dev`, `keybox run -- python -c "import os; print(os.environ['X'])"`) are fine. For anything trickier, put the command in a script file, or call Key Box without the `.cmd` in between:

```powershell
& "$env:LOCALAPPDATA\Programs\KeyBox\venv\Scripts\python.exe" -I -m keybox run -- <command>
```

The window always shows the command exactly as Key Box received it, so a changed command is visible before you approve.

**"keybox is not recognized".** Open a **new** PowerShell window (a window that was already open does not see the new PATH). If it still fails, run `install.ps1` again; it is safe to repeat.

**A commit is stopped with "No module named keybox" or "Key Box is not installed for ...".** That repo's guard still points at an old Key Box install. In that repo run `keybox guard install`. To fix every repo Key Box knows about at once: `keybox guard refresh`.

**An agent says Key Box "exited with code 1" when you pressed Esc.** That is PowerShell, not Key Box. Key Box exits with 2 for a no, but `powershell -Command` turns every non-zero code from the last program into 1. The line Key Box prints (`keybox: denied ...`) is always right; agents should go by that line.

**The daily notice never comes.** Run `keybox check --install` to register the scheduled task again, then `keybox check` to see the notice now.

## Where things live

- The program: `%LOCALAPPDATA%\Programs\KeyBox\` (put there by `install.ps1`; safe to delete and reinstall).
- The box, with your keys: `%LOCALAPPDATA%\KeyBox\` (outside every repo; the installer and uninstaller never touch it).
  - `vault.kbx` holds the values and the settings, encrypted. `meta.json` holds names, dates, folders and the programs you approved there. `guard.idx` holds fingerprints for the git guard. `audit.log` is the log. `*.bak` is the automatic backup. `aitools-backup` holds the encrypted copies of your AI tools' settings files. `set-aside` holds an old box after `start-over`.
- The daily check: a task called "KeyBox Check (your Windows name)" in Windows Task Scheduler.
- The git guard: `.git\hooks\pre-commit` and `.git\hooks\commit-msg` in each git project where you approved a key (unless you chose "Don't add it here") or ran `keybox guard install`.

To back up the box, copy the whole `KeyBox` folder. A copy can't be opened without your recovery words, or Windows Hello on this PC. A `KeyBox` folder copied to a new PC needs the words: run `keybox init --repair-hello` there.

## Moving keys out of a `.env` file

```powershell
keybox migrate C:\path\to\project\.env
```

Key Box shows a plan (names only, never values), then a window asks you to approve, then it rewrites the file so each secret line becomes a pointer such as `OPENAI_API_KEY=keybox:OPENAI_API_KEY`. If it can't fully read a line, or a comment seems to hold a key, it names the line number: look at it yourself, a key may still be there. Each key moved in this way is marked "replace soon": it sat in a plain file.

### After `migrate`

- Test your apps with `keybox run -- <command>`.
- All good? `keybox migrate --cleanup` deletes the backups of the original files.
- Something broke? `keybox migrate --undo` puts the original files back. (The backups are encrypted inside the box, so nothing readable is left lying around.)
- Add `C:\path\to\project\.env` after either command to handle just that one file.
- Any key that was ever committed to git or pasted into a chat should be replaced with a new one: ask your AI to replace it. `keybox guard history` tells you which of the keys it watches are in a repo's history.

## Checking your install

A script walks you through 6 tests on your PC (about 15 minutes, with a throwaway key). Use a PowerShell window you opened yourself, not a terminal inside an agent. From the folder that holds `install.ps1`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\acceptance_windows.ps1
```
