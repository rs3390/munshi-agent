"""Tests for the model client and the settings. Run all tests with:
python3 -m unittest

A small stand-in for Ollama runs on a local port, so the real HTTP client is
exercised without a model.
"""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from munshi import llm
from munshi.cli import format_stats
from munshi.config import ConfigError, load_config


class FakeOllama(ThreadingHTTPServer):
    """Records each request and answers with whatever the test queued."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests = []
        self.chunks = [
            {"message": {"role": "assistant", "content": "Hello"}, "done": False},
            {"message": {"role": "assistant", "content": " there."}, "done": False},
            {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "total_duration": 5_000_000_000,
                "load_duration": 2_000_000_000,
                "prompt_eval_count": 40,
                "prompt_eval_duration": 2_000_000_000,
                "eval_count": 8,
                "eval_duration": 2_000_000_000,
            },
        ]
        self.status = 200

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.requests.append(json.loads(self.rfile.read(length)))
        if self.server.status != 200:
            body = json.dumps({"error": "model 'nope' not found"}).encode()
            self.send_response(self.server.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = "".join(json.dumps(c) + "\n" for c in self.server.chunks).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeOllama()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, **kwargs):
        return llm.chat(self.server.url, "qwen3:4b-instruct", [{"role": "user", "content": "hi"}],
                        timeout=5, **kwargs)

    def test_reply_is_streamed_and_assembled(self):
        pieces = []
        reply = self.ask(on_token=pieces.append, keep_alive="-1", options={"num_ctx": 4096})
        self.assertEqual(reply.text, "Hello there.")
        self.assertEqual(pieces, ["Hello", " there."])
        sent = self.server.requests[0]
        self.assertEqual(sent["model"], "qwen3:4b-instruct")
        self.assertEqual(sent["keep_alive"], -1)
        self.assertEqual(sent["options"], {"num_ctx": 4096})
        self.assertIs(sent["stream"], True)
        self.assertNotIn("think", sent)
        self.assertNotIn("format", sent)

    def test_schema_and_think_are_passed_through(self):
        schema = {"type": "object", "properties": {"label": {"type": "string"}}}
        self.ask(output_schema=schema, think=True, keep_alive="10m")
        sent = self.server.requests[0]
        self.assertEqual(sent["format"], schema)
        self.assertIs(sent["think"], True)
        self.assertEqual(sent["keep_alive"], "10m")

    def test_stats_are_converted_to_seconds_and_rates(self):
        reply = self.ask()
        self.assertEqual(reply.stats["total_s"], 5.0)
        self.assertEqual(reply.stats["load_s"], 2.0)
        self.assertEqual(reply.stats["read_rate"], 20.0)
        self.assertEqual(reply.stats["wrote_rate"], 4.0)
        reply.label = "lookup"
        line = format_stats(reply)
        self.assertTrue(line.startswith("[lookup: 5.0s total"))
        self.assertIn("wrote 8 tokens in 2.0s (4.0/s)", line)
        self.assertIn("loaded model in 2.0s", line)

    def test_stats_of_two_calls_add_up(self):
        one = self.ask().stats
        both = llm.combine_stats(one, one, {})
        self.assertEqual(both["total_s"], 10.0)
        self.assertEqual(both["read_tokens"], 80)
        self.assertEqual(both["wrote_rate"], 4.0)
        self.assertEqual(llm.combine_stats({}, {}), {})

    def test_thinking_is_kept_apart_from_the_answer(self):
        self.server.chunks = [
            {"message": {"role": "assistant", "thinking": "Let me see."}, "done": False},
            {"message": {"role": "assistant", "content": "Tuesday."}, "done": True},
        ]
        reply = self.ask(think=True)
        self.assertEqual(reply.text, "Tuesday.")
        self.assertEqual(reply.thinking, "Let me see.")

    def test_leaked_thinking_is_removed_from_the_answer(self):
        self.server.chunks = [
            {"message": {"content": "Hmm, the user asks who I am.\n</think>\n\nI am Qwen."}, "done": True},
        ]
        self.assertEqual(self.ask().text, "I am Qwen.")

    def test_model_server_error_is_reported_plainly(self):
        self.server.status = 404
        with self.assertRaises(llm.ModelError) as caught:
            self.ask()
        # Ollama answers 404 "model not found" for a model that was never pulled; say what to run.
        self.assertIn("is not pulled. Run: ollama pull", str(caught.exception))

    def test_error_inside_the_stream_is_reported(self):
        self.server.chunks = [{"error": "out of memory"}]
        with self.assertRaises(llm.ModelError) as caught:
            self.ask()
        self.assertIn("out of memory", str(caught.exception))

    def test_unreachable_model_is_reported_plainly(self):
        with self.assertRaises(llm.ModelError) as caught:
            llm.chat("http://127.0.0.1:9", "m", [{"role": "user", "content": "hi"}], timeout=5)
        self.assertIn("cannot reach the model", str(caught.exception))


class ConfigTest(unittest.TestCase):
    def test_settings_file_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.ini"
            path.write_text(
                "[model]\nhost = http://big-machine:11434\nnum_ctx = 8192\n\n[agent]\npush = false\n",
                encoding="utf-8",
            )
            cfg = load_config(str(path))
        self.assertEqual(cfg.host, "http://big-machine:11434")
        self.assertEqual(cfg.num_ctx, 8192)
        self.assertIs(cfg.push, False)
        self.assertEqual(cfg.default_model, "qwen3:4b-instruct")

    def test_bad_value_and_missing_file_are_clear_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.ini"
            path.write_text("[model]\nnum_ctx = lots\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(str(path))
            with self.assertRaises(ConfigError):
                load_config(str(Path(tmp) / "absent.ini"))


if __name__ == "__main__":
    unittest.main()
