# Starter brain

A small, made-up brain so the agent has something to work with on day one.
It belongs to Raj, 31, of San Jose, who is building BrainAI with his
co-founder Rekha and is behind on most things. His munshi, his agent, is called Bob.

Everyone in here is fictional. Today, in this brain, is Tuesday 24 November 2026.

## What is where

| Folder | Holds |
|---|---|
| `knowledge/people/` | One note per person: who they are, who owes whom |
| `knowledge/topics/` | What Raj reads and thinks about |
| `knowledge/personal/` | Life outside the company |
| `startup/` | The company: where it stands and its projects |
| `identity/` | Who Raj is. Read by you, not searched by the agent |
| `agent/` | The agent's own files: its rules, its queue, its skills |
| `inbox/captures/` | Raw notes the agent saved. Git-ignored in a real brain |

## Make it yours

1. Delete Raj's notes in `knowledge/`, `startup/` and `identity/`, and
   write your own in the same folders.
2. Keep `agent/`, but empty Raj's queue: in `agent/requests.md`, delete
   every line below `## Queue`. Keep the heading.
3. Delete Raj's raw notes in `inbox/captures/`.
4. Run `python3 -m munshi check-brain` to check what is left.

The agent reads Markdown and nothing else. What it needs from any brain is
listed in `BRAIN.md` in the agent's repository.

Free to reuse and adapt: CC BY-SA 4.0.
