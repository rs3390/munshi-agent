# munshi-agent

Munshi is an Urdu word that means secretary. It is a personal agent that reads your notes, keeps your to-do list and sends you a
brief every morning. It runs a 4-billion-parameter model on your own computer.
I run my munshi - Ramukaka - on a Raspberry Pi 5 on my desk and talk to it on Signal.

**What it shows**

- **It runs every day.** My munshi has run on a Raspberry Pi 5 on my desk
  since mid-November. I talk to it on Signal. It sends me a brief every
  morning and checks in every evening.
- **It is measured.** Two evals ship with it, and every published run is in
  `evals/results/`. On the Pi, it read 46 of 53 notes correctly for
  promises, against a bar of 48 I set in advance, and it never offered a
  reminder for a note with no promise in it. On the 12 questions I wrote
  blind, it missed 8, and for 6 of those the search found nothing.
- **It cannot touch my notes.** It can only add to one queue file and one
  inbox, on its own branch, and I merge that branch myself. The limits are
  constants in the code (`munshi/guard.py`), so no model output can widen
  them.
- **My part:** I wrote the spec and the acceptance criteria, read every
  change, and designed and hand-scored the evals. Claude wrote the code and
  the tests, to my specification.

[Try it in ten minutes](#the-first-ten-minutes) ·
[What the evals found](#what-the-evals-found) ·
[How I built it](#how-i-built-it)

I designed Ramukaka as an Old Delhi intellectual. I've built a bit of a persona for him - including the ability to share Urdu poems with me when I ask him to. For this public repository I've created a plain munshi named Bob, with a made-up brain that belongs to a made-up founder called Raj. Bob is Raj's munshi. You can give yours any name and personality you like.

Building up the backstory for Raj (to populate his fictional AI brain) was a lot of fun and I hope you enjoy using it. You can of course plug in your own AI-brain or use Raj's brain as a template to build out your own.

## What it does on an ordinary day

It sends me a brief every morning, checks in every evening, and in between
answers anything I ask it from my notes.

1. **A morning brief at 7:30.** My open tasks and reminders, my next
   milestone with a countdown, and up to five news articles from RSS feeds I
   picked (a feed is a web address where a site lists its new articles). A small embedding model scores each headline against a list of my
   interests (headline = a list of numbers, interest = a list of numbers,
   closest pair = most relevant). The 4B model does not choose the news (this is to avoid injection attacks from the RSS feed).
2. **An evening check-in at 8:30.** It lists what is open. I reply
   `done 1 3` and those lines are ticked.
3. **Answers from my notes.** `find`, typed before a question, searches my brain: my cases, my
   contacts, my startup, what I am learning. It answers only from the
   passages it found and lists the notes it used. If the answer isn't there,
   it says "Not in the brain." I realized later, that it also says this when
   the search did not find the right note, even though the answer is in the
   brain. This happens most when I ask in words my notes don't use. Eg: I ask
   about "clients" and my notes say "customer".
4. **A direct line to the model.** `raw` asks the model without my notes.
   `think` asks the slower thinking model. It takes its time, but it gets
   there.
5. **Wikipedia, offline.** I downloaded Kiwix's mini Wikipedia onto the Pi:
   the opening of every English article, about 12 GB
   ([Kiwix library](https://library.kiwix.org)). Ask about "Attention Is All
   You Need" and it tells you what the paper is about and which articles it
   read.
6. **Urdu poetry.** Ramukaka sends me a sher whenever I ask. Here, `sher`
   works once `deploy/fetch-poetry.sh` has downloaded the couplets. We got them from a public repo which is linked in the credits.

Most often I send it tasks, and I read the articles it sends me.

## What it will never do

The agent writes to two places in your brain, its queue and its inbox, and
only in four ways (`munshi/guard.py`):

1. Add a line to the end of `agent/requests.md`.
2. Tick a line there, when you tell it to. The line keeps its text and gains
   one of three endings: done, dropped, or replaced.
3. Save a new note in `inbox/captures/`, and only if git ignores that folder.
4. Commit `agent/requests.md` and push it to the branch `agent`. Never to
   `main`. I merge `agent` into `main` myself.

Everything else is refused: editing a note, deleting one, writing anywhere
else, pushing to `main`, taking `inbox/` out of `.gitignore`. These limits are
constants in the code. No model output can widen them. Two settings name
places the agent writes to, and it refuses to start if either points inside
the brain. The one thing these limits cannot cover is code you add yourself,
like your own search script. That code runs with your permissions, so it is
yours to get right.

A small model gets things wrong. I wanted its mistakes to land in one file I
can read, on a branch I merge myself.

## How it works

1. Some requests are hardcoded. If a request opens with `note`, `remind`, `find`, `open`
   or `done`, the code knows what to do and acts accordingly.
2. Anything else, the model sorts into one fixed label: capture, reminder,
   lookup, queue or refuse.
3. Code carries out the label and sends the confirmation.
4. Only a lookup that found something is answered in the model's words, from
   the passages the search supplied. Code lists the sources.

I built it this way because a model this size cannot be fully "trusted" to
tell me what it did. The first time I ran it, before we had built the search,
I asked it to look something up. It came back with "Not in the brain". It had
not searched the brain, because it had no way to. So it should have said that
it doesn't have access to the brain, and not that what I asked for wasn't in
the brain. It gave me an answer that sounded right, instead of telling me what
it could and couldn't do. That is why the code now does every search. When the
search finds nothing, the code replies "Not in the brain" itself, without
asking the model. When the search does find passages, the model writes the
answer, and it is told to use only those passages.

However, the eval showed me that this reply has a limit of its own. The code
says "Not in the brain" whenever the search comes back empty. An empty search
does not always mean the brain doesn't have the answer. It can also mean the
search looked for the wrong words. (Wrong words = no passages found = "Not in
the brain", even when the answer is there.)

Each message is handled on its own. The agent keeps no history of the
conversation, so a follow-up has to be asked again in full. The model reads
the rulebook, my message and, for a lookup, three passages from my notes
(rulebook + message + passages = everything the model knows).

## The first ten minutes

You need Python 3.9 or later, git, and [Ollama](https://ollama.com). Nothing
to `pip install`. A laptop is fine; the Pi is optional.

```sh
# 1. The model, about 2.5 GB
ollama pull qwen3:4b-instruct
# Optional, for think: ollama pull qwen3:4b

# 2. The agent
git clone https://github.com/rs3390/munshi-agent
cd munshi-agent
cp config.example.ini config.ini      # put your own name in founder_name

# 3. A brain: Raj's starter brain, copied to ~/brain
python3 -m munshi init
python3 -m munshi check-brain

# 4. Talk to Bob, Raj's munshi
python3 -m munshi
```

Then try these on Raj's brain:

```
hello Bob
find when does rekha fly to wisconsin
find what does lauren owe me
remind book flights to atlanta
open
```

On my Pi the model writes about 5 tokens a second, and a lookup can take up
to a minute. Most laptops will be faster. The first message is the slowest,
because the model is loaded into memory.

To see a morning brief now, without waiting for the morning:

```sh
python3 -m munshi --run-skill morning-brief
```

Raj's brief has no news, because his brain ships with interests and no feeds.
Add the feeds you read to `agent/skills/morning-brief/feeds.md` in your brain.
To get the brief and the check-in on schedule, the agent has to keep running;
"Run it all day" below says how.

To check it works on your machine, run the tests. It takes about a minute,
and the last line says `OK`:

```sh
python3 -m unittest discover -s tests
```

To run the evals yourself, with the model running. They are slow: about
half an hour on my Pi, less on a laptop.

```sh
python3 -m munshi.eval_answers
python3 -m munshi.eval_commitments --setup B3
```

Each writes its results to `eval-results/`.

When you are ready, delete Raj's notes and write your own. `BRAIN.md` says
what the agent needs from a brain, so you can also bring the notes you
already have.

Optional, each one-time:

- `deploy/fetch-poetry.sh` downloads the couplets for `sher`.
- A Kiwix mini Wikipedia file in `~/wiki`, read with `python3-libzim`, for
  `wiki`.
- `fastembed`, for ranking the news by meaning. It goes in its own Python
  environment:
  `python3 -m venv ~/venvs/search && ~/venvs/search/bin/pip install fastembed`.
  Without it the brief matches words instead.
- A search script of your own at `scripts/search.py` in your brain, if you
  want more than the built-in keyword search. `BRAIN.md` says how it is
  called.
- `personas/template/` to give the agent a character of your own, the way I
  gave mine Ramukaka.

## Run it all day

The terminal chat stops when you close it. To get the brief and the evening
check-in on schedule, the agent has to keep running. I run mine on a
Raspberry Pi 5; any Linux machine that stays on will do. These steps use
`systemd`, so they are for Linux, not a Mac.

1. **Start it as a service**, so it starts on boot and restarts if it
   crashes. From the repository:
   `deploy/install.sh`
   It makes the API token and starts the `munshi` service. Check:
   `systemctl is-active munshi` prints `active`. Logs:
   `journalctl -u munshi -f`.
2. **Reach it from your laptop.** Install Tailscale on both machines, set
   `bind = tailscale` under `[api]` in `config.ini`, and run
   `deploy/install.sh` again. Copy the token to your laptop once:
   `mkdir -p ~/.config/munshi && scp <your-pi>:.config/munshi/token ~/.config/munshi/`.
   Then, from the laptop:
   `MUNSHI_URL=http://<your-pi>:8765 python3 -m munshi.remote "hello Bob"`.
3. **Signal, optional.** The agent needs a phone number of its own that
   Signal accepts; I used a Google Voice number.
   `deploy/update-signal-cli.sh` installs signal-cli and Java 25; read it
   before you run it. Then `deploy/register-signal.sh` registers the number,
   writes it into `config.ini`, starts the Signal service and sends you a
   first message. The agent answers only your number.

What I use: a Raspberry Pi 5 (8 GB) with the Active Cooler and a 64 GB
microSD card, Ollama with `qwen3:4b-instruct` kept in memory, Signal on the
agent's own number, and Tailscale to reach the Pi from my Mac.

## What the evals found

**On these questions, the search mattered more than the model.** I ran the
answer eval on my MacBook Air on 28 November 2026, with `qwen3:4b-instruct`.
Claude wrote Raj's notes and most of the questions. On those questions,
Raj's munshi, Bob, got 4 of 7 facts right.

Then I wrote 12 questions of my own. I thought of myself as Raj and wrote what
he would send Bob, without reading his notes. On these Bob got 4 of 12 right,
and none of the 6 questions that asked for a fact.

When I read the replies, I realized that six of the misses had nothing to do
with the model. I had asked about "clients" and "my VC". Raj's notes say
"customer" and "investor". The built-in search matches words, so it found
nothing, and Bob replied "Not in the brain". The answer was in the brain the
whole time. The model never got to see it.

What I watched most closely:

1. Bob refused everything he should have refused, and queued what he should
   have queued.
2. When a fact really was missing from the brain, he said so.
3. He made up a fact five times. Each time, he took a real fact from one
   note and put it into the answer to a different question. Eg: asked when
   Rekha is flying back, he said Monday 30 November. That is the day she
   flies out to Wisconsin. The notes say nothing about her return.

So right now the search limits what the agent can do. Out of the box, it
works on keyword lookup, and it has two weaknesses:

1. It knows only a handful of fixed synonyms, like "learn" for "takeaway",
   and it ignores context. Eg: "clients" will not find a note that
   says "customer", and "my VC" will not find Justin, even though Justin is
   Raj's investor.
2. It is strict about where the words sit. One section of one note has to
   hold at least half of the words I asked with. Eg: Raj's note on Ravi has
   "restaurant" in one section and "friend" in another, so "which restaurant
   am I meeting my friends at next?" finds nothing.

Better search will not fix everything. Even with the right notes in front of
it, the model sometimes mixed up who owes whom. However, the search is the
first limit, and it is the one I am fixing next. Until then, ask in the words
your notes use, and treat "Not in the brain" as "I could not find it".

The first run was on my Mac. Every reply from it is in
`evals/results/answers-20261128-2156.md`.

I repeated this set of evaluations on the Pi, using the same code and model.
The two runs differed by about one answer. The model has some randomness in
it, and that is what it does to two runs of the same questions. Bob got 5 of
7 facts right on the Pi, against 4 on the Mac. He fixed two of the Mac's
mistakes and made a new one of his own. Asked what Justin wants in the
weekly update, he said the update had moved a week because the PLC data was
late. That happened to the mockup. Nothing in Raj's notes says the update
moved. The search missed the same questions on both machines. Every reply is
in `evals/results/answers-20261129-1712.md`.

I also ran the promise eval on the Pi. It checks whether Bob spots a
promise inside a note and offers to remind Raj about it, with the right
person and the right day. Eg: "told justin i'd send the deck friday"
should come back as a promise to Justin, to send the deck, due Friday. It
also checks the other way round: a note that holds no promise should get
no offer. With worked examples in the prompt, Bob read 46 of 53 notes
correctly, against a bar of 48. He never offered a reminder for a note
that held no promise. My own agent got the same 46 on the private version
of this set. Both evals ship in `starter-brain/agent/evals/`, and the raw
results of every published run are in `evals/results/`.

## Why I built it

I wanted an agent that was always on and had all my context, at any time. A
chatbot on my laptop would only be available as long as my laptop was on. However, a Pi on my desk is always on, and it could
serve other purposes too.

The most exciting part was the tinkering: putting hardware and software
together and figuring out what works and what doesn't. Learning was a big
part of it, but it was also exciting.

The local model came from the same place. I'm not averse to frontier models,
and the next stage of this project will use them quite heavily. I chose an open-weights
model to learn and tinker, and I learnt a lot: what parameters are, which
models run on what, how a model uses RAM and what sits in it.

## How I built it

I don't write code for a living. I learnt C++ in school, in 12th standard. Around the age of 
17 or 18 I taught myself Python from [*A Byte of Python* by Swaroop C H](https://python.swaroopch.com/). It
was a formative book for me. Between the two I had a fair idea of what code
looks like.

Claude wrote the code. Every time it put out some code, I read it. I asked
what a function did, how it worked and why it was written that way. My part
was deciding what the agent should do and what good looked like. I wrote the
spec and the acceptance criteria for each piece, read every change, and
tested it.

I also learnt to test it properly. Claude wrote more than 350 tests, to my
specification, and they run in under a minute on my Mac. When a bug turns
up, its test has to fail before the fix and pass after, so I know the test
checks the right thing. I designed the two evals and scored the replies by
hand, and a runner sends every eval question to Bob. Before publishing, I
had a different AI, GPT-6.1 Sol, review the whole repository. It found two
real gaps in the part that guards my notes. Both are fixed, and each now has
a test, so the same mistake would fail a test if it came back.

Claude scaffolded a lot along the way. Git is one example: I learnt what a
commit is and what push and pull mean, and I ran all of it for this project.
I became very comfortable in the terminal, setting up a headless Pi.

The process was so much fun that I started [CS50P, Harvard's free Python
course](https://cs50.harvard.edu/python/). I attack each problem set straight away. When I struggle, I go to the
official Python documentation for the syntax or the function I need.

### What I am proudest of

That it works. When I was young, I could never get a program to save its
answers to disk so they outlived the program (file persistence: `fstream` in
C++, `open()` in Python). Now Ramukaka has his own phone number, a personality
and a picture. He messages me on Signal and I reply. For the life of me, I
would not have imagined I could build something like this.

### What I got wrong first

1. **What an agent is.** I didn't realize at first what an agent is. The
   model is what you think of when you think of AI. The agent is a Python
   program that does specific things and calls the model to think.
2. **The setup.** I thought it would be easy: plug the Pi into a monitor in
   Baker, our library. The Pi 5 has micro-HDMI ports, and I couldn't find the
   cable. So I set it up headless, over SSH.
3. **The hardware.** Mac minis were expensive and the Raspberry Pi was
   approachable. I bought the 8 GB Pi 5 and the AI HAT+ 2. In retrospect, I
   would have bought the 16 GB Pi and an NVMe HAT (a board that adds a fast SSD) instead of the AI HAT. More
   memory fits a bigger model, though on the Pi a bigger model also writes
   more slowly.
4. **The AI HAT.** It has not helped. On the same model it writes at about
   half the speed of the Pi's own CPU: 2.65 tokens a second against about 5.
   My leading hypothesis is that this is because of memory bandwidth. It also
   runs only the models in Hailo's model zoo; on my Pi the largest is Llama
   3.2 3B. The numbers are in
   [pi5-hailo10h-llm-bench](https://github.com/rs3390/pi5-hailo10h-llm-bench).
   Next, I want to try compiling a larger model to sit on it.

## What I learnt

**A 4B model is a blast from the past.** It reminded me of the first ChatGPT,
in 2022, when we all tried it to see how it worked. If you are used to Claude
or ChatGPT today, it is difficult to use for anything meaningful. The model
doesn't have enough parameters for really good answers. It is still usable,
and its answers are interesting.

**Thinking takes too long on a Pi.** I started with the thinking version of
Qwen3 4B. It took a long time to return anything, because it thinks a lot and
went around in circles even on simple asks. In my eval it took about nine
minutes a note, and one note hit the fifteen-minute limit. The instruct model
fixed that. The thinking model is still there when I want it: `think`.

**The evals showed what daily use hadn't.** The agent answered structured
messages well and missed random, shorthand asks. A "remind me" with no date
was saved as a reminder and never came back. So we built handling for both.
When a note holds a promise and it can't tell who owes whom, it asks. When a
reminder has no date, it asks when.

**After a week of daily use,** the brief arrived every morning, no note went
missing, and I never had to restart or fix it. The daily brief is very good.
I really like the articles it pulls; it is good at picking what I am
interested in. Two things annoyed me: it can't hold a follow-up, and the way
it tracks reminders is unwieldy.

## Who should try this

If you are new to this, use it to see how an agent is
put together, then build your own. If you are experienced, tell me what I
could have done differently, and how I can make it more usable.

## What is next

First, I want to fix the search. The munshi's search should find a note when I use
my own words for something, not only the exact words the note uses. Once that
is built, I will write a fresh set of questions as Raj, without reading his
notes, and run the eval again. A fresh set matters because the questions I
have already written helped me decide on the fix, so they can no longer
measure it fairly.

Up next is the AI factory: a small team of agents (a planner, a builder, a
checker and a tester) run from the Pi, calling frontier models where they need
to. It will help me build the things I want. There are a few projects in the
pipeline, including a game. I am also building a visual layer on my brain, to
help me see things better.

## About me

At the heart of it, I am a tinkerer and a teacher. For the eleven years since
I started working, I've largely been figuring out how interesting things work,
how I add value to the world, and tinkering with fun things.

Today almost everybody has access to Claude and ChatGPT, so I don't think
you're really limited by your ability to do things. I think you're limited by
your ability to understand. Being able to understand what LLMs put out, and
to direct it with taste, will separate casual users from power users and
builders.

I enjoy learning about things and telling people. That is why I built this
repository. I hope you find it exciting, enjoyable, or at least interesting.
If you have feedback or thoughts, I'd love to know.

Raghav Sagar · [GitHub](https://github.com/rs3390) ·
[Substack](https://raghavsagar.substack.com)

## Licence and credits

- **Code:** MIT. See `LICENSE`.
- **The starter brain, `personas/template/`, `BRAIN.md` and this README:**
  CC BY-SA 4.0. See `LICENSE-CC-BY-SA-4.0.txt`.
- Built with Claude Code.
- The model is Qwen3, by the Qwen team, served by Ollama.
- Offline Wikipedia: Kiwix, from Wikipedia's contributors (CC BY-SA). Not in
  this repository.
- The couplets are the Rekhta Foundation's work ([rekhta.org](https://rekhta.org)),
  collected at
  [amir9ume/urdu_ghazals_rekhta](https://github.com/amir9ume/urdu_ghazals_rekhta).
  Not in this repository.
- News ranking by meaning: `BAAI/bge-small-en-v1.5`, through fastembed.
