# Persona template

The agent ships plain: it is called Bob and says short things in English. A
persona gives it a character instead. A persona is two files in your brain, not
code, and this folder is the place to start.

| File | What it does |
|---|---|
| `PERSONA.md` | The character sheet. Its `## For the model` section (first 800 characters) is added to the request that writes the morning brief's opening line |
| `VOICE.md` | The fixed lines: "Captured.", "Nothing open.", the evening check and so on, in the persona's words |

Facts never come from a persona. A line may change its words but not its
`{placeholders}`, so the numbers, dates and commands in it are always the
program's. Answers to lookups are written by the model in plain wording, whatever
the voice.

## Switch one on

1. Copy `PERSONA.md` to `agent/PERSONA.md` and `VOICE.md` to `agent/VOICE.md` in your
   brain. Put them on `main`; the agent has them after its next `sync`, because it
   never writes a note itself.
2. Write your character in `PERSONA.md`, and your versions of the lines in
   `VOICE.md`. A heading with no bullets keeps the plain line, so you can start
   with a few.
3. In `config.ini`, under `[agent]`, set `voice = persona`. `MUNSHI_VOICE=persona`
   does the same for one run. Set `name = ...` too if the persona has a name:
   the agent answers to it and signs its commits and its Signal profile with it.
4. Run the agent and watch its log. Every line that was dropped is named in a
   warning that begins `agent/VOICE.md:`.

`voice = plain`, or any value other than `persona`, turns it off again.
`VOICE.md` is read again whenever it changes.

## The format of VOICE.md

```
## captured
<!-- plain: Captured. -->
- Noted.
- In the log.

## reminder_dated
<!-- plain: Reminder saved for {date}. -->
- Logged for {date}.
```

- One `## <key>` heading for each kind of message. The keys are those of `PLAIN`
  in `munshi/voice.py`; the template lists all of them, each with its plain line.
- Each variant is one `- ` bullet on one line. The agent picks one at random, and
  never the same one twice running.
- A line is used only if its `{placeholders}` are exactly those of the plain
  line. A different set, an unknown key, or a placeholder such as `{0}` or
  `{date!r}` drops the line, and the log says which.
  The one exception is `{agent}`, the agent's own name: a persona speaking as
  itself may leave it out.
- A missing file, a missing key and a key with no usable line all fall back to the plain line.
- `<!-- comments -->`, other headings and ordinary prose are ignored.

## Make your own

1. Copy this folder to `personas/<name>/`, and keep it in your own repository or
   your brain. A persona that is yours does not belong in a public one by accident.
2. Write `PERSONA.md`, then the lines in `VOICE.md`. Keep every number, date and
   command in the plain wording, and let the persona show in the words around it.
3. A face is optional: `deploy/set-avatar.sh path/to/image.png` sets a Signal
   profile picture. This repository ships none.
4. A couplet in the morning brief is optional and separate from the persona:
   `brief_couplet = true` in `config.ini`, with the poetry below. The `sher`
   command works whether or not it is on.

## Poetry

The couplets are not in this repository. `deploy/fetch-poetry.sh` downloads
them to your own machine, to `~/.local/share/munshi/` (set `poetry_file` in
`config.ini` to move the built file), from
[github.com/amir9ume/urdu_ghazals_rekhta](https://github.com/amir9ume/urdu_ghazals_rekhta).
The texts are the work of the Rekhta Foundation ([rekhta.org](https://rekhta.org));
the credit is theirs. Keep the downloaded files out of any repository, and read
the dataset's own terms before you share them.

Only poets who died before 1925 are kept: Ghalib, Mir, Zafar, Dagh, Wali, Anees,
Naji, Hali, Akbar Allahabadi and Khusrau. The list is `POETS` in
`munshi/poetry.py`. A model never writes, recalls or changes a verse. Code picks
a couplet from the file, quotes it exactly, and names the poet.

**Any corpus in the same shape works.** The built file, `shers.jsonl`, is UTF-8
with one couplet per line, each a JSON object with four keys:

```
{"id": "dil-e-naadaan#1", "poet": "Ghalib", "ghazal": "first line of the ghazal", "lines": ["first line of the couplet", "second line of the couplet"]}
```

- `id`: unique for each couplet. A couplet is not shown again for a year, and the id is how that is remembered.
- `poet`: the name shown under the couplet. Asking for a poet by name (`sher by mir`) only understands the names in `POET_NAMES` in `munshi/poetry.py`.
- `ghazal`: the ghazal's first line, to find it again.
- `lines`: exactly two lines, in Roman script. `fetch-poetry.sh` drops any line over 75 characters, which wrap badly on a phone.

If any line of the file is unreadable or lacks a key, the whole file is ignored
and the agent answers as if it had no diwan. Check a new file with
`python3 -m munshi --once "sher"`.
