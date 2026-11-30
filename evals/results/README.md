# Published eval runs

The raw results behind the numbers in the README.

- `answers-*.md`: the answer eval. Every question, the agent's exact reply,
  pass or FAIL by the word check, and the seconds it took. Each file names
  the model, the run date and the commit it ran on.
- `commitments-<setup>-*.md`: the promise eval. For every note, the promises
  expected and found, the due dates, the person, the offer the agent would
  send, and the scores against the bar.
- `commitments-<setup>-*.jsonl`: the same run, one line per note, with the
  model's raw reply before the code worked out the dates, any error, and the
  timings (tokens read and written, and how fast). Use it to tell a model
  miss from a code miss, or to score a run again without running it again.

The word check is a first score. The scores in the Results tables of
`starter-brain/agent/evals/answers.md` and `commitments.md` were read by a
person; where they differ from a file here, that table says why.

Everyday runs go to `eval-results/`, which git ignores. A run lands here only
when it is written with `--out evals/results`:

    python3 -m munshi.eval_answers --out evals/results
    python3 -m munshi.eval_commitments --set starter-brain/agent/evals/commitments.md --setup B3 --out evals/results

These files live outside `starter-brain/` on purpose: `init` copies the
starter brain into every new brain, and these do not belong in yours.
