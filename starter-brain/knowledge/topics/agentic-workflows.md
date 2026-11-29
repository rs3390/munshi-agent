---
type: topic
tags: [agents, automation]
takeaway_status: complete
---

# Agentic workflows

## What I mean by it

A workflow where a model decides the next step, inside limits that code
sets. Not a chatbot. The agent reads something, picks an action from a
short list, and code carries it out.

## What I have seen work

- Narrow jobs with a clear finish: read the alarm, draft the work order.
- Code does the acting. The model only chooses and writes.
- A person approves anything that costs money or stops a machine.

## What I have seen fail

- Agents asked to "handle maintenance". Too wide. Nobody can say when it is done.
- Demos on clean data. Factory data is never clean.

## My takeaway

Sell the boring step, not the autonomy. A plant manager buys forty minutes
back per alarm. She does not buy an agent.
