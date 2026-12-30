# How Key Box works, and why

A short design page, about five minutes to read. [SECURITY.md](../SECURITY.md) has the full detail behind every claim here.

## The problem

It started with a daily annoyance: hunting for API keys in a notepad app, and losing time finding, replacing and updating them before an app could be tested or deployed.

Scattered keys are also easy to leak. An API key works like a password: whoever has it can use the service in your name, and on your bill. Projects usually keep their keys in `.env`, a plain text file. AI coding tools read files and run commands in that same folder.

So there are three easy accidents:

- a key gets printed or pasted into a chat,
- a key gets committed to git and pushed,
- a command uses a key and nobody noticed.

**The goal:** each key is in one place and easy to swap, the app still gets its keys, the AI doesn't get to see them, and a person says yes each time.

**The limits we set:** free to run, everything stays on one PC, no account, and no extra server.

## How it works

The `.env` file keeps the key's name but not the key: `OPENAI_API_KEY=keybox:OPENAI_API_KEY`. The key itself is encrypted in the box. This is what happens when an AI tool runs `keybox run -- npm run dev`:

```mermaid
flowchart TD
    A["Your AI asks to start your app"] --> B["Key Box reads .env<br/>and finds names, not keys"]
    B --> C{"A window shows who is asking,<br/>which key, what runs and where"}
    C -->|"Esc, or no answer"| D["Nothing runs.<br/>No key leaves the box"]
    C -->|"PIN or fingerprint"| E["Windows Hello unlocks the box"]
    E --> F["Only the approved keys<br/>go to that one command"]
    F --> G["The app runs"]
    G --> H["Your AI sees the output,<br/>with any key shown as ****"]
```

Two safety nets sit around that:

- **Masking.** Key Box passes the command's output along and replaces keys with `****`.
- **A git check.** A hook stops a commit that contains a key from the box.

## The main choices

| We chose | Because | What it costs |
|---|---|---|
| **A yes for every command,** with no "always allow" | A standing yes would also cover commands you never saw | One more step each time you start something |
| **One sentence in the window.** It turns magenta only when something unusual happens | People stop reading a warning that always looks the same | The everyday window leaves out detail, such as what is inside a script |
| **Windows Hello as the lock,** not only as a question | Opening the box takes a signature that only Windows Hello gives, so going around the window isn't enough | Key Box can't be used on a PC without Windows Hello |
| **Six recovery words on paper** | Windows Hello can be reset, and PCs get replaced | Lose both the words and Hello, and the keys can't be recovered |
| **Names in `.env`, not keys** | A new key is changed once, in the box, and apps keep reading their settings the usual way | The app has to be started through Key Box |
| **Fingerprints for the git check** | It can spot a key without unlocking the box | It misses short values, passwords, and keys that were split or encoded |
| **No other packages on Windows.** It uses only Windows and Python | Windows refused an unsigned file from a package that an earlier version needed. The box must not depend on that | We wrote more of the code that talks to Windows ourselves |
| **Windows' own encryption** (AES-256-GCM) | We didn't want to write a cipher | None that we know of |

## What we gave up

- **Stopping malware.** A harmful program that already runs under your Windows account can read the memory of an approved command. Stopping that would take a second Windows account that holds the keys.
- **Every device but one.** There is no sync, and no phone or cloud agent can reach the box.
- **A one-click installer.** You need Python, and you install from PowerShell.

## The limits, in plain words

- **Once you approve, the command has the key.** It can do anything with it, including send it away. Read the sentence first.
- **Masking and the git check catch accidents.** They don't stop someone who is trying to get around them.
- **The name in the window is a hint.** Key Box works out who is asking from program names, and a program can fake its name.
- **It is an early release.** One person has used it, on one PC. Nobody has attacked the installed app on a separate PC with real Windows Hello.
- **Windows 11 only today.** A Linux version is in development.

The full lists: [what it protects and what it doesn't](../SECURITY.md), and [what isn't tested or fixed](../KNOWN-ISSUES.md).

## How it was tested

- **Automated tests** check the promises in SECURITY.md. They use made-up keys and a stand-in for Windows Hello, so they also run without a Windows PC.
- **Clean Windows machines.** A script follows the README from download to uninstall on fresh machines at GitHub, again with a stand-in for Windows Hello.
- **Attack reviews.** Two reviews and a code scan tried to break it. Every problem they rated must-fix is fixed, and the smaller ones are in [KNOWN-ISSUES.md](../KNOWN-ISSUES.md).

## Where things are in the code

| Folder or file | What it does |
|---|---|
| `src/keybox/cli.py` | The `keybox` commands, and the one path that every key takes to a command |
| `src/keybox/core/` | The box, encryption, masking, the git check and the log. Almost none of it depends on Windows |
| `src/keybox/platform/windows/` | The windows you see, Windows Hello and the daily reminder |
| `tests/` | The tests, and the stand-ins they use |
