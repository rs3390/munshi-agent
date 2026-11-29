# Published eval runs

The raw results behind the numbers in the README: every question, the
agent's exact reply, pass or FAIL by the word check, and the seconds it took.
Each file names the model, the machine's run date and the commit it ran on.

The word check is a first score. The scores in the Results table of
`starter-brain/agent/evals/answers.md` were read by a person; where they
differ from a file here, that table says why.

Everyday runs go to `eval-results/`, which git ignores. A run lands here only
when it is written with:

    python3 -m munshi.eval_answers --out evals/results

These files live outside `starter-brain/` on purpose: `init` copies the
starter brain into every new brain, and these do not belong in yours.
