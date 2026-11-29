"""Talk to the agent from another machine: python3 -m munshi.remote "note ..."

Standard library only, and written to run on older Pythons, so it works with
the Python that ships on a Mac. Settings come from the environment:

  MUNSHI_URL     default http://127.0.0.1:8765
  MUNSHI_TOKEN   or a token file at ~/.config/munshi/token
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8765"
TOKEN_FILE = os.path.expanduser("~/.config/munshi/token")


class RemoteError(Exception):
    pass


def load_token():
    token = os.environ.get("MUNSHI_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(TOKEN_FILE, encoding="ascii") as handle:
            return handle.read().strip()
    except OSError:
        raise RemoteError(
            "no token. Copy it from the Pi with:\n"
            "  mkdir -p ~/.config/munshi && scp pi:.config/munshi/token ~/.config/munshi/token"
        )


def send(url, token, text, on_token=None, timeout=1200):
    """Send one message. Returns the final reply as a dict."""
    request = urllib.request.Request(
        url.rstrip("/") + "/message",
        data=json.dumps({"text": text, "stream": True}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
        method="POST",
    )
    final = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw in response:
                line = raw.strip()
                if not line:
                    continue
                item = json.loads(line)
                if item.get("type") == "token":
                    if on_token:
                        on_token(item.get("text", ""))
                elif item.get("type") == "error":
                    raise RemoteError(item.get("text", "the agent reported an error"))
                elif item.get("type") == "reply":
                    final = item
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RemoteError("the Pi rejected the token. Copy it from the Pi again.")
        raise RemoteError("the Pi answered with HTTP %d" % exc.code)
    except urllib.error.URLError as exc:
        raise RemoteError(
            "cannot reach the agent at %s (%s). Is Tailscale on, and the service running?" % (url, exc.reason)
        )
    except ValueError:
        raise RemoteError("unreadable reply from the Pi")
    if final is None:
        raise RemoteError("the connection closed before the reply was complete")
    return final


def show(final, wrote_live, show_stats):
    if wrote_live:
        print()
    else:
        print(final.get("text", ""))
    if final.get("sources"):
        print("Source: " + ", ".join(final["sources"]))
    for note in final.get("notes") or []:
        print("Note: " + note)
    stats = final.get("stats") or {}
    if show_stats and stats:
        print(
            "[%s: %ss total; read %s tokens in %ss; wrote %s tokens in %ss]"
            % (final.get("label") or "reply", stats.get("total_s"), stats.get("read_tokens"),
               stats.get("read_s"), stats.get("wrote_tokens"), stats.get("wrote_s"))
        )


def ask(url, token, text, show_stats):
    wrote = []

    def on_token(piece):
        wrote.append(piece)
        sys.stdout.write(piece)
        sys.stdout.flush()

    try:
        final = send(url, token, text, on_token=on_token)
    except RemoteError as exc:
        if wrote:
            print()
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n(stopped waiting; the Pi may still finish the request)")
        return 130
    show(final, bool(wrote), show_stats)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="munshi", description="Talk to the agent.")
    parser.add_argument("message", nargs="*", help="the message; leave empty for a conversation")
    parser.add_argument("--stats", action="store_true", help="print timings after each reply")
    parser.add_argument("--url", default=os.environ.get("MUNSHI_URL", DEFAULT_URL))
    args = parser.parse_args(argv)

    try:
        token = load_token()
    except RemoteError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    if args.message:
        return ask(args.url, token, " ".join(args.message), args.stats)

    print("Talking to the agent at %s. Control-D to leave." % args.url)
    while True:
        try:
            line = input("\nyou> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if line.strip() in ("/quit", "/exit", "/bye"):
            return 0
        if line.strip():
            ask(args.url, token, line, args.stats)


if __name__ == "__main__":
    raise SystemExit(main())
