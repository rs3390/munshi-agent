"""The agent as a service: a small HTTP API in front of the agent.

Every way of reaching the agent other than its own terminal goes through
here: the Mac's command line now, a messenger bridge or a web page later.
The API adds no abilities. It delivers a message to the same loop, behind
the same write guard.

  GET  /health       no token needed; says only that the service is up
  GET  /status       the agent's status
  POST /message      {"text": "...", "stream": false}
  GET  /outbox       unread outbox messages, left unread: {"messages": [{"name", "text"}]}
  POST /outbox/read  {"names": [...]}: mark those read, once they were delivered

With "stream": true the reply arrives as lines of JSON: a {"type": "token"}
line for each piece as the model writes, then one {"type": "reply"} line.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import llm
from .config import Config, ConfigError
from .guard import GuardError

log = logging.getLogger("munshi")

MAX_BODY_BYTES = 64 * 1024


# --- the shared secret ---------------------------------------------------------


def create_token(path: Path) -> Path:
    """Write a new random token, readable only by this user. Never overwrites."""
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, (secrets.token_urlsafe(32) + "\n").encode("ascii"))
    finally:
        os.close(fd)
    return path


def read_token(path: Path) -> str:
    path = path.expanduser()
    try:
        token = path.read_text(encoding="ascii").strip()
    except FileNotFoundError as exc:
        raise ConfigError(f"no token at {path}. Create one with: python3 -m munshi token") from exc
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"cannot read the token at {path}: {exc}") from exc
    if len(token) < 20:
        raise ConfigError(f"the token at {path} is too short to be safe")
    if path.stat().st_mode & 0o077:
        raise ConfigError(f"{path} is readable by other users. Fix with: chmod 600 {path}")
    return token


def resolve_bind(bind: str) -> str:
    """Turn the setting into an address to listen on."""
    if bind != "tailscale":
        return bind
    try:
        done = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConfigError(f"could not ask Tailscale for this machine's address: {exc}") from exc
    address = done.stdout.strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else ""
    if not address:
        raise ConfigError("Tailscale gave no address. Is it running and signed in?")
    return address


# --- the server ----------------------------------------------------------------


def reply_payload(reply: llm.Reply) -> dict:
    return {
        "type": "reply",
        "text": reply.text,
        "label": reply.label,
        "sources": reply.sources,
        "notes": reply.notes,
        "stats": reply.stats,
    }


class AgentServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, agent, token: str):
        super().__init__(address, _Handler)
        self.agent = agent
        self.token = token
        # One message at a time: there is one model and one brain clone.
        self.busy = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    server_version = "munshi"
    sys_version = ""

    # --- plumbing ---

    def log_message(self, fmt, *args):
        pass  # requests are logged in handle_message, without their text

    def _send_json(self, status: int, payload: dict) -> None:
        body = (json.dumps(payload) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        header = self.headers.get("Authorization", "")
        given = header[7:] if header.startswith("Bearer ") else ""
        if given and hmac.compare_digest(given.encode(), self.server.token.encode()):
            return True
        self._send_json(401, {"error": "missing or wrong token"})
        return False

    # --- routes ---

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"ok": True})
            return
        if not self._authorised():
            return
        if self.path == "/status":
            with self.server.busy:
                reply = self.server.agent.handle("status")
            self._send_json(200, reply_payload(reply))
            return
        if self.path == "/outbox":
            messages = self.server.agent.outbox.listing()
            self._send_json(200, {"messages": [{"name": n, "text": t} for n, t in messages]})
            return
        self._send_json(404, {"error": "no such address"})

    def do_POST(self):
        if not self._authorised():
            return
        if self.path not in ("/message", "/outbox/read"):
            self._send_json(404, {"error": "no such address"})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(411, {"error": "Content-Length is required"})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "message too large"})
            return
        if self.path == "/outbox/read":
            try:
                names = json.loads(self.rfile.read(length).decode("utf-8"))["names"]
                if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                    raise TypeError
            except (ValueError, KeyError, TypeError, AttributeError):
                self._send_json(400, {"error": 'send JSON like {"names": ["..."]}'})
                return
            self._send_json(200, {"marked": self.server.agent.outbox.mark_read(names)})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            text = body["text"]
            stream = bool(body.get("stream", False))
            if not isinstance(text, str):
                raise TypeError
        except (ValueError, KeyError, TypeError, AttributeError):
            self._send_json(400, {"error": 'send JSON like {"text": "your message"}'})
            return
        self._handle_message(text, stream)

    def _handle_message(self, text: str, stream: bool) -> None:
        started = time.monotonic()

        def emit(payload: dict) -> None:
            self.wfile.write((json.dumps(payload) + "\n").encode("utf-8"))
            self.wfile.flush()

        if stream:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()  # no length: the reply ends when the connection closes

        try:
            with self.server.busy:
                on_token = (lambda piece: emit({"type": "token", "text": piece})) if stream else None
                reply = self.server.agent.handle(text, on_token=on_token)
        except (llm.ModelError, ConfigError, GuardError, OSError) as exc:
            log.warning("message failed after %.1fs: %s", time.monotonic() - started, exc)
            if stream:
                try:
                    emit({"type": "error", "text": str(exc)})
                except OSError:
                    pass
            else:
                self._send_json(502, {"type": "error", "text": str(exc)})
            return

        # The log records what was done and how long it took, never the words.
        log.info("%s, %d chars in, %.1fs", reply.label or "reply", len(text), time.monotonic() - started)
        try:
            if stream:
                emit(reply_payload(reply))
            else:
                self._send_json(200, reply_payload(reply))
        except OSError:
            log.info("the client left before the reply was sent")


# --- background helpers --------------------------------------------------------


def warm_up(agent) -> None:
    """Load the model and have it read the rulebook, so the first message is quick."""
    try:
        started = time.monotonic()
        agent.chat(
            agent.cfg.host,
            agent.cfg.default_model,
            [{"role": "system", "content": agent.system()}, {"role": "user", "content": "Reply with: ok"}],
            options={"num_ctx": agent.cfg.num_ctx, "temperature": 0, "num_predict": 2},
            keep_alive=agent.cfg.keep_alive,
            timeout=agent.cfg.timeout_seconds,
        )
        log.info("model loaded and rulebook read in %.0fs", time.monotonic() - started)
    except (llm.ModelError, ConfigError) as exc:
        log.warning("warm-up failed, will load on the first message: %s", exc)


def heartbeat(url: str, minutes: int, stop: threading.Event) -> None:
    """Fetch a URL on a timer. If the Pi dies, the pings stop and the service alerts."""
    while not stop.wait(max(minutes, 1) * 60):
        try:
            with urllib.request.urlopen(url, timeout=20):
                pass
        except (OSError, ValueError) as exc:
            log.warning("heartbeat failed: %s", exc)


def run_schedule(server, agent, stop: threading.Event, every: float = 30.0) -> None:
    """Run due skills, about twice a minute. Shares the one-at-a-time lock."""
    from . import offers, queue_edits
    from .scheduler import tick

    while not stop.wait(every):
        try:
            with server.busy:
                tick(agent, agent.now())
        except Exception:  # the schedule must never take the service down
            log.exception("scheduled skills failed")
        try:
            with server.busy:
                offers.process(agent, agent.now())
        except Exception:
            log.exception("promise spotting failed")
        try:
            with server.busy:
                queue_edits.ping_due(agent, agent.now())
        except Exception:
            log.exception("reminder pings failed")


def serve(cfg: Config, agent, *, ready: Optional[threading.Event] = None) -> None:
    """Run until stopped."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = read_token(cfg.token_file)
    address = resolve_bind(cfg.bind)
    if address in ("0.0.0.0", "::"):
        raise ConfigError("refusing to listen on every network. Use 127.0.0.1 or tailscale.")
    agent.guard.root()  # fail now, not on the first message, if the brain clone is missing

    server = AgentServer((address, cfg.port), agent, token)
    stop = threading.Event()
    threading.Thread(target=warm_up, args=(agent,), daemon=True).start()
    threading.Thread(target=run_schedule, args=(server, agent, stop), daemon=True).start()
    if cfg.heartbeat_url:
        threading.Thread(
            target=heartbeat, args=(cfg.heartbeat_url, cfg.heartbeat_minutes, stop), daemon=True
        ).start()
    log.info("%s is listening on http://%s:%d", cfg.name, address, server.server_address[1])
    if ready is not None:
        ready.set()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        log.info("stopped")
