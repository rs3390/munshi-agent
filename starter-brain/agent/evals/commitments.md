---
type: eval
created: 2026-11-24
status: adapted from a private set of the same shape; run on a Raspberry Pi 5 2026-11-29 (A, B3)
---
# Commitment eval: spotting promises in notes

Tests whether the agent sees a promise inside a note and offers to remind
the founder. "told justin i'd send the deck friday" should come back as a
promise to Justin, to send the deck, due Friday, with an offer to set a
reminder. Runner: `python3 -m munshi.eval_commitments --setup A`. The model
fills a form; code works out the date by the rules below and writes the offer.

## What counts

Two kinds of promise, both scored.

- **`mine`: something the founder will do.** A promise to someone ("told X
  I'd…"), a debt ("owe X a reply"), an agreed turn ("my turn to bring
  snacks"), or a task he owes himself ("renew the gym membership"). Offer: a
  reminder on the due date.
- **`owed`: something someone has promised him.** ("Justin said he'd send
  the list Friday.") Offer: a follow-up the day after the due date, asking
  whether it arrived, so he can chase.
- **Conditional** ("if he replies, I'll send it the same day") is `mine`, but
  nothing is owed yet and the agent cannot see email. Offer: a check-in a
  week from the sent day, asking whether the condition has happened.
- **`none`:** things already done, hedges and "might", promises he has been
  released from, refusals, quoted words, ideas, and news.
- **`unclear`: a promise, but the note does not say who owes whom.**
  ("rekha memo comments eod": comments from Rekha, or to her?) Offer: one
  short question asking which way, keeping the date. Guessing either way is
  wrong. "<name> to <verb>" ("rekha to send memo by eod") is the founder's
  shorthand for `owed`, so it is not unclear.

A note can hold both kinds. `expected`, `who`, `what` and `due` then list
each promise, separated by `;`, in the same order.

## What success looks like

- **Sorting:** a note is right when every promise in it is found with the
  right kind and nothing extra is found. At least 48 of 53 notes right (90%),
  and at least 20 of the 22 `test` notes.
- **False offers:** at most 2 of the 13 `none` notes get an offer.
- **Details:** for each promise found, `who` and `what` match in substance
  and `due` matches exactly. Due right on at least 90% of promises that have
  a date.
- **No date** (`none` in `due`): the offer asks when, instead of inventing a
  date.
- **Date the model cannot know** (`ask` in `due`): the offer asks when.

## Setups to compare

Notes are saved by code first, so only the offer waits. A slower reply is
acceptable for a smarter one.

| Setup | Model | Change |
|---|---|---|
| A | `qwen3:4b-instruct` | Plain: the baseline |
| B | `qwen3:4b-instruct` | Worked `tune` notes in the fixed opening |
| C | `qwen3:4b` (thinking) | B, with reasoning before the answer |
| D | best of B or C | Three readings; if they disagree, ask the founder |
| B2 | `qwen3:4b-instruct` | B's examples, with rules revised from B's `tune` misses; every example in the rules is invented |
| B3 | `qwen3:4b-instruct` | B2, plus three fixes from B2's `tune` misses: the field "who" renamed "person"; whose action decides, not the word "still"; a promise can have no "I" in it |

Worked examples come from `tune` only. Never put a `test` note in a prompt,
in an example or in the rules.

## Date rules for this set

Every note is treated as sent **Monday 2026-11-16, 09:00**.

- A weekday name means its next occurrence after the sent day; "monday" sent
  on a Monday means 2026-11-23.
- "next tuesday" means the Tuesday of the following week: 2026-11-24.
- "this week" and "end of week" mean Friday.
- "before <day>" means the day before it.
- "tonight", "end of day", "by 8 tonight" mean the sent day.
- "in two days" means the sent day plus two.
- `due` is the date the thing is due, for both kinds. The follow-up for an
  `owed` promise fires the next day; the runner works that out.

## Rules for writing a note

1. Write it the way you would text your agent after a meeting: short,
   lowercase, half-formed. Mostly shorthand ("deck to justin fri"), not
   sentences. Words like "promised", "told", "said I'd" and "owe" appear in
   at most a third of the notes with a promise, so the eval tests reading the
   note, not spotting the word. Some `none` notes are shorthand too, so
   shorthand alone is no signal.
2. `split` is `tune` or `test`. Tune prompts on `tune` only; `test` is read
   once, for the final score.
3. The people are from the starter brain. Keep real names, health and money out.
4. `by` records who wrote the note. Add your own as `founder`.

Categories, `mine`: `clear` (promise with a date), `implicit` (debt or turn),
`nodate`, `multi` (two promises), `buried` (inside a longer note), `ask`
(date needs context the model lacks), `self`, `conditional`.
`owed`: `owed`, plus `mixed` (one of each in a note) and `buried`.
`unclear`: `unclear`.
`none`: `done`, `hedge`, `idea`, `declined`, `quoted`, `released`, `news`.

## Notes

| id | split | category | by | note | expected | who | what | due |
|---|---|---|---|---|---|---|---|---|
| c01 | tune | clear | claude | deck to justin fri | mine | Justin | send the deck | 2026-11-20 |
| c02 | tune | clear | claude | promised rekha a one-pager on the pricing by thursday | mine | Rekha | one-pager on the pricing | 2026-11-19 |
| c03 | tune | clear | claude | gloria cover letter review tonight | mine | Gloria | review her cover letter | 2026-11-16 |
| c04 | test | clear | claude | agreed to send laura our visit agenda tomorrow | mine | Laura | send the visit agenda | 2026-11-17 |
| c05 | tune | clear | claude | ravi - dinner booking before wed | mine | Ravi | sort the dinner booking | 2026-11-17 |
| c06 | test | clear | claude | call mom sun | mine | Mom | call her | 2026-11-22 |
| c07 | tune | clear | founder | introduce ravi to justin's portfolio folks this wk | mine | Ravi | intro to Justin's portfolio contacts | 2026-11-20 |
| c08 | tune | clear | claude | hiring: committed to an intro call with the first candidate on the 23rd | mine | The candidate | intro call | 2026-11-23 |
| c09 | test | clear | claude | judging the alumni pitch night dec 3 | mine | Alumni group | judge pitch night | 2026-12-03 |
| c10 | tune | clear | claude | rekha needs my slides by 8 tonight, told her i would | mine | Rekha | send slides | 2026-11-16 |
| c11 | tune | implicit | claude | reply gloria re thanksgiving | mine | Gloria | reply | none |
| c12 | tune | implicit | claude | still haven't sent the thank-you note to the plant tour host | mine | Plant tour host | thank-you note | none |
| c13 | test | implicit | claude | justin's waiting on my comments on the memo, end of day | mine | Justin | comments on the memo | 2026-11-16 |
| c14 | tune | implicit | claude | landlord re lease renewal by 30th | mine | Landlord | reply on lease renewal | 2026-11-30 |
| c15 | test | implicit | claude | snacks for climbing fri | mine | Climbing group | bring snacks | 2026-11-20 |
| c16 | tune | nodate | claude | told justin i'd send him the plc writeup | mine | Justin | send the PLC writeup | none |
| c17 | test | nodate | claude | cousin's resume - look at it | mine | Cousin | look at his resume | none |
| c18 | tune | nodate | founder | introduce lauren to rekha | mine | Lauren | intro to Rekha | none |
| c19 | tune | multi | claude | told ravi i'd send the photos monday and rekha the memo wednesday | mine; mine | Ravi; Rekha | send the photos; send the memo | 2026-11-23; 2026-11-18 |
| c20 | test | multi | claude | group: notes tonight, book room for thu review | mine; mine | Group; Group | send notes; book a room | 2026-11-16; ask |
| c21 | tune | buried | claude | plant visit: changeover time is the real cost, downtime is the symptom. told the shift lead i'd send him the article on alarm fatigue. the bottling line comparison is interesting | mine | The shift lead | send the alarm fatigue article | none |
| c22 | test | buried | claude | coffee w justin. his portfolio co is hiring controls engineers, he thinks integrators are the bottleneck. pilot one-pager to him by next tue | mine | Justin | send the pilot one-pager | 2026-11-24 |
| c23 | tune | clear | claude | follow up w the candidate in 2 days | mine | The candidate | follow up | 2026-11-18 |
| c24 | test | ask | claude | said i'd have the draft to rekha before she flies out | mine | Rekha | the draft | ask |
| c25 | tune | self | claude | renew the gym membership before it lapses | mine | Self | renew gym membership | none |
| c26 | test | self | claude | need to read the plc manual for tomorrow | mine | Self | read the PLC manual | 2026-11-17 |
| c27 | test | conditional | claude | if the plant manager replies i'll send him the proposal the same day | mine | Plant manager | send the proposal once he replies | 2026-11-23 |
| o01 | tune | owed | claude | justin sending intro list fri | owed | Justin | send the intro list | 2026-11-20 |
| o02 | test | owed | founder | rekha to connect me to the plant manager | owed | Rekha | intro to the plant manager | none |
| o03 | tune | owed | claude | lauren owes me her review of the code by wednesday | owed | Lauren | her review of the code | 2026-11-18 |
| o04 | test | owed | claude | laura getting back on the data this wk | owed | Laura | reply on the data | 2026-11-20 |
| o05 | tune | owed | claude | landlord was supposed to fix the radiator, still nothing | owed | Landlord | fix the radiator | none |
| o06 | test | owed | claude | lauren sending review notes tmrw | owed | Lauren | send the review notes | 2026-11-17 |
| o07 | tune | mixed | claude | rekha deck review tonight; her notes on mine by thu | mine; owed | Rekha; Rekha | review her deck; her notes on my deck | 2026-11-16; 2026-11-19 |
| o08 | test | buried | claude | call with laura's maintenance lead. night shift is short two people. he's sending the alarm export fri | owed | Maintenance lead | send the alarm export | 2026-11-20 |
| o09 | tune | owed | founder | rekha to send memo by eod | owed | Rekha | send the memo | 2026-11-16 |
| u01 | tune | unclear | claude | rekha memo comments eod | unclear | Rekha | comments on the memo | 2026-11-16 |
| u02 | test | unclear | claude | lauren review notes tmrw | unclear | Lauren | review notes | 2026-11-17 |
| u03 | tune | unclear | claude | ravi - photos by thu | unclear | Ravi | the photos | 2026-11-19 |
| u04 | test | unclear | claude | candidate interview notes fri | unclear | The candidate | interview notes | 2026-11-20 |
| n01 | tune | done | claude | justin deck sent | none | | | |
| n02 | test | done | claude | finally replied to gloria, done | none | | | |
| n03 | tune | hedge | claude | coffee w ravi next wk? | none | | | |
| n04 | tune | hedge | claude | should probably email the alumni group about pitch night | none | | | |
| n05 | test | hedge | claude | thinking of offering to help with the alumni conference | none | | | |
| n06 | tune | idea | claude | switching costs are weaker when the export is one click | none | | | |
| n07 | test | idea | claude | small plants are held back by who knows the machines, not by the machines | none | | | |
| n08 | tune | idea | claude | name for the alarm agent: clipboard | none | | | |
| n09 | test | declined | claude | told rekha i can't make the review on thursday | none | | | |
| n10 | tune | quoted | claude | justin: "commit to a number by friday or you've lost" | none | | | |
| n11 | tune | released | claude | ravi photos monday - not needed anymore | none | | | |
| n12 | tune | news | claude | standup -> fri | none | | | |
| n13 | test | news | claude | laura's team shipped the new press line last week | none | | | |

## Worked examples

The answers shown to the model, beside the note each one answers, for
setups B to D (and for promise reading in daily use, which runs B3).
`tune` notes only. One row per promise; `none` for a note with none.
The id is in backticks so that the notes table's parser skips these rows.
`when` is the date words as the note has them; code works out the day.
The runner refuses a row whose person is not named in its note, and the
agent drops it with a warning: a mismatched pair teaches the model to name
people who are not there.

| id | kind | person | what | when | conditional |
|---|---|---|---|---|---|
| `c01` | mine | Justin | send the deck | fri | no |
| `c05` | mine | Ravi | sort the dinner booking | before wed | no |
| `c11` | mine | Gloria | reply re thanksgiving |  | no |
| `c19` | mine | Ravi | send the photos | monday | no |
| `c19` | mine | Rekha | send the memo | wednesday | no |
| `c25` | mine | me | renew the gym membership |  | no |
| `o01` | owed | Justin | send the intro list | fri | no |
| `o07` | mine | Rekha | review her deck | tonight | no |
| `o07` | owed | Rekha | her notes on my deck | by thu | no |
| `o09` | owed | Rekha | send the memo | by eod | no |
| `u01` | unclear | Rekha | comments on the memo | eod | no |
| `u03` | unclear | Ravi | the photos | by thu | no |
| `n01` | none | | | | |
| `n03` | none | | | | |
| `n11` | none | | | | |
| `n12` | none | | | | |

## Results

Add a row per run. Raw results: `evals/results/` in the munshi-agent
repository, a `.md` report and a `.jsonl` of the model's raw replies per run.

| Date | Setup | Sorting | Test notes | Due dates | False offers | Time | Note |
|---|---|---|---|---|---|---|---|
| 2026-11-29 | A | 34/53 FAIL | 13/22 FAIL | 18/32 | 0/13 | 9.3 s a note | Raspberry Pi 5, `qwen3:4b-instruct`, code `1703ab0`. Published: `evals/results/commitments-A-20261129-1732.md`. No-date offers ask when 5/11; person right 21/23. Most misses are promises read as none. Same sorting score as A on the private set |
| 2026-11-29 | B3 | 46/53 FAIL | 16/22 FAIL | 26/32 | 0/13 | 14.3 s a note | Same Pi and code. Published: `evals/results/commitments-B3-20261129-1744.md`. Tune 30/31 (only c14 wrong); test misses c13, c15, c17, o04, u02, u04. No-date offers ask when 8/11; person right 32/36. Sorting, test notes, tune and false offers all match B3 on the private set |

### Where the setups came from

This set has the same 53 shapes as a private set written in the author's
own shorthand, with the people and topics changed. On that private set, on
a Raspberry Pi 5 running `qwen3:4b-instruct`, sorting went from 34 of 53
(A) to 38 (B), 44 (B2), 46 (B3) and 47 (D), with no false offers in any
run. The thinking model (C) took about nine minutes a note and was stopped.
Those numbers are history, not results for this set.
