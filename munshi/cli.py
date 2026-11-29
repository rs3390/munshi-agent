"""Talk to the agent from a terminal: python3 -m munshi"""

from __future__ import annotations

import argparse
import sys

from . import __version__, llm
from .config import ConfigError, load_config
from .guard import GuardError
from .loop import Agent

HELP = """\
Type a message and press Enter.

  note <text>        save a capture, without asking the model
  remind <text>      save a reminder; a day named in it becomes the due date
  private <text>     save it on the Pi only; the queue gets a pointer
  raw <question>     ask the model directly: no rulebook, no brain
  think <question>   ask the slower reasoning model directly
  status             queue length, branch, last push
  stop / resume      pause or resume all writes
  sync               bring main into the agent branch and push
  /stats             show or hide timings after each reply
  /quit              leave (Control-D also works)

Anything else is sorted by the model: capture, reminder, lookup, queue, refuse.
"""


def format_stats(reply: llm.Reply) -> str:
    s = reply.stats
    if not s:
        return ""
    parts = [
        f"{s['total_s']}s total",
        f"read {s['read_tokens']} tokens in {s['read_s']}s",
        f"wrote {s['wrote_tokens']} tokens in {s['wrote_s']}s ({s['wrote_rate']}/s)",
    ]
    if s["load_s"] >= 1:
        parts.append(f"loaded model in {s['load_s']}s")
    return f"[{reply.label or reply.model}: " + "; ".join(parts) + "]"


def answer(agent: Agent, text: str, show_stats: bool) -> int:
    """Send one message, print the reply as it is written. Returns an exit code."""
    wrote_live = []

    def on_token(piece: str) -> None:
        wrote_live.append(piece)
        sys.stdout.write(piece)
        sys.stdout.flush()

    try:
        reply = agent.handle(text, on_token=on_token)
    except (llm.ModelError, ConfigError, GuardError, OSError) as exc:
        if wrote_live:
            print()
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n(stopped)")
        return 130

    if wrote_live:
        print()
    else:
        print(reply.text)
    if reply.sources:
        print("Source: " + ", ".join(reply.sources))
    for note in reply.notes:
        print("Note: " + note)
    if show_stats and reply.stats:
        print(format_stats(reply))
    return 0


def warn_if_model_missing(cfg) -> str:
    """On a first run: say in one line if Ollama is down or the everyday model is not pulled.

    Only the everyday model: the thinking model is optional, used only by `think`,
    and says how to pull it when it is first asked for. (Checking both warned on
    every start after the README's quickstart; outside review, 2026-11-28.)"""
    line = llm.check_model(cfg.host, [cfg.default_model])
    if line:
        print(f"note: {line}", file=sys.stderr)
    return line


def main(argv=None) -> int:
    import sys

    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list[:1] == ["wiki-check"]:
        from . import wiki  # load_config is imported at the top; importing it here broke serve (2026-11-22)
        question = " ".join(args_list[1:]).strip()
        if not question:
            print('usage: python3 -m munshi wiki-check "<question>"')
            return 2
        print("\n".join(wiki.explain(load_config().wiki_dir, question)))
        return 0
    if args_list[:1] == ["init"]:
        from .init_brain import main as init_main

        return init_main(args_list[1:])
    if args_list[:1] == ["check-brain"]:
        from .check_brain import main as check_main

        return check_main(args_list[1:])
    if args_list[:1] == ["poetry-build"]:
        from .poetry import main as poetry_main

        return poetry_main(args_list[1:])
    parser = argparse.ArgumentParser(
        prog="munshi",
        description="The personal agent.",
        epilog="Also: `init [path]` starts a brain from the starter brain (default ~/brain); "
        "`check-brain [path]` checks a brain against BRAIN.md.",
    )
    parser.add_argument("--config", help="path to a settings file (default: config.ini in this folder)")
    parser.add_argument("--once", metavar="MESSAGE", help="send one message, print the reply, and exit")
    parser.add_argument("--stats", action="store_true", help="print timings after each reply")
    parser.add_argument("--run-skill", metavar="NAME", help="run one skill now, print it, and put it in the outbox")
    parser.add_argument("--check-feeds", action="store_true", help="fetch the news feeds and show their scores")
    parser.add_argument("--version", action="version", version=f"munshi {__version__}")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["chat", "serve", "token", "signal"],
        default="chat",
        help="chat (default): talk in this terminal. serve: run as a service. token: create the API token. "
        "signal: run the Signal bridge (its own service).",
    )
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "token":
        from .server import create_token

        try:
            path = create_token(cfg.token_file)
        except FileExistsError:
            print(f"a token already exists at {cfg.token_file.expanduser()}; leaving it alone")
            return 0
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"token written to {path}")
        return 0

    if args.command == "signal":
        from .signal_bridge import main as signal_main

        return signal_main(cfg)

    agent = Agent(cfg)

    if args.command == "serve":
        from .server import serve

        warn_if_model_missing(cfg)  # a warning only: the model may start after the service
        try:
            serve(cfg, agent)
        except (ConfigError, GuardError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.check_feeds:
        from datetime import datetime

        from .news import check

        print(check(agent, datetime.now().astimezone()))
        return 0

    if args.run_skill:
        from datetime import datetime

        from .skills import run_skill

        try:
            print(run_skill(agent, args.run_skill, datetime.now()))
        except KeyError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return 0

    warn_if_model_missing(cfg)

    if args.once is not None:
        return answer(agent, args.once, args.stats)

    show_stats = args.stats
    print(f"{cfg.name} is listening. Model: {cfg.default_model}. Type /help for commands.")
    while True:
        try:
            line = input("\nyou> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        command = line.strip().lower()
        if not command:
            continue
        if command in ("/quit", "/exit", "/bye"):
            return 0
        if command == "/help":
            print(HELP)
            continue
        if command == "/stats":
            show_stats = not show_stats
            print(f"(timings {'on' if show_stats else 'off'})")
            continue
        answer(agent, line, show_stats)


if __name__ == "__main__":
    raise SystemExit(main())
