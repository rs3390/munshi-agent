# What the agent needs from a brain

A brain is a folder of Markdown notes kept in git. The agent reads it,
adds to one file in it, and changes nothing else. `starter-brain/` is a
working example. This page says which parts of it the agent depends on,
so you can bring your own notes instead.

## Required

| What | Why |
|---|---|
| A git repository with a remote named `origin` | The agent commits its queue and pushes it |
| A branch `main` | Yours. The agent never writes to it |
| A branch `agent`, checked out in the agent's clone | The agent's own. It refuses to write on any other. You merge it into `main` yourself |
| A git name and email set in the clone | For the agent's commits |
| A `.gitignore` that ignores `inbox/` | Raw captures stay off the remote. The agent refuses to save one otherwise |
| `agent/AGENT_INSTRUCTIONS.md`, not empty | The rulebook: the fixed opening of everything the model is told |
| `agent/requests.md` | The queue, with a `## Queue` heading above its lines. The only tracked file the agent ever changes |

## The queue

One line per item, added at the end of `agent/requests.md`:

```
- [ ] 2026-11-21 10:15 | reminder | inbox/captures/2026-11-21-1015.md | due: -
```

- The stamp is when it was added.
- The type is one of `capture`, `reminder`, `task`, `skill`, `private`.
- The third field is a pointer to a capture file, or for a task its
  description: one line, no `|`, at most 300 characters.
- `due:` is a date, a date and time, or `-`.

The queue lines sit under the `## Queue` heading, one after another, with
no other text among them, and no line twice. The agent adds lines and ticks them. A ticked line keeps its text and
gains one of three fixed endings: done, dropped, or replaced. It never
edits or removes a line. You may do anything you like to the file on `main`.

## Captures

Each note you send becomes a file in `inbox/captures/`, named for the
minute it arrived (`2026-11-21-1015.md`), with a few lines of frontmatter
and your words below. These stay on the agent's machine.

## Your notes

Lookups read Markdown under these folders, wherever they exist:

`knowledge/` · `startup/` · `writing/` · `outputs/briefings/` · `chief-of-staff/`

- Files named `README.md` or `_template.md` are skipped. So is anything over 400 KB.
- A note is cut into passages at its headings. Short sections under
  clear headings are found best.
- Frontmatter is optional and is never quoted back.
- `agent/`, `inbox/` and `identity/` are never searched, by the built-in
  search or by a brain's own. `identity/` is for you to read: who you are.

### Unfinished thinking

If a note's frontmatter says `takeaway_status: pending`, the agent treats
its `## My takeaway` section as open questions, not conclusions, and says so.

## Starting and checking a brain

```
python3 -m munshi init [path]         # copy starter-brain/ to ~/brain (or path), ready to use
python3 -m munshi check-brain [path]  # check a brain against the table above
```

`init` refuses a folder that already holds anything. It copies the starter,
renames `dot-gitignore` to `.gitignore`, makes a git repository with a name and
email for the agent, makes a bare repository beside it (`brain` gets `brain.git`)
to be `origin`, commits, pushes `main`, and leaves you on `agent`. The raw
captures in `inbox/` are copied but, being ignored, not committed.

`check-brain` runs one check for each row of the Required table, then checks
every queue line. It says what is missing in plain words, with the command that
fixes it, and exits 0 only if everything passes.

## Optional

| What | What it switches on |
|---|---|
| `agent/skills/<name>/SKILL.md` | A scheduled job. Frontmatter: `name`, `schedule` (five-field cron, or `on request`), `status` (`active` runs; anything else does not). Two names have code behind them: `morning-brief` and `evening-checkin` |
| `agent/skills/morning-brief/feeds.md` | News in the brief. A `## Feeds` list of `- Name \| address`, a `## Interests` list, and an optional `min_score:` |
| `startup/context.md` with a `## Next validation milestones` numbered list | The first item appears in the brief. Written as "By the end of November 2026: …", it gets a countdown |
| `agent/PERSONA.md` with a `## For the model` section | A character for the brief's opening line, when `voice = persona`. First 800 characters |
| `agent/VOICE.md` | The agent's fixed lines in a persona's words, when `voice = persona`. One `## <key>` heading for each kind of message, one `- ` bullet for each variant; the keys are those of `PLAIN` in `munshi/voice.py`. A line whose `{placeholders}` differ from its plain twin's is dropped, and anything missing falls back to plain. See `personas/template/` |
| `agent/evals/commitments.md` | The promise-spotting eval set, and worked examples for some setups |
| `scripts/search.py` | Your own search, used instead of the built-in one. Called with the query, `--json`, `--limit`, `--chars`, `--rare-from` and `--skip`. If it is missing or fails, the built-in keyword search runs |

### Your own search script

`scripts/search.py` is run from the brain's folder as

```
python3 scripts/search.py "<query>" --json --limit 3 --chars 450 --rare-from "<the question as typed>" --skip agent/ --skip inbox/ --skip tmp/ --skip identity/ --skip skills/
```

It prints one JSON object and exits 0:

```json
{"results": [
  {"path": "knowledge/people/laura.md", "text": "Our pilot customer. She owns a metal stamping shop…",
   "heading": "Laura", "score": 0.42, "takeaway_status": "", "pending_takeaway": false}
]}
```

`path` and `text` are required: `path` relative to the brain, `text` the
passage. `heading`, `score`, `takeaway_status` and `pending_takeaway` are
optional. The agent drops any result whose path is absolute, leaves the
brain, or starts with one of the `--skip` folders. Any other exit, bad JSON
or a timeout, and the built-in search runs instead.

The script is your own code, run with your permissions. The agent's limits
below cover what the agent writes; they cannot cover a program you give it.

## What the agent will never do to a brain

Change a note. Delete anything. Write outside `agent/requests.md` and
`inbox/captures/`. Push to any branch but its own. These limits are
constants in `munshi/guard.py`. No model output can widen them.

Two kinds of thing sit outside them:

1. **Settings that name a place the agent writes:** `state_dir` and
   `token_file`. The agent refuses to start if either points inside the
   brain.
2. **Code you add yourself:** your own `scripts/search.py`, and the news
   ranking, which keeps its embedding model in the brain's `.cache/`
   folder. The starter brain's `.gitignore` ignores `.cache/`.
