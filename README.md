# Key Box

One locked place on your Windows PC for the API keys your apps and AI coding tools use. No command gets a key until you say yes.

## The problem

> I built this because I was tired of hunting for API keys in my notepad app, and wasting time finding, replacing and updating keys before I could test or deploy an app.

Keys scattered in notes and files are also easy to leak. An API key works like a password: whoever has it can use a paid service in your name, and on your bill. Most projects keep their keys in `.env`, a plain text file. AI coding tools like Claude Code read files and run commands in that same folder. So a key can easily end up in a chat, on GitHub, or in a command you never noticed.

## What Key Box does

1. **It keeps every key in one place.** Save a key once, and use it in any project on this PC. To swap it, say "Replace my OpenAI key." Every project that uses it gets the new one.
2. **It locks the key away.** The key is encrypted in the box. Your project's `.env` holds only its name: `OPENAI_API_KEY=keybox:OPENAI_API_KEY`.
3. **It asks you, every time.** When your AI needs a key, a window says who is asking, which key, what will run and where:

   > Claude Code wants OPENAI_API_KEY to run npm run dev in corner-bookshop.

4. **You approve with your PIN or fingerprint** (Windows Hello). Only that command gets the key. Press Esc and nothing runs.
5. **It catches accidents.** If the command prints the key, your AI sees `****`. If a commit contains the key, a git check stops it.

You never paste a key into a chat, because Key Box opens its own window for it. It also reminds you when a key is due to be replaced, 14, 7 and 1 days before.

## What it can't do

- **It stops accidents, not malware.** Once you approve a command, that command can do anything with the key. A harmful program already running under your Windows account isn't stopped.
- **It only works for tools that run on this PC.** Cloud agents and other computers can't reach Key Box, so they need keys of their own.
- **It works on Windows 11 today.** A Linux version is in development and isn't ready to use.
- **It's an early release, 1.3.0.** It has been used on one person's PC. For every key you put in, know how to make a new one.
- **The name in the window is a hint, not proof.** Key Box works out who is asking from program names.

Your keys are stored only on this PC. After setup, Key Box goes online only to test a key, and only after your yes.

## Where to read more

| You want | Read |
|---|---|
| To install it and add a key | [The five steps below](#from-download-to-your-first-key) |
| Short steps for each job | [docs/guide.md](docs/guide.md) |
| How it works, and why we built it this way | [docs/design.md](docs/design.md) |
| What is protected and what isn't, in full | [SECURITY.md](SECURITY.md) |
| What isn't tested or fixed yet | [KNOWN-ISSUES.md](KNOWN-ISSUES.md) |
| Every command, setting and error message | [docs/reference.md](docs/reference.md) |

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

It prints each step and ends with `DONE`. The first install can take a few minutes, because it downloads one build tool, setuptools, from PyPI, Python's package site, and Python too if python.org's install manager hasn't yet. It needs no administrator rights.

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
- **Move keys out of a `.env` you already have:** [docs/guide.md](docs/guide.md#move-keys-out-of-a-env-file)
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
