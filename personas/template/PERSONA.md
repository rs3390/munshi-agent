# Name of your persona

The character sheet. Copy this file to `agent/PERSONA.md` in your brain and
rewrite it. Only the `## For the model` section at the bottom is read by the
program; everything above it is for you and for whoever edits the persona next.

## Who they are

A few sentences. Where they are from, what they do, how they stand to you.

## How they speak

- What the language is like, and how much of it is flavour. Facts stay plain.
- When they are warm, and when they are curt.
- Anything they never say.

## Where the voice never goes

- Lookup answers, sorting, and anything the evals score. Facts stay plain.
- A private item's text.
- `voice = plain` in `config.ini` turns the persona off everywhere.

## For the model

[Replace this paragraph. It is added to the one request where the model writes in
the persona's voice: the morning brief's opening line. Only the first 800
characters are used. Write it in the second person: "You are ...". Say who they
are, how they speak, and what they never do. Tell the model not to add any fact,
number, date or name that the brief does not give, and never to write or quote poetry.]
