# Key Box

A locked box on your Windows PC for the API keys your AI coding tools use.

Your AI asks for a key. Key Box shows you one sentence: who is asking, which key, what will run, and in which folder. You approve with Windows Hello, and only that command gets the key. (Key Box works out who is asking from program names. That is a hint, not proof.)

> **Early release, 1.3.0.** Until now it has been used on one person's PC. [What hasn't been tested](KNOWN-ISSUES.md) is written down. For every key you put in, know how to make a new one.

**Windows 11 today. A Linux version is in development and isn't ready to use.**

**Only for tools that run on this PC.** Cloud agents and other computers can't reach Key Box, so they need keys of their own.

## What it does

- **Keys stay out of your files.** Your project's `.env` holds a line like `OPENAI_API_KEY=keybox:OPENAI_API_KEY`. The key itself is encrypted in the box.
- **You say yes each time.** Every command that uses a key needs its own yes with Windows Hello.
- **You never paste a key into a chat.** Key Box opens its own window for that.
- **It catches common accidents.** If a command prints a key, your AI sees `****`. A check in git stops a commit that contains a key.
- **It reminds you.** Every key has a date. A notice comes 14, 7 and 1 days before it.

Your keys are stored only on this PC. After setup, Key Box goes online only to test a key, and only after your yes. The installer downloads one build tool, setuptools, from PyPI, Python's package site.

Key Box stops accidents. It can't stop malware that already runs under your Windows account, and once you approve a command, that command can do anything with the key. [SECURITY.md](SECURITY.md) lists what is covered and what isn't.

## From download to your first key

**You need**

- Windows 11
- [Python 3.12 or newer, 64-bit, from python.org](https://www.python.org/downloads/). The "Python 3.x" apps in the Microsoft Store won't work.
- Windows Hello, turned on in Settings > Accounts > Sign-in options. Use a PIN or a fingerprint. Face can approve just because you're sitting there.

**If your PC has Smart App Control on,** leave it on. It can refuse program files that aren't signed, so Key Box brings none and Python should come from python.org. [If Windows refuses a file](SECURITY.md#if-windows-refuses-a-file).

### 1. Get the files

On this page, or on your own fork, choose **Code > Download ZIP**. Right-click the zip and choose **Extract All**. (`git clone` works too.)

Open the folder that has `install.ps1` in it. GitHub's zip puts it one folder down. Right-click an empty spot there and choose **Open in Terminal**.

### 2. Install

Run these two lines. The first clears the "came from the internet" mark that Windows puts on downloaded files, because Smart App Control refuses marked files.

```powershell
Get-ChildItem -Recurse | Unblock-File
powershell -ExecutionPolicy Bypass -File install.ps1
```

It prints each step and ends with `DONE`. The first install can take a few minutes, because it downloads its build tool, and Python too if python.org's install manager hasn't yet. It needs no administrator rights.

### 3. Set up

Open a **new** PowerShell window from the Start menu, not one inside your AI tool, and run:

```powershell
keybox setup
```

1. Write down the six recovery words on paper. You need them if Windows Hello is reset or you move to a new PC.
2. Type them back.
3. Approve with Windows Hello, up to three times.
4. Press Enter to connect the AI tools it found.

What it can connect today:

| Tool | What setup does |
|---|---|
| Claude Code | The instruction, rules that keep its file tools out of `.env` files, and a pause for its browser while you change a key |
| Antigravity | The instruction only |
| Codex | Shows you one line to paste |
| Grok and others | Not looked for. Follow [docs/agents.md](docs/agents.md) |

### 4. Add your first key

Close and reopen your AI tool, so that it finds Key Box. Open it in your project's folder and say:

> Add my OpenAI key.

Key Box opens its window. Make the key at the service, copy it, click Key Box's window and paste. Key Box shows the first and last four characters and the length. If that matches what you copied, press Enter, then approve with Windows Hello.

**It worked when the window says "Saved. It works."** Key Box tests keys from Anthropic, OpenAI, Google Gemini, DeepSeek, OpenRouter and xAI. For any other service it says that it can't check the key.

Not using an AI tool? Run `keybox add OPENAI_API_KEY` in the project's folder instead.

### 5. Use it

Ask your AI to start your app. It puts `keybox run --` in front of the command:

```powershell
keybox run -- npm run dev
```

Read the sentence. If it's right, approve with Windows Hello. If it isn't, press Esc and nothing runs.

## After that

- **Replace or remove a key:** "Replace my OpenAI key." "Remove my OpenAI key."
- **Move keys out of a `.env` you already have:** [docs/guide.md](docs/guide.md#moving-keys-out-of-a-env-file)
- **Every command, setting and error message:** [docs/guide.md](docs/guide.md)
- **One page for someone who already has it installed:** [docs/day-one.md](docs/day-one.md)

**Update:** download the new version and do step 2 again. Your keys stay where they are. Key Box doesn't check for updates.

**Uninstall:** `powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1`, from the same folder. It puts your AI tools' settings back and leaves your keys in `%LOCALAPPDATA%\KeyBox`. Projects with the git check will then stop every commit until you take Key Box's lines out of their git hooks. The uninstaller shows you which lines.

## Changing the code

```powershell
py -m pip install -c constraints.txt -e ".[dev]"
py -m pytest
```

The tests use made-up keys and stand-ins for Windows Hello, so they also run on Linux. Everything that only Windows can do is in `src/keybox/platform/windows/`. `constraints.txt` has the exact package versions the tests ran with. `keybox list`, `log` and `check` can print JSON for other programs: [docs/json.md](docs/json.md).

Found a security problem? [Report it privately](SECURITY.md#report-a-security-problem). For anything else, open an issue. Never put a real key in one.

## License

[MIT](LICENSE). The recovery words come from the [EFF Large Wordlist](https://www.eff.org/dice), CC BY 3.0 US.
