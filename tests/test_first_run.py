"""A first run, start to finish, without a model: init, check-brain, then the agent."""

import contextlib
import io
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from munshi import check_brain, cli, init_brain
from munshi.config import Config
from munshi.guard import ALLOWED_BRANCH
from munshi.loop import Agent
from tests.helpers import GIT_ENV, git

NOW = datetime(2026, 11, 24, 9, 30)


def no_model(*args, **kwargs):
    raise AssertionError("this test runs without a model, but the agent asked for one")


class FirstRunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        os.environ["MUNSHI_VOICE"] = "plain"
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))

    def test_init_then_check_brain_then_status_open_and_note(self):
        brain = self.base / "brain"

        # 1. init, as a person would run it.
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["init", str(brain)]), 0, err.getvalue())
        self.assertIn("Brain ready", out.getvalue())

        # 2. check-brain on what init made.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["check-brain", str(brain)]), 0, out.getvalue())
        self.assertIn("8 checks passed", out.getvalue())

        # 3. the agent, with a model that fails the test if it is ever called.
        cfg = replace(Config(), brain_path=brain, state_dir=self.base / "state")
        agent = Agent(cfg, chat=no_model, now=lambda: NOW)

        status = agent.handle("status")
        self.assertEqual(status.label, "status")
        self.assertIn("13 waiting in the queue.", status.text)
        self.assertIn(f"Branch: {ALLOWED_BRANCH}.", status.text)

        listing = agent.handle("open")
        self.assertEqual(listing.label, "open")
        self.assertIn("To-dos", listing.text)
        self.assertIn("laura plc data by wed she said", listing.text)

        saved = agent.handle("note testing")
        self.assertEqual(saved.label, "capture")
        self.assertEqual(saved.text, "Captured. 14 waiting.")

        # 4. what the note did: a capture file the repository ignores, one queue line, one commit
        # on the agent's branch, and the same commit on origin.
        captures = sorted((brain / "inbox/captures").glob("2026-11-24-0930*.md"))
        self.assertEqual(len(captures), 1)
        self.assertIn("testing", captures[0].read_text())
        self.assertNotIn("inbox/captures/2026-11-24-0930", git(brain, "ls-files"))
        queue = (brain / "agent/requests.md").read_text().splitlines()
        self.assertTrue(queue[-1].startswith("- [ ] 2026-11-24 09:30 | capture | inbox/captures/2026-11-24-0930"))
        self.assertEqual(git(brain, "log", "--format=%s", "-1").strip(), "Bob: queue +1 (capture)")
        origin = init_brain.origin_path(brain)
        self.assertEqual(git(origin, "log", "--format=%s", "-1", ALLOWED_BRANCH).strip(), "Bob: queue +1 (capture)")
        self.assertEqual(git(origin, "log", "--format=%s", "-1", "main").strip(), "Start from the starter brain")

        # 5. the brain still meets BRAIN.md after the agent has written to it.
        self.assertEqual([r for r in check_brain.check_brain(brain) if not r.ok], [])


if __name__ == "__main__":
    unittest.main()
