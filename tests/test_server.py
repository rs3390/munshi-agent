"""The API in front of the agent, and the client that talks to it."""

import json
import os
import socket
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from dataclasses import replace

from munshi import llm, remote
from munshi.config import Config, ConfigError
from munshi.guard import GuardError
from munshi.loop import Agent
from munshi.server import AgentServer, create_token, read_token, resolve_bind, serve
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture
from tests.test_core import FakeOllama

TOKEN = "t" * 43


class FakeAgent:
    """Answers like the real agent, without a model or a brain."""

    def __init__(self):
        self.seen = []
        self.active = 0
        self.most_active = 0
        self.delay = 0.0
        self.fail_with = None

    def handle(self, text, on_token=None):
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        try:
            self.seen.append(text)
            time.sleep(self.delay)
            if self.fail_with is not None:
                raise self.fail_with
            if text == "status":
                return llm.Reply(text="0 waiting in the queue.", label="status")
            if on_token:
                on_token("Regulatory risk ")
                on_token("can be a moat.")
            return llm.Reply(
                text="Sell the boring step.",
                label="lookup",
                sources=["knowledge/topics/agentic-workflows.md"],
                notes=["Your takeaway is still pending."],
                stats={"total_s": 3.0},
            )
        finally:
            self.active -= 1


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.agent = FakeAgent()
        self.server = AgentServer(("127.0.0.1", 0), self.agent, TOKEN)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def call(self, path, body=None, token=TOKEN, raw_body=None, method=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    # --- who may use it ------------------------------------------------------

    def test_health_needs_no_token_and_reveals_nothing(self):
        status, body = self.call("/health", token=None)
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))

    def test_everything_else_needs_the_right_token(self):
        for token in [None, "", "wrong", TOKEN + "x", TOKEN[:-1]]:
            with self.subTest(token=token):
                self.assertEqual(self.call("/status", token=token)[0], 401)
                self.assertEqual(self.call("/message", {"text": "note x"}, token=token)[0], 401)
        self.assertEqual(self.agent.seen, [])

    def test_unknown_addresses_are_refused(self):
        self.assertEqual(self.call("/")[0], 404)
        self.assertEqual(self.call("/shell", {"text": "ls"})[0], 404)
        self.assertEqual(self.call("/message", method="GET")[0], 404)
        self.assertEqual(self.agent.seen, [])

    # --- messages ------------------------------------------------------------

    def test_message_returns_the_whole_reply(self):
        status, body = self.call("/message", {"text": "what did I conclude?"})
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body),
            {
                "type": "reply",
                "text": "Sell the boring step.",
                "label": "lookup",
                "sources": ["knowledge/topics/agentic-workflows.md"],
                "notes": ["Your takeaway is still pending."],
                "stats": {"total_s": 3.0},
            },
        )
        self.assertEqual(self.agent.seen, ["what did I conclude?"])

    def test_streamed_message_sends_pieces_then_the_reply(self):
        status, body = self.call("/message", {"text": "what did I conclude?", "stream": True})
        lines = [json.loads(line) for line in body.splitlines()]
        self.assertEqual(status, 200)
        self.assertEqual(lines[0], {"type": "token", "text": "Regulatory risk "})
        self.assertEqual(lines[1], {"type": "token", "text": "can be a moat."})
        self.assertEqual(lines[2]["type"], "reply")
        self.assertEqual(lines[2]["sources"], ["knowledge/topics/agentic-workflows.md"])

    def test_status(self):
        status, body = self.call("/status")
        self.assertEqual((status, json.loads(body)["text"]), (200, "0 waiting in the queue."))

    def test_bad_requests_are_refused_before_the_agent_sees_them(self):
        self.assertEqual(self.call("/message", raw_body=b"not json")[0], 400)
        self.assertEqual(self.call("/message", {"words": "no text field"})[0], 400)
        self.assertEqual(self.call("/message", {"text": 42})[0], 400)
        self.assertEqual(self.call("/message", ["a list"])[0], 400)
        self.assertEqual(self.call("/message", {"text": "x" * 70_000})[0], 413)
        self.assertEqual(self.agent.seen, [])

    def test_agent_errors_are_reported_not_hidden(self):
        self.agent.fail_with = llm.ModelError("cannot reach the model")
        status, body = self.call("/message", {"text": "hello"})
        self.assertEqual((status, json.loads(body)), (502, {"type": "error", "text": "cannot reach the model"}))

        self.agent.fail_with = GuardError("the brain clone is on branch 'main'")
        status, body = self.call("/message", {"text": "hello", "stream": True})
        self.assertEqual(json.loads(body.splitlines()[-1])["type"], "error")

        self.agent.fail_with = None
        self.assertEqual(self.call("/message", {"text": "hello"})[0], 200)  # still serving

    def test_messages_are_handled_one_at_a_time(self):
        self.agent.delay = 0.2
        threads = [
            threading.Thread(target=self.call, args=("/message", {"text": "message %d" % n})) for n in range(4)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.agent.seen), 4)
        self.assertEqual(self.agent.most_active, 1)

    # --- the client ----------------------------------------------------------

    def test_client_round_trip(self):
        pieces = []
        final = remote.send(self.url, TOKEN, "what did I conclude?", on_token=pieces.append, timeout=10)
        self.assertEqual(pieces, ["Regulatory risk ", "can be a moat."])
        self.assertEqual(final["text"], "Sell the boring step.")
        self.assertEqual(final["notes"], ["Your takeaway is still pending."])

    def test_client_explains_a_wrong_token_an_error_and_an_unreachable_pi(self):
        with self.assertRaises(remote.RemoteError) as caught:
            remote.send(self.url, "wrong", "hello", timeout=10)
        self.assertIn("rejected the token", str(caught.exception))

        self.agent.fail_with = llm.ModelError("cannot reach the model")
        with self.assertRaises(remote.RemoteError) as caught:
            remote.send(self.url, TOKEN, "hello", timeout=10)
        self.assertIn("cannot reach the model", str(caught.exception))

        with self.assertRaises(remote.RemoteError) as caught:
            remote.send("http://127.0.0.1:9", TOKEN, "hello", timeout=5)
        self.assertIn("cannot reach the agent", str(caught.exception))


