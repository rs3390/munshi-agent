"""The Pi's setup scripts, run with stand-in commands so nothing real is touched."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

STUB = """#!/bin/sh
echo "$(basename "$0") $*" >> "$STUB_LOG"
case "$(basename "$0") $*" in
  "systemctl is-active --quiet munshi-signal") exit 0 ;;
esac
exit 0
"""


class RegisterSignalTest(unittest.TestCase):
    """Found by an outside review, 2026-11-28: a bad number stopped a working bridge and left it off."""

    def run_script(self, answers):
        folder = Path(tempfile.mkdtemp())
        log = folder / "calls.log"
        for name in ("signal-cli", "sudo", "systemctl"):
            path = folder / name
            path.write_text(STUB if name != "sudo" else '#!/bin/sh\necho "sudo $*" >> "$STUB_LOG"\n"$@"\n')
            path.chmod(0o755)
        env = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "STUB_LOG": str(log)}
        done = subprocess.run(["sh", str(REPO / "deploy" / "register-signal.sh")], input=answers,
                              capture_output=True, text=True, env=env, timeout=30)
        return done, (log.read_text() if log.exists() else "")

    def test_a_bad_number_stops_nothing(self):
        done, calls = self.run_script("not-a-number\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("systemctl stop", calls)

    def test_a_failure_after_stopping_starts_the_service_again(self):
        # Good numbers, then the captcha step fails: read hits the end of input.
        done, calls = self.run_script("+15550100100\n+15550100199\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("systemctl stop munshi-signal", calls)
        self.assertIn("systemctl start munshi-signal", calls)


if __name__ == "__main__":
    unittest.main()
