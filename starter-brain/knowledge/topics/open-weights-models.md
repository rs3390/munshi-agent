---
type: topic
tags: [open-weights, local-models, qwen]
takeaway_status: complete
---

# Open-weights models

## What they are

Models whose weights you can download and run yourself. Qwen, Llama,
Mistral, Gemma. A program like Ollama loads one and serves it on your
own machine.

## Why I care

- Some customers will not let factory data leave the building.
- A small model on a cheap box can do the sorting step. Bob runs on one.

## What they cannot do yet

The hard reasoning step. Small models sort well and reason badly.

## My takeaway

Small model on site for the simple steps. Big model for the hard one,
with the customer's say-so. Decide per step, not per product.
