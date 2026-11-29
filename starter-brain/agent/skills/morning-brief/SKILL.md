---
name: morning-brief
schedule: 30 7 * * *
status: active
---

# Morning brief

Every day at 7:30. Code builds it; the model writes only the first line.

## Steps
1. List reminders due today or overdue.
2. Give the first milestone in `startup/context.md`, with days left.
3. Count what is open in the queue.
4. Add news from `feeds.md` that matches the interests listed there.
5. Put the brief in the outbox.

To switch it off, set `status: draft`.
