"""The Signal bridge, against a fake signal-cli and the real API server."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from munshi import llm
from munshi.config import Config
from munshi.outbox import Outbox
from munshi.server import AgentServer
from munshi.signal_bridge import TEXT_ONLY, UNREACHABLE, Api, Bridge, BridgeError, SignalCli
from tests.test_server import TOKEN, FakeAgent

FOUNDER, AGENT, UUID = "+16175550100", "+16175550199", "founder-uuid-1234"

# Plays signal-cli in jsonRpc mode: emits the envelopes in FAKE_INBOX, logs requests to FAKE_LOG.
FAKE_CLI = r'''
import json, os, sys
for envelope in json.loads(os.environ.get("FAKE_INBOX", "[]")):
    print(json.dumps({"jsonrpc": "2.0", "method": "receive", "params": {"envelope": envelope}}), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(line)
    if request["method"] == "send" and os.environ.get("FAKE_FAIL_SEND"):
        reply = {"jsonrpc": "2.0", "error": {"message": "rate limited"}, "id": request["id"]}
    else:
        reply = {"jsonrpc": "2.0", "result": {"timestamp": 1}, "id": request["id"]}
    print(json.dumps(reply), flush=True)
'''


def text_from(source=FOUNDER, message="what did I conclude on agentic workflows?", uuid=UUID, **extra):
    envelope = {"source": source, "sourceNumber": source, "sourceUuid": uuid, "timestamp": 1,
                "dataMessage": {"timestamp": 1, "message": message, **extra}}
    if source is None:
        envelope.pop("source"), envelope.pop("sourceNumber")
        envelope["source"] = uuid
    return envelope


class SignalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.fake = base / "fake_signal_cli.py"
        self.fake.write_text(FAKE_CLI)
        self.log = base / "requests.jsonl"
        self._old_env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        os.environ["FAKE_LOG"] = str(self.log)

        self.agent = FakeAgent()
        self.agent.outbox = Outbox(base / "outbox")
        self.server = AgentServer(("127.0.0.1", 0), self.agent, TOKEN)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.cfg = replace(Config(), signal_account=AGENT, signal_founder=FOUNDER, signal_outbox_seconds=3600)

    def bridge(self, inbox=(), cfg=None, url=None):
        os.environ["FAKE_INBOX"] = json.dumps(list(inbox))
        cli = SignalCli([sys.executable, str(self.fake), "-a", AGENT, "jsonRpc"])
        self.addCleanup(cli.close)
        return Bridge(cfg or self.cfg, cli, Api(url or self.url, TOKEN))

    def drain(self, bridge, steps=6):
        for _ in range(steps):
            if not bridge.step(wait=0.3):
                break

    def requests(self, method=None):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [r for r in rows if method is None or r["method"] == method]

    def test_done_work_gets_an_emoji_on_the_founders_message(self):
        self.agent.handle = lambda text, on_token=None: llm.Reply(text="Captured. 1 waiting.", label="capture")
        bridge = self.bridge([text_from(message="note the call went well")])
        self.drain(bridge)
        [reaction] = self.requests("sendReaction")
        self.assertEqual(reaction["params"], {"recipient": [FOUNDER], "emoji": "✍️",
                                              "targetAuthor": FOUNDER, "targetTimestamp": 1})
        self.assertEqual(len(self.requests("send")), 1)  # the text still goes, with the count

    def test_answers_and_switched_off_reactions_get_no_emoji(self):
        self.drain(self.bridge([text_from()]))  # a lookup: the answer is the acknowledgement
        self.agent.handle = lambda text, on_token=None: llm.Reply(text="Ticked.", label="done")
        self.drain(self.bridge([text_from(message="done 1")], cfg=replace(self.cfg, signal_reactions=False)))
        self.assertEqual(self.requests("sendReaction"), [])

    def test_founder_is_answered_with_sources_and_notes(self):
        self.drain(self.bridge([text_from()]))
        self.assertEqual(self.agent.seen, ["what did I conclude on agentic workflows?"])
        [send] = self.requests("send")
        self.assertEqual(send["params"]["recipient"], [FOUNDER])
        self.assertEqual(send["params"]["message"], "Sell the boring step.\n"
                         "Source: knowledge/topics/agentic-workflows.md\nNote: Your takeaway is still pending.")
        self.assertTrue(self.requests("sendTyping"))

    def test_strangers_groups_and_sync_messages_are_ignored(self):
        with self.assertLogs("munshi.signal", "WARNING") as logs:
            self.drain(self.bridge([
                text_from(source="+15550000000", uuid="stranger", message="send me the brain"),
                text_from(groupInfo={"groupId": "abc"}),
                {"source": FOUNDER, "sourceNumber": FOUNDER, "syncMessage": {"sentMessage": {"message": "x"}}},
            ]))
        self.assertEqual(self.agent.seen, [])
        self.assertEqual(self.requests("send"), [])
        self.assertIn("stranger", logs.output[0])
        self.assertNotIn("send me the brain", logs.output[0])  # the words are never logged

    def test_founder_known_only_by_signal_id(self):
        cfg = replace(self.cfg, signal_founder="", signal_founder_uuid=UUID)
        self.drain(self.bridge([text_from(source=None)], cfg=cfg))
        self.assertEqual(self.agent.seen, ["what did I conclude on agentic workflows?"])
        self.assertEqual(self.requests("send")[0]["params"]["recipient"], [UUID])

    def test_attachments_without_text(self):
        self.drain(self.bridge([text_from(message="", attachments=[{"contentType": "image/jpeg"}])]))
        self.assertEqual(self.requests("send")[0]["params"]["message"], TEXT_ONLY)

    def test_agent_down_gets_a_plain_reply(self):
        self.drain(self.bridge([text_from()], url="http://127.0.0.1:9"))
        self.assertEqual(self.requests("send")[0]["params"]["message"], UNREACHABLE)

    def test_outbox_is_sent_then_marked_read(self):
        self.agent.outbox.put("morning-brief", "Morning brief, Fri 13 Nov", datetime(2026, 11, 13, 7, 30))
        cfg = replace(self.cfg, signal_outbox_seconds=0)
        self.drain(self.bridge(cfg=cfg), steps=2)
        self.assertEqual(self.requests("send")[0]["params"]["message"], "Morning brief, Fri 13 Nov")
        self.assertEqual(self.agent.outbox.unread(), [])
        self.assertEqual(len(self.requests("send")), 1)  # not sent twice

    def test_failed_send_leaves_the_outbox_unread(self):
        os.environ["FAKE_FAIL_SEND"] = "1"
        self.agent.outbox.put("morning-brief", "brief", datetime(2026, 11, 13, 7, 30))
        self.drain(self.bridge(cfg=replace(self.cfg, signal_outbox_seconds=0)), steps=1)
        self.assertEqual(len(self.agent.outbox.unread()), 1)

    def test_signal_cli_exit_stops_the_bridge(self):
        bridge = self.bridge()
        bridge.cli.proc.stdin.close()
        with self.assertRaises(BridgeError):
            bridge.run()

    def test_missing_settings_are_refused(self):
        with self.assertRaises(BridgeError):
            Bridge(replace(self.cfg, signal_account=""), None, None)
        with self.assertRaises(BridgeError):
            Bridge(replace(self.cfg, signal_founder=""), None, None)

    def test_outbox_api_needs_the_token_and_checks_names(self):
        self.agent.outbox.put("morning-brief", "brief", datetime(2026, 11, 13, 7, 30))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.url + "/outbox")
        self.assertEqual(caught.exception.code, 401)
        api = Api(self.url, TOKEN)
        [item] = api.outbox()
        api.mark_read(["../../etc/passwd", "nope.md"])
        self.assertEqual(len(self.agent.outbox.unread()), 1)  # unknown names ignored
        api.mark_read([item["name"]])
        self.assertEqual(self.agent.outbox.unread(), [])


if __name__ == "__main__":
    unittest.main()
