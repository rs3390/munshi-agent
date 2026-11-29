"""The brain's own search, scripts/search.py in the brain, run as a program.

The script keeps an index in the brain's .cache/ folder and searches by
keyword and by meaning. If it is missing, fails or takes too long, the
lookup falls back to the agent's built-in keyword search, so it never breaks.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from .search import Passage
from .search import search as builtin_search

log = logging.getLogger(__name__)

# The agent's own files and scratch space are never lookup answers.
# identity/ and skills/ added 2026-11-21: the founder's background and voice
# files and the session skills matched almost any question and crowded out
# the notes that answer it (the brain's agent/evals/answers.md).
SKIP = ("agent/", "inbox/", "tmp/", "identity/", "skills/")


def allowed(path: str) -> bool:
    """A passage the agent may use: a relative path inside the brain, outside SKIP.

    The brain's own script is the founder's code, but what it returns is still
    checked, so a script that forgets --skip cannot hand over a raw capture or
    identity/. inbox/ and the check added 2026-11-28 after an outside review."""
    parts = Path(path).parts
    if not parts or Path(path).is_absolute() or ".." in parts:
        return False
    return not any(path.startswith(prefix) for prefix in SKIP)


def available(cfg) -> bool:
    return (cfg.brain_path.expanduser() / cfg.search_script).is_file()


def search_brain(cfg, query: str, original: str) -> tuple:
    """(passages, "index" or "builtin"). `original` is the founder's own words;
    `query` may carry the model's rewrite as well."""
    brain = cfg.brain_path.expanduser()
    script = brain / cfg.search_script
    if not script.is_file():
        return builtin_search(brain, original, limit=cfg.max_passages), "builtin"
    python = Path(cfg.search_python).expanduser()
    command = [
        str(python) if python.is_file() else "python3",
        str(script),
        query,
        "--json",
        "--limit", str(cfg.max_passages),
        "--chars", str(cfg.search_chars),
        "--rare-from", original,
    ]
    for prefix in SKIP:
        command += ["--skip", prefix]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=cfg.search_timeout, cwd=str(brain)
        )
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip()[-300:] or f"exit {done.returncode}")
        results = json.loads(done.stdout)["results"]
        passages = [
            Passage(
                path=r["path"],
                heading=(r.get("heading") or "").split(" > ")[-1],
                text=r["text"],
                score=float(r.get("score") or 0),
                pending_takeaway=bool(r.get("pending_takeaway")),
                takeaway_status=r.get("takeaway_status") or "",
            )
            for r in results
            if allowed(str(r["path"]))
        ]
        if len(passages) < len(results):
            log.warning("brain search returned %d passage(s) from folders lookups skip; dropped",
                        len(results) - len(passages))
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError, TypeError) as error:
        log.warning("brain search failed, using the built-in search: %s", error)
        return builtin_search(brain, original, limit=cfg.max_passages), "builtin"
    return passages, "index"
