"""Signal for the agent: a separate service between signal-cli and the agent.

It reaches the agent only through the agent's own API, with the same token
the Mac uses: one way in, behind the same write guard. If Signal breaks, only
this service stops; lookups from the Mac and the morning brief carry on.
`sudo systemctl stop munshi-signal` switches Signal off.

signal-cli runs as a child process in JSON-RPC mode
(`signal-cli -a ACCOUNT jsonRpc`): requests go to its stdin, and replies and
incoming messages ("receive" notifications) come back on stdout, one JSON
object a line. Only the founder's number, or his Signal ID, is answered;
anyone else is ignored and logged without their words. Outbox messages are
sent to the founder and marked read only once Signal has accepted them.
"""

from __future__ import annotations

import itertools
import json
import logging
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Optional

log = logging.getLogger("munshi.signal")

from .config import Config
from .voice import PLAIN, for_config

TEXT_ONLY = PLAIN["text_only"]
UNREACHABLE = PLAIN["unreachable"].format(agent=Config().name)


class BridgeError(RuntimeError):
    pass


class SignalCli:
    """A running `signal-cli jsonRpc`: call() sends a request, incoming holds envelopes."""

    def __init__(self, command: list):
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self.incoming: queue.Queue = queue.Queue()
        self._pending: dict = {}
        self._write = threading.Lock()
        self._ids = itertools.count(1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "id" in message and ("result" in message or "error" in message):
                waiter = self._pending.pop(str(message["id"]), None)
                if waiter:
                    waiter[1].update(message)
                    waiter[0].set()
            elif message.get("method") == "receive":
                params = message.get("params") or {}
                envelope = params.get("envelope") or (params.get("result") or {}).get("envelope")
                if envelope:
                    self.incoming.put(envelope)
        self.incoming.put(None)  # signal-cli has exited

    def call(self, method: str, params: dict, timeout: float = 60):
        request_id = str(next(self._ids))
        done, box = threading.Event(), {}
        self._pending[request_id] = (done, box)
        line = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": request_id})
        try:
            with self._write:
                self.proc.stdin.write(line + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError) as error:
            self._pending.pop(request_id, None)
            raise BridgeError(f"signal-cli is not running: {error}") from error
        if not done.wait(timeout):
            self._pending.pop(request_id, None)
            raise BridgeError(f"signal-cli did not answer {method} within {timeout:.0f}s")
        if "error" in box:
            raise BridgeError(f"signal-cli refused {method}: {(box['error'] or {}).get('message', box['error'])}")
        return box.get("result")

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        if self.proc.stdout:
            self.proc.stdout.close()


class Api:
    """The agent's HTTP API, as the Mac uses it."""

    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token

    def _request(self, method: str, path: str, body: Optional[dict] = None, timeout: float = 30) -> dict:
        request = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise BridgeError(f"agent API {path}: {error}") from error

    def message(self, text: str) -> dict:
        return self._request("POST", "/message", {"text": text, "stream": False}, timeout=1200)

    def outbox(self) -> list:
        return self._request("GET", "/outbox").get("messages", [])

    def mark_read(self, names: list) -> None:
        self._request("POST", "/outbox/read", {"names": names})


# The emoji he puts on your message once code has done the work. Chosen by
# the label code set, never by the model. Lookups and answers get none: the
# answer itself is the acknowledgement.
REACTIONS = {
    "capture": "✍️",
    "reminder": "⏰",
    "private": "🔒",
    "queue": "📥",
    "done": "✅",
    "drop": "🗑️",
    "edit": "✏️",
    "remind": "⏰",
    "refuse": "✋",
    "sher": "🌹",
    "error": "⚠️",
}


def format_reply(reply: dict) -> str:
    """The agent's reply as the Mac shows it: text, then sources and notes."""
    lines = [reply.get("text") or ""]
    if reply.get("sources"):
        lines.append("Source: " + ", ".join(reply["sources"]))
    lines += ["Note: " + note for note in reply.get("notes") or []]
    return "\n".join(line for line in lines if line)


class Bridge:
    def __init__(self, cfg, cli: SignalCli, api: Api, clock=time.monotonic):
        if not cfg.signal_account or not (cfg.signal_founder or cfg.signal_founder_uuid):
            raise BridgeError("set [signal] account and founder in config.ini first")
        self.cfg, self.cli, self.api, self.clock = cfg, cli, api, clock
        self.recipient = cfg.signal_founder or cfg.signal_founder_uuid
        self._next_outbox = 0.0
        self.voice = for_config(cfg)

    def from_founder(self, envelope: dict) -> bool:
        number = envelope.get("sourceNumber") or ""
        source = envelope.get("source") or ""
        uuid = envelope.get("sourceUuid") or ""
        founder, founder_uuid = self.cfg.signal_founder, self.cfg.signal_founder_uuid
        return bool(
            (founder and founder in (number, source)) or (founder_uuid and founder_uuid in (uuid, source))
        )

    def send(self, text: str) -> None:
        self.cli.call("send", {"recipient": [self.recipient], "message": text})

    def react(self, envelope: dict, emoji: str) -> None:
        """Put an emoji on the founder's message. Only a courtesy: failure is ignored."""
        author = envelope.get("sourceNumber") or envelope.get("sourceUuid") or envelope.get("source")
        stamp = (envelope.get("dataMessage") or {}).get("timestamp") or envelope.get("timestamp")
        if not author or not stamp:
            return
        try:
            self.cli.call("sendReaction", {"recipient": [self.recipient], "emoji": emoji,
                                           "targetAuthor": author, "targetTimestamp": stamp}, timeout=15)
        except BridgeError:
            pass

    def handle(self, envelope: dict) -> None:
        data = envelope.get("dataMessage")
        if not data:
            return  # receipts, typing, messages sent from the founder's other devices
        if not self.from_founder(envelope):
            log.warning("ignored a message from someone not allowed (Signal ID %s)", envelope.get("sourceUuid") or "unknown")
            return
        if data.get("groupInfo") or data.get("groupV2"):
            return  # never answers in groups
        text = (data.get("message") or "").strip()
        if not text:
            if data.get("attachments"):
                self.send(self.voice.say("text_only"))
            return
        try:
            self.cli.call("sendTyping", {"recipient": [self.recipient]}, timeout=15)
        except BridgeError:
            pass  # only a courtesy
        started = time.monotonic()
        label = "error"
        try:
            answer = self.api.message(text)
            label = answer.get("label") or ""
            reply = format_reply(answer)
        except BridgeError as error:
            log.warning("agent unreachable: %s", error)
            reply = self.voice.say("unreachable")
        if self.cfg.signal_reactions and label in REACTIONS:
            self.react(envelope, REACTIONS[label])
        self.send(reply or "(no reply)")
        log.info("answered a message, %d chars in, %.1fs", len(text), time.monotonic() - started)

    def deliver_outbox(self) -> int:
        sent = 0
        for item in self.api.outbox():
            self.send(item["text"])
            self.api.mark_read([item["name"]])  # only after Signal accepted it
            sent += 1
        if sent:
            log.info("delivered %d outbox message(s)", sent)
        return sent

    def step(self, wait: float = 1.0) -> bool:
        """Handle one incoming message or wait; deliver the outbox when due. False once signal-cli exits."""
        if self.clock() >= self._next_outbox:
            self._next_outbox = self.clock() + self.cfg.signal_outbox_seconds
            try:
                self.deliver_outbox()
            except BridgeError as error:
                log.warning("outbox not delivered: %s", error)
        try:
            envelope = self.cli.incoming.get(timeout=wait)
        except queue.Empty:
            return True
        if envelope is None:
            return False
        try:
            self.handle(envelope)
        except BridgeError as error:
            log.warning("could not reply: %s", error)
        return True

    def run(self, stop: Optional[threading.Event] = None) -> None:
        while not (stop and stop.is_set()):
            if not self.step():
                raise BridgeError("signal-cli exited")


def main(cfg) -> int:
    """Run the bridge until signal-cli exits; systemd restarts it."""
    from .server import read_token, resolve_bind

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        api = Api(f"http://{resolve_bind(cfg.bind)}:{cfg.port}", read_token(cfg.token_file))
        cli = SignalCli([cfg.signal_cli, "-a", cfg.signal_account, "jsonRpc"])
        bridge = Bridge(cfg, cli, api)
    except Exception as error:
        log.error("Signal bridge not started: %s", error)
        return 2
    log.info("Signal bridge running for %s", cfg.name)
    try:
        bridge.run()
    except BridgeError as error:
        log.error("%s", error)
        return 1
    finally:
        cli.close()
    return 0
