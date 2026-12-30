# What isn't tested, and what isn't fixed

Key Box 1.3.0 is an early release. This page is the list to read before you trust it with a key you can't easily replace. What it is and isn't built to stop is in [SECURITY.md](SECURITY.md).

## If Windows refuses a file

Smart App Control, a Windows 11 security feature, can refuse program files that aren't signed, even ones it allowed yesterday. It once refused a file that an earlier Key Box needed. On Windows, Key Box now needs no packages beyond Python itself, and Python from python.org is signed.

If Windows ever refuses Python too, Key Box can't start, and the recovery words don't help until it does. Your keys stay in the box, encrypted. [What to do](SECURITY.md#if-windows-refuses-a-file). **For every key, know how to make a new one at its service.**

## Not tested yet

**By real use**
- Key Box switched to Windows' own encryption on 29 December 2026, so that part has had little use. Tests check that boxes made before the switch still open.
- Only one person has used it, on one PC. A script has also followed the README on clean Windows machines at GitHub, with Python 3.12 to 3.15: install, set up, add and use a key, update, uninstall. There a stand-in played Windows Hello and the person's clicks, and Smart App Control was off.
- Codex hasn't been tried with it. Antigravity was tried only with an older version, 1.1. Grok was tried once with 1.3: it ran one command with a key, after a yes, and we saw no sign that it saw the key.
- Of the six services that Key Box tests keys with, only OpenAI's answer has been seen live. The other five addresses, the links to all the key pages, and what a key from each service looks like were written from memory.
- Windows contrast themes and screen readers. Expect Narrator to miss parts of the windows.

**By attack**
- Two reviews and a code scan tried to break it, and every problem they rated must-fix is fixed. They used stand-ins for Windows Hello and for the windows. Nobody has attacked the installed app with real Windows Hello on a separate PC.
- Whether your face can approve a request while you just sit there. That is why we recommend a PIN or a fingerprint.

**On other setups**
- The pause for your AI's browser, on a PC that has no Git Bash at all.
- Moving a box between a GitHub install and any future Microsoft Store install.

## Known problems, not fixed

About 30 smaller problems are known. In our reviews, none of them gave an AI tool a key without a yes. These are the ones that could affect you:

**When you use it**
- The approval window takes about 0.9 seconds to appear.
- Moving a key out of a `.env` that is a link to another file leaves the real file as it was, with the key still in it. Windows doesn't let most accounts make such links.
- Moving the same file twice within one second keeps only the second backup. The keys themselves are safe in the box.
- If a `.env` is half broken, adding a key saves it but can still print an error. `keybox list` shows whether it's there.
- The pause for your AI's browser ends after 15 minutes, even if you're still changing the key.
- Some error messages name the wrong cause, for example when the box is damaged.
- `keybox start-over` doesn't say who asked for it. It refuses to start for an AI tool it recognizes.

**When you read a window**
- In the older windows (`edit`, `migrate`) very long text can run past the edge.
- A very long key name can push other text out of view, and look-alike letters in a name aren't pointed out.
- `keybox test` shows the address your key goes to, but not the header it goes in.
- If a `.env` line puts a key into `PATH`, the window doesn't warn you.

**When a program that already runs as you tries**
- It can edit the record that says which service a key belongs to, so that the key is tested with another of the six built-in services.
- It can copy back an old settings record, from when you had a protection off, or an old encrypted backup, which `keybox migrate --undo` would then write out.
- It can change your Windows sign-in variables, so that a changed setting looks normal to Key Box.
- It can set `GIT_CEILING_DIRECTORIES` and run your command from a subfolder, so that Key Box skips adding the git guard and nothing says so.
- It can use `GIT_DIR` to make the git check go to another project, or `KEYBOX_HOME` to stop the browser pause.
- It can put a program behind a folder link, so that the window doesn't say the program is inside your project.
- By asking you to move a `.env` in, it can learn whether a guess at a key's value is right. That needs your yes.

**In the log**
- A key with letters or digits stuck directly to it, typed into a command, is logged as typed. It was already in that command.
- If the disk fills up, the last line of the log can be cut short.