class WholeServiceTest(unittest.TestCase):
    """The real service, the real agent and the real client, end to end.

    Only the model is a stand-in. The brain is a throwaway with its own remote.
    """

    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))

        self.model = FakeOllama()
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.addCleanup(self.model.server_close)
        self.addCleanup(self.model.shutdown)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        token_file = self.fx.state_dir / "token"
        create_token(token_file)
        self.token = read_token(token_file)
        self.cfg = replace(
            Config(), host=self.model.url, brain_path=self.fx.brain, state_dir=self.fx.state_dir,
            token_file=token_file, port=port, timeout_seconds=10,
        )
        self.url = "http://127.0.0.1:%d" % port

    def start(self):
        ready = threading.Event()
        threading.Thread(target=serve, args=(self.cfg, Agent(self.cfg)), kwargs={"ready": ready}, daemon=True).start()
        self.assertTrue(ready.wait(10))

    def test_a_note_sent_from_another_machine_is_saved_and_pushed(self):
        self.start()
        final = remote.send(self.url, self.token, "note the dean confirmed the January deadline", timeout=20)
        self.assertEqual(final["text"], "Captured. 1 waiting.")
        pushed = self.fx.remote_file("agent", "agent/requests.md")
        self.assertIn("| capture | inbox/captures/", pushed)
        self.assertNotIn("dean", pushed)
        self.assertEqual(self.fx.remote_file("main", "agent/requests.md"), REQUESTS_HEADER)

        status = remote.send(self.url, self.token, "status", timeout=20)
        self.assertIn("1 waiting in the queue.", status["text"])

    def test_service_refuses_to_start_unsafely(self):
        with self.assertRaises(ConfigError) as caught:
            serve(replace(self.cfg, bind="0.0.0.0"), Agent(self.cfg))
        self.assertIn("refusing to listen on every network", str(caught.exception))

        with self.assertRaises(ConfigError):
            serve(replace(self.cfg, token_file=self.fx.state_dir / "absent"), Agent(self.cfg))

        elsewhere = replace(self.cfg, brain_path=self.fx.brain.parent / "nowhere")
        with self.assertRaises(GuardError):
            serve(elsewhere, Agent(elsewhere))


class TokenTest(unittest.TestCase):
    def test_token_is_random_private_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config" / "token"
            create_token(path)
            token = read_token(path)
            self.assertGreaterEqual(len(token), 40)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                create_token(path)
            self.assertEqual(read_token(path), token)

            other = Path(tmp) / "other"
            create_token(other)
            self.assertNotEqual(read_token(other), token)

    def test_missing_short_or_exposed_tokens_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                read_token(Path(tmp) / "absent")
            short = Path(tmp) / "short"
            short.write_text("abc\n")
            os.chmod(short, 0o600)
            with self.assertRaises(ConfigError):
                read_token(short)
            exposed = Path(tmp) / "exposed"
            exposed.write_text("x" * 43 + "\n")
            os.chmod(exposed, 0o644)
            with self.assertRaises(ConfigError) as caught:
                read_token(exposed)
            self.assertIn("readable by other users", str(caught.exception))

    def test_plain_addresses_pass_through(self):
        self.assertEqual(resolve_bind("127.0.0.1"), "127.0.0.1")
        self.assertEqual(resolve_bind("100.64.0.7"), "100.64.0.7")


if __name__ == "__main__":
    unittest.main()
