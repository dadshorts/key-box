# How to use Key Box

Short steps for each job. Nothing installed yet? Start with the [README](../README.md#from-download-to-your-first-key). Every command, setting and error message is in the [reference](reference.md).

Most jobs start with a sentence to your AI. No AI? Type the command instead, in PowerShell, in your project's folder.

| I want to... | Say to your AI | Or type |
|---|---|---|
| [Start my app](#start-your-app) | "Start the app." | `keybox run -- npm run dev` |
| [Add a key](#add-a-key) | "Add my OpenAI key." | `keybox add OPENAI_API_KEY` |
| [Use a key in another project](#use-a-key-in-another-project) | "Use my OpenAI key here too." | `keybox add OPENAI_API_KEY` |
| [Swap a key for a new one](#swap-a-key-for-a-new-one) | "Replace my OpenAI key." | `keybox replace OPENAI_API_KEY` |
| [Get rid of a key](#get-rid-of-a-key) | "Remove my OpenAI key." | `keybox remove OPENAI_API_KEY` |
| [Move keys out of a `.env` file](#move-keys-out-of-a-env-file) | | `keybox migrate .env` |
| See which keys I have |  | `keybox list` |
| See who used a key |  | `keybox log` |

## When Key Box asks

1. **Read the sentence.** For example: "Claude Code wants OPENAI_API_KEY to run npm run dev in corner-bookshop."
2. **Right?** Leave the keyboard alone for a second. Windows Hello opens by itself. Use your PIN or fingerprint.
3. **Wrong, or you didn't expect it?** Press Esc. Nothing runs.

An extra line under the sentence means something is new here. If you can't explain it, press Esc.

**A magenta window means stop and look.** Key Box asks you to type the project's name first. Type it only if you meant this to happen.

## Start your app

1. Ask your AI to start it, or put `keybox run --` in front of the command you normally use.
2. Read the sentence and approve.

The app gets its keys for that one run. Next time, Key Box asks again.

## Add a key

1. Ask your AI, or type `keybox add` and the key's name. Key Box opens its own window.
2. Click the link in the window. It opens the service's page for making keys. For a service Key Box doesn't know there is no link, so go there yourself.
3. Make the key and copy it.
4. Click Key Box's window and paste.
5. Check that the first and last characters and the length match what you copied. Press Enter.
6. Approve with Windows Hello.

What the window says next:

| It says | It means |
|---|---|
| "Saved. It works." | Done. |
| "Saved, but not tested" | The service couldn't be reached. Key Box tests the key the first time you use it. |
| "Saved, but ... won't say if it works" | Start your app. If it runs, the key is good. |
| "Saved. Key Box can't check this one..." | Key Box doesn't know this service. Start your app to see if the key works. |
| "... refused this key. Nothing was saved." | Copy the right key and paste again. |

## Use a key in another project

1. Open your AI in the other project and say "Use my OpenAI key here too." There is nothing to paste.
2. The first time this project uses the key, the window is magenta. Type the project's name, then approve.

Want a separate key, so each project has its own bill? Say "Give this project its own OpenAI key."

## Swap a key for a new one

1. Say "Replace my OpenAI key."
2. Make a new key at the service, copy it, paste it into Key Box's window, press Enter and approve.
3. Start your app and check that it works.
4. If an app online uses the same key, change it there now.
5. Delete the **old** key at the service when Key Box says so. Key Box keeps checking until the service refuses it.

The app doesn't work on the new key? Type `keybox replace OPENAI_API_KEY --back`. Do this before you delete the old key.

## Get rid of a key

1. Say "Remove my OpenAI key." The window shows which projects still use it.
2. Approve. If a project still uses the key, click **Remove it** first.
3. Delete the key at the service. Key Box checks until the service refuses it, then erases its copy.

A removed key can't be brought back.

## Move keys out of a `.env` file

1. In PowerShell, in the project's folder, type `keybox migrate .env`.
2. Read the plan. It shows names, never keys.
3. In the window, choose **Allow**, then approve with Windows Hello. Each key moves into the box, and its line becomes a pointer such as `OPENAI_API_KEY=keybox:OPENAI_API_KEY`.
4. Start your app with `keybox run --` in front of the command.
5. It works? Type `keybox migrate --cleanup` to delete the encrypted backup. It doesn't? `keybox migrate --undo` puts the file back.

**A key that was ever in a chat or on GitHub isn't safe, even in the box.** [Swap it](#swap-a-key-for-a-new-one).

## When something goes wrong

Key Box prints one line that says what happened and what to do next. These are the common ones:

| What you see | Do this |
|---|---|
| "keybox is not recognized" | Close the window and open a new one. |
| The Windows Hello prompt doesn't appear | Look for a flashing icon on the taskbar and click it. |
| Two Windows Hello prompts, or one you didn't ask for | Cancel it. Key Box asks once per window. |
| "another Key Box window is still waiting for an answer" | Answer that window, then try again. |
| "is for you only" | Open PowerShell from the Start menu and run the command there yourself. |
| "vault file damaged" | Type `keybox restore`. |
| Windows Hello was reset, or this is a new PC | Type `keybox init --repair-hello`. You need your six recovery words. |
| You lost the paper with the six words | Type `keybox start-over`. |

Run the last three yourself, in a PowerShell window you opened from the Start menu. Anything else is in the [reference](reference.md#when-something-goes-wrong).
