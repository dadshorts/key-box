# Key Box JSON output (`keybox/1`)

For a front end or a script. Three commands take `--json`:

```powershell
keybox list --json
keybox log --json [-n 100]
keybox check --json
```

## The rules

- **Never a value.** Nothing in this output is a secret, or is worked out from one: no values, no hashes or fingerprints, no lengths, no notes. It is built only from `meta.json` (names and dates) and `audit.log`.
- **No Windows Hello, no window.** These commands only read. `check --json` shows no pop-up and does not mark anything as warned, so the real daily check is unaffected.
- **One JSON object on standard output**, ASCII only (other characters are `\uXXXX` escapes), so any pipe or code page is safe.
- **Errors are not JSON.** On failure, standard output is empty, standard error has exactly one line (`keybox: <what went wrong> Next: <what to do>`) and the exit code is not zero (4 = there is no vault yet). Check the exit code before parsing. If you run Key Box through `powershell -Command`, read the line: PowerShell reports every non-zero exit code as 1.

## The envelope

Every answer has the same four fields:

```json
{
  "schema": "keybox/1",
  "command": "list",
  "generated": "2026-12-14T21:30:05-05:00",
  "items": []
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | Always `keybox/1` for this format. A change that could break a reader gets a new number. New fields may be added without one, so ignore fields you do not know. |
| `command` | string | `list`, `log` or `check`. |
| `generated` | string | When this was produced: ISO 8601, local time with its UTC offset. |
| `items` | array | The rows. May be empty. |

Dates are `YYYY-MM-DD`. Times are ISO 8601 with an offset. "No date" is `null`.

## `keybox list --json`

One item per key, sorted by name.

```json
{
  "name": "OPENAI_API_KEY",
  "kind": "api_key",
  "expires": "2027-03-31",
  "replace_by": null,
  "days_left": 107,
  "added": "2026-12-01",
  "last_used": "2026-12-14T09:12:44-05:00",
  "folders": ["c:\\users\\sam\\projects\\travelapp"],
  "warned": [],
  "service": "openai",
  "tested": "works",
  "replaced": null,
  "old_key": null,
  "old_key_dead": null,
  "went_back": null,
  "replace_soon": false
}
```

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The key's name. |
| `kind` | string | `api_key`, `token`, `password`, `db_url` or `other`. |
| `expires` | date or null | When the provider says the key stops working. |
| `replace_by` | date or null | When you planned to replace it. |
| `days_left` | integer or null | Days until the earlier of the two dates. `0` is today, negative is past due, `null` means the key has no date. |
| `added` | date | When the key was put in the box. |
| `last_used` | time or null | Last approved use. `null` if never used. |
| `folders` | array of strings | Folders the key has been used from (in any other folder, the window asks for the folder's name first). |
| `warned` | array of integers | Which of the 14, 7 and 1 day warnings have already popped up for the current date. |
| `service` | string or null | The built-in service that tests the key, or `null` for one Key Box doesn't know. |
| `tested` | string or null | What the service last said: `works`, `refused`, `not sure` (it answered, but won't say if the key works), `not tested` (no clear answer yet; tested at next use), `can't check` (unknown service) or `checked by your AI's test`. |
| `replaced` | date or null | When the key was last replaced. |
| `old_key` | string or null | The old key after a replace: `kept`, `still works`, `not sure`, `proven dead`, or `you told me it's deleted` (your word, not proven). |
| `old_key_dead` | date or null | When Key Box proved the old key dead. |
| `went_back` | date or null | When a replace was undone and the old key put back. |
| `replace_soon` | boolean | The key was moved in from a plain file, so it may have been seen. |

## `keybox log --json`

The audit events, oldest first. `-n` picks how many of the most recent ones (default 30).

```json
{
  "time": "2026-12-14T09:12:44-05:00",
  "action": "run",
  "result": "allowed",
  "agent": "Claude Code",
  "keys": ["OPENAI_API_KEY"],
  "command": "npm run dev",
  "folder": "c:\\users\\sam\\projects\\travelapp"
}
```

| Field | Type | Meaning |
|---|---|---|
| `time` | time | When it happened. |
| `action` | string | `run`, `add`, `edit`, `remove`, `migrate`, `migrate --undo`, `init`, `restore` and so on. |
| `result` | string | `allowed`, `denied` or `failed`. (`unreadable line` marks a damaged line in the log file.) |
| `agent` | string | Who it looked like: `Claude Code`, `Antigravity`, `Grok`, or the name of the parent program. May be empty. |
| `keys` | array of strings | Names of the keys involved. |
| `command` | string | The command line. A box value that was typed into a command shows as `****`. |
| `folder` | string | Where it was run. May be empty. |
| `which` | string | Only for a key test or a key's end during a replace: `old` or `new`. |
| `answer` | string | Only for a key test: what the service said. |
| `proof` | string | Only where a key ended: `proven dead` or `you told me`. |
| `masking` | string | Only for a run with `--no-scrub`: `off`. |

The first seven fields are always present. Text fields are `""` when there is nothing to say.

One limit, the same as for `keybox log` itself: a key of kind `password` that someone typed straight onto the command line of a run you then **allowed**, when that run didn't ask for that key, is not recognised and so not masked. (A denied or failed run logs only the program and how many arguments it had.) Key Box keeps no fingerprint of passwords to recognise them by (SECURITY.md says why). Values used the normal way, through `keybox:` pointers, never reach the log at all.

## `keybox check --json`

What the daily check would warn about right now. Empty when nothing is due.

```json
{
  "name": "STRIPE_SECRET_KEY",
  "which": "expires",
  "date": "2026-12-20",
  "days_left": 6,
  "status": "upcoming",
  "threshold": 7,
  "new_thresholds": [7],
  "message": "STRIPE_SECRET_KEY expires in 6 days (2026-12-20)"
}
```

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The key's name. |
| `which` | string | `expires` or `replace_by`: which date is the nearer one. |
| `date` | date | That date. |
| `days_left` | integer | Days until it. `0` is today, negative is past due. |
| `status` | string | `upcoming`, `due_today` or `past_due`. |
| `threshold` | integer | The tightest warning line the key has crossed: `14`, `7` or `1`. |
| `new_thresholds` | array of integers | Warning lines crossed that have **not** popped up yet. The next real `keybox check` will show a pop-up for these. Empty for a key that is listed only because it is due today or past due and has already been shown. |
| `message` | string | The same sentence the pop-up uses. |

A key is in this list when it has just crossed 14, 7 or 1 days, and every time once it is due today or past due. Items are sorted most urgent first. For every key with its dates, whether due or not, use `list --json`.
