"""A thin client for Ollama's chat API. Standard library only.

The agent talks to its model through one function, chat(). Moving the model
to another machine (Phase 4) means changing the host, nothing else.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional


class ModelError(RuntimeError):
    """The model could not be reached, or refused the request."""


@dataclass
class Reply:
    text: str
    thinking: str = ""
    model: str = ""
    stats: dict = field(default_factory=dict)
    label: str = ""  # what the agent did with the message
    sources: list = field(default_factory=list)  # brain files an answer drew on
    notes: list = field(default_factory=list)  # facts the code adds after the model's words


def _keep_alive_value(value: Optional[str]):
    """Ollama takes seconds as a number, or a duration such as "10m"."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return value


def _strip_leaked_thinking(text: str) -> str:
    """Drop reasoning that a thinking model wrote into its answer."""
    marker = "</think>"
    if marker in text:
        text = text.rsplit(marker, 1)[1]
    return text.strip()


def _rate(count: int, duration_ns: int) -> float:
    return round(count / (duration_ns / 1e9), 2) if duration_ns else 0.0


def _stats(chunk: dict) -> dict:
    read = chunk.get("prompt_eval_count", 0) or 0
    read_ns = chunk.get("prompt_eval_duration", 0) or 0
    wrote = chunk.get("eval_count", 0) or 0
    wrote_ns = chunk.get("eval_duration", 0) or 0
    return {
        "total_s": round((chunk.get("total_duration", 0) or 0) / 1e9, 1),
        "load_s": round((chunk.get("load_duration", 0) or 0) / 1e9, 1),
        "read_tokens": read,
        "read_s": round(read_ns / 1e9, 1),
        "read_rate": _rate(read, read_ns),
        "wrote_tokens": wrote,
        "wrote_s": round(wrote_ns / 1e9, 1),
        "wrote_rate": _rate(wrote, wrote_ns),
    }


def combine_stats(*parts: dict) -> dict:
    """Add up the timings of several model calls made for one message."""
    parts = [part for part in parts if part]
    if not parts:
        return {}
    total = {key: 0 for key in ("total_s", "load_s", "read_tokens", "read_s", "wrote_tokens", "wrote_s")}
    for part in parts:
        for key in total:
            total[key] += part.get(key, 0)
    for key in ("total_s", "load_s", "read_s", "wrote_s"):
        total[key] = round(total[key], 1)
    total["read_rate"] = round(total["read_tokens"] / total["read_s"], 2) if total["read_s"] else 0.0
    total["wrote_rate"] = round(total["wrote_tokens"] / total["wrote_s"], 2) if total["wrote_s"] else 0.0
    return total


def chat(
    host: str,
    model: str,
    messages: list,
    *,
    options: Optional[dict] = None,
    output_schema: Optional[dict] = None,
    keep_alive: Optional[str] = None,
    think: Optional[bool] = None,
    timeout: float = 900,
    on_token: Optional[Callable[[str], None]] = None,
) -> Reply:
    """Send a conversation to the model and return its reply.

    on_token, if given, is called with each piece of the answer as it arrives,
    so a slow model can be watched as it writes. output_schema, if given, is a
    JSON schema the reply must fit.
    """
    body: dict = {"model": model, "messages": messages, "stream": True}
    if options:
        body["options"] = options
    alive = _keep_alive_value(keep_alive)
    if alive is not None:
        body["keep_alive"] = alive
    if think is not None:
        body["think"] = think
    if output_schema is not None:
        # Restricts the model's reply to JSON of this shape.
        body["format"] = output_schema

    request = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    text: list = []
    thinking: list = []
    stats: dict = {}
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw in response:
                line = raw.strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ModelError(f"unreadable reply from the model: {line[:80]!r}") from exc
                if chunk.get("error"):
                    raise ModelError(str(chunk["error"]))
                message = chunk.get("message") or {}
                piece = message.get("content") or ""
                if piece:
                    text.append(piece)
                    if on_token:
                        on_token(piece)
                thought = message.get("thinking") or ""
                if thought:
                    thinking.append(thought)
                if chunk.get("done"):
                    stats = _stats(chunk)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace")).get("error", "")
        except Exception:
            pass
        if exc.code == 404 and "not found" in detail.lower():
            raise ModelError(f"the model {model} is not pulled. Run: ollama pull {model}") from exc
        raise ModelError(detail or f"the model server answered with HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ModelError(
            f"cannot reach the model at {host}: {exc.reason}. Is Ollama running? Start it with: ollama serve"
        ) from exc
    except TimeoutError as exc:
        raise ModelError(f"the model did not answer within {timeout:.0f} seconds") from exc

    return Reply(
        text=_strip_leaked_thinking("".join(text)),
        thinking="".join(thinking).strip(),
        model=model,
        stats=stats,
    )


def check_model(host: str, models, timeout: float = 3) -> str:
    """"" if Ollama answers and has every model; otherwise one line saying what to do.

    Used on a first run, so that a missing Ollama or an unpulled model is said
    plainly, with the command that fixes it, before anything else goes wrong."""
    request = urllib.request.Request(host.rstrip("/") + "/api/tags")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            have = {m.get("name", "") for m in json.loads(response.read().decode("utf-8")).get("models", [])}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return f"Ollama is not answering at {host}. Start it with: ollama serve (install it from https://ollama.com)."
    missing = []
    for model in dict.fromkeys(models):
        if model and model not in have and (":" in model or f"{model}:latest" not in have):
            missing.append(model)
    if not missing:
        return ""
    names = " and ".join(missing)
    verb = "is" if len(missing) == 1 else "are"
    return f"The model {names} {verb} not pulled. Run: " + " && ".join(f"ollama pull {m}" for m in missing)
