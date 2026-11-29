"""Settings, read from an INI file. Standard library only."""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    """A setting is missing or unusable."""


@dataclass(frozen=True)
class Config:
    host: str = "http://127.0.0.1:11434"
    default_model: str = "qwen3:4b-instruct"
    reasoning_model: str = "qwen3:4b"
    num_ctx: int = 4096
    temperature: float = 0.3
    max_reply_tokens: int = 300
    answer_tokens: int = 120
    keep_alive: str = "-1"
    reasoning_keep_alive: str = "0"
    timeout_seconds: int = 900
    brain_path: Path = Path("~/brain")
    rulebook: str = "agent/AGENT_INSTRUCTIONS.md"
    name: str = "Bob"
    # The founder's own name, so the evals can tell a promise he makes to himself.
    # Empty means no name beyond "me", "I" and "the founder".
    founder_name: str = ""
    state_dir: Path = Path("~/.local/state/munshi")
    # Turn off to keep commits on the Pi without sending them to GitHub.
    push: bool = True
    # "plain" (English, the default) or "persona": the fixed lines come from agent/VOICE.md
    # in the brain and the character from agent/PERSONA.md. Anything else is read as plain.
    voice: str = "plain"
    # A couplet from the diwan at the end of the morning brief. Off by default; needs a
    # couplet file (deploy/fetch-poetry.sh). It does not depend on the voice.
    brief_couplet: bool = False
    # Built by deploy/fetch-poetry.sh; kept on the Pi only.
    poetry_file: Path = Path("~/.local/share/munshi/shers.jsonl")
    max_passages: int = 3
    # The brain's own search: scripts/search.py in the brain, keyword plus meaning.
    # If it is missing or fails, lookups fall back to munshi/search.py.
    search_script: str = "scripts/search.py"
    # A Python with fastembed installed. Without it the script searches by keyword.
    search_python: Path = Path("~/venvs/search/bin/python")
    # Have the model turn the question into the names the notes use first.
    search_rewrite: bool = True
    search_timeout: int = 60
    search_chars: int = 450
    # Words that describe your own notes (a course name, a school), which the
    # query rewrite must not add to a search. Empty by default.
    rewrite_drop: tuple = ()
    # Signal, run by a separate service (python3 -m munshi signal).
    # account is the agent's own number; founder the only number it answers.
    signal_account: str = ""
    signal_founder: str = ""
    # The founder's Signal ID, for when Signal hides his number from the agent.
    signal_founder_uuid: str = ""
    signal_cli: str = "signal-cli"
    signal_outbox_seconds: int = 60
    # An emoji on your message once a note is saved, an item ticked, and so on.
    signal_reactions: bool = True
    # The API. "tailscale" means this machine's Tailscale address.
    bind: str = "127.0.0.1"
    port: int = 8765
    token_file: Path = Path("~/.config/munshi/token")
    # Optional dead-man's switch: a URL fetched on a timer while the service is healthy.
    heartbeat_url: str = ""
    heartbeat_minutes: int = 30
    # Promise spotting on notes: "off", or an eval setup ("A", "B3", "D").
    # The offer arrives a little after the note, from the outbox. Nothing is
    # set until the founder replies yes. See munshi/offers.py.
    promise_setup: str = "B3"
    # The eval file in the brain; setups B to D take their worked notes from it.
    promise_eval: str = "agent/evals/commitments.md"
    # Offline Wikipedia for the `wiki` prefix: the folder holding the Kiwix .zim.
    wiki_dir: Path = Path("~/wiki")
    wiki_chars: int = 600

    @property
    def rulebook_path(self) -> Path:
        return self.brain_path.expanduser() / self.rulebook


def _words(text: str) -> tuple:
    """A comma-separated list as lower-case words, without blanks."""
    return tuple(word.strip().lower() for word in text.split(",") if word.strip())


