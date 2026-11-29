"""The command line reaches its settings on every path. Added 2026-11-22: a
local import inside main() made `serve` fail with UnboundLocalError on the
Pi, and no test ran main() itself."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from munshi import cli


class CliTest(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_every_command_gets_as_far_as_reading_its_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "no-such-config.ini")
            for command in ("serve", "signal", "token", "chat"):
                code, text = self.run_main("--config", missing, command)
                self.assertEqual(code, 2, (command, text))
                self.assertIn("error:", text, command)

    def test_wiki_check_without_a_question_says_how(self):
        code, text = self.run_main("wiki-check")
        self.assertEqual(code, 2)
        self.assertIn("usage", text)