def find_config_file(explicit: str | None = None) -> Path | None:
    """Return the settings file to use, or None to run on defaults."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(f"settings file not found: {path}")
        return path
    from_env = os.environ.get("MUNSHI_CONFIG")
    if from_env:
        path = Path(from_env).expanduser()
        if not path.is_file():
            raise ConfigError(f"MUNSHI_CONFIG points at a missing file: {path}")
        return path
    default = REPO_ROOT / "config.ini"
    return default if default.is_file() else None


def load_config(explicit: str | None = None) -> Config:
    path = find_config_file(explicit)
    if path is None:
        return Config()

    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except configparser.Error as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc

    base = Config()
    try:
        cfg = Config(
            host=parser.get("model", "host", fallback=base.host).strip(),
            default_model=parser.get("model", "default", fallback=base.default_model).strip(),
            reasoning_model=parser.get("model", "reasoning", fallback=base.reasoning_model).strip(),
            num_ctx=parser.getint("model", "num_ctx", fallback=base.num_ctx),
            temperature=parser.getfloat("model", "temperature", fallback=base.temperature),
            max_reply_tokens=parser.getint("model", "max_reply_tokens", fallback=base.max_reply_tokens),
            answer_tokens=parser.getint("model", "answer_tokens", fallback=base.answer_tokens),
            keep_alive=parser.get("model", "keep_alive", fallback=base.keep_alive).strip(),
            reasoning_keep_alive=parser.get(
                "model", "reasoning_keep_alive", fallback=base.reasoning_keep_alive
            ).strip(),
            timeout_seconds=parser.getint("model", "timeout_seconds", fallback=base.timeout_seconds),
            brain_path=Path(parser.get("brain", "path", fallback=str(base.brain_path)).strip()),
            rulebook=parser.get("brain", "rulebook", fallback=base.rulebook).strip(),
            name=parser.get("agent", "name", fallback=base.name).strip(),
            founder_name=parser.get("agent", "founder_name", fallback=base.founder_name).strip(),
            state_dir=Path(parser.get("agent", "state_dir", fallback=str(base.state_dir)).strip()),
            push=parser.getboolean("agent", "push", fallback=base.push),
            voice=parser.get("agent", "voice", fallback=base.voice).strip().lower(),
            brief_couplet=parser.getboolean("agent", "brief_couplet", fallback=base.brief_couplet),
            poetry_file=Path(parser.get("agent", "poetry_file", fallback=str(base.poetry_file)).strip()),
            max_passages=parser.getint("agent", "max_passages", fallback=base.max_passages),
            search_script=parser.get("search", "script", fallback=base.search_script).strip(),
            search_python=Path(parser.get("search", "python", fallback=str(base.search_python)).strip()),
            search_rewrite=parser.getboolean("search", "rewrite", fallback=base.search_rewrite),
            search_timeout=parser.getint("search", "timeout_seconds", fallback=base.search_timeout),
            search_chars=parser.getint("search", "passage_chars", fallback=base.search_chars),
            rewrite_drop=_words(parser.get("search", "rewrite_drop", fallback="")),
            signal_account=parser.get("signal", "account", fallback=base.signal_account).strip(),
            signal_founder=parser.get("signal", "founder", fallback=base.signal_founder).strip(),
            signal_founder_uuid=parser.get("signal", "founder_uuid", fallback=base.signal_founder_uuid).strip(),
            signal_cli=parser.get("signal", "signal_cli", fallback=base.signal_cli).strip(),
            signal_outbox_seconds=parser.getint("signal", "outbox_seconds", fallback=base.signal_outbox_seconds),
            signal_reactions=parser.getboolean("signal", "reactions", fallback=base.signal_reactions),
            bind=parser.get("api", "bind", fallback=base.bind).strip(),
            port=parser.getint("api", "port", fallback=base.port),
            token_file=Path(parser.get("api", "token_file", fallback=str(base.token_file)).strip()),
            heartbeat_url=parser.get("api", "heartbeat_url", fallback=base.heartbeat_url).strip(),
            heartbeat_minutes=parser.getint("api", "heartbeat_minutes", fallback=base.heartbeat_minutes),
            promise_setup=parser.get("promises", "setup", fallback=base.promise_setup).strip(),
            promise_eval=parser.get("promises", "eval_file", fallback=base.promise_eval).strip(),
            wiki_dir=Path(parser.get("wiki", "folder", fallback=str(base.wiki_dir)).strip()),
            wiki_chars=parser.getint("wiki", "passage_chars", fallback=base.wiki_chars),
        )
    except ValueError as exc:
        raise ConfigError(f"bad value in {path}: {exc}") from exc
    outside_brain(cfg, path)
    return cfg


# Settings the agent writes to on its own. None may sit inside the brain, where
# a write would bypass the guard. Added 2026-11-28 after an outside review.
WRITES_TO = ("state_dir", "token_file")


def outside_brain(cfg: Config, path="the settings") -> None:
    """Raise ConfigError if a folder or file the agent writes to is inside the brain."""
    brain = Path(cfg.brain_path).expanduser().resolve()
    for name in WRITES_TO:
        target = Path(getattr(cfg, name)).expanduser().resolve()
        if target == brain or brain in target.parents:
            raise ConfigError(
                f"{name} in {path} is inside the brain ({target}). The agent writes there, "
                "and inside the brain only agent/requests.md and inbox/captures/ may change. "
                "Point it outside the brain."
            )
