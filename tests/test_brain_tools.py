"""init, check-brain, and the first-run model check."""

import contextlib
import io
import json
import os
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from munshi import check_brain, cli, init_brain, llm
from munshi.guard import ALLOWED_BRANCH
from tests.helpers import GIT_ENV, git

REPO = Path(__file__).resolve().parent.parent


class TempBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))

    def make(self, name="brain") -> Path:
        return init_brain.init_brain(self.base / name)


class InitTest(TempBase):
    def test_copies_the_starter_brain_and_renames_the_gitignore(self):
        brain = self.make()
        self.assertTrue((brain / ".gitignore").is_file())
        self.assertFalse((brain / "dot-gitignore").exists())
        for part in ("agent/AGENT_INSTRUCTIONS.md", "agent/requests.md", "knowledge/people/laura.md", "identity/raj.md"):
            self.assertTrue((brain / part).is_file(), part)

    def test_leaves_the_clone_on_the_agents_branch_with_main_pushed(self):
        brain = self.make()
        origin = init_brain.origin_path(brain)
        self.assertEqual(git(brain, "rev-parse", "--abbrev-ref", "HEAD").strip(), ALLOWED_BRANCH)
        self.assertEqual(git(brain, "remote", "get-url", "origin").strip(), str(origin))
        self.assertEqual(git(origin, "rev-parse", "--is-bare-repository").strip(), "true")
        self.assertEqual(git(origin, "log", "--format=%s", "main").strip(), "Start from the starter brain")
        self.assertIn(ALLOWED_BRANCH, git(origin, "branch", "--list").split())

    def test_the_bare_repository_sits_beside_the_brain(self):
        brain = self.make("mine")
        self.assertEqual(init_brain.origin_path(brain), self.base / "mine.git")
        self.assertTrue((self.base / "mine.git" / "HEAD").is_file())

    def test_the_agent_has_a_name_and_email_in_the_clone(self):
        brain = init_brain.init_brain(self.base / "brain", name="Bob Two")
        self.assertEqual(git(brain, "config", "user.name").strip(), "Bob Two")
        self.assertEqual(git(brain, "config", "user.email").strip(), "bob-two@agent.invalid")

    def test_captures_are_copied_but_not_committed(self):
        brain = self.make()
        captures = sorted((brain / "inbox/captures").glob("*.md"))
        self.assertGreater(len(captures), 5)
        tracked = git(brain, "ls-files").split("\n")
        self.assertFalse([f for f in tracked if f.startswith("inbox/")])
        self.assertIn("agent/requests.md", tracked)
        self.assertEqual(git(brain, "status", "--porcelain").strip(), "")

    def test_refuses_a_folder_that_is_not_empty(self):
        target = self.base / "full"
        target.mkdir()
        (target / "mine.txt").write_text("keep me")
        with self.assertRaises(init_brain.InitError) as caught:
            init_brain.init_brain(target)
        self.assertIn("not empty", str(caught.exception))
        self.assertEqual([p.name for p in target.iterdir()], ["mine.txt"])
        self.assertFalse(init_brain.origin_path(target).exists())

    def test_accepts_a_folder_that_exists_and_is_empty(self):
        target = self.base / "empty"
        target.mkdir()
        self.assertTrue(init_brain.init_brain(target).is_dir())

    def test_refuses_a_file_and_an_existing_origin(self):
        (self.base / "file").write_text("x")
        with self.assertRaises(init_brain.InitError):
            init_brain.init_brain(self.base / "file")
        (self.base / "taken.git").mkdir()
        with self.assertRaises(init_brain.InitError) as caught:
            init_brain.init_brain(self.base / "taken")
        self.assertIn("taken.git", str(caught.exception))
        self.assertFalse((self.base / "taken").exists())

    def test_a_failure_in_git_is_said_plainly(self):
        def broken(repo, *args, **kw):
            raise init_brain.GitError("git is not installed")

        with self.assertRaises(init_brain.InitError) as caught:
            init_brain.init_brain(self.base / "brain", git=broken)
        self.assertIn("git is not installed", str(caught.exception))
        self.assertIn("run init again", str(caught.exception))

    def test_command_line(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["init", str(self.base / "cli-brain")]), 0)
            self.assertEqual(cli.main(["init", str(self.base / "cli-brain")]), 1)
        self.assertIn("Brain ready at", out.getvalue())
        self.assertIn("path = " + str(self.base / "cli-brain"), out.getvalue())
        self.assertIn("not empty", err.getvalue())


class CheckBrainTest(TempBase):
    def setUp(self):
        super().setUp()
        self.brain = self.make()

    def run_checks(self):
        return {r.what: r for r in check_brain.check_brain(self.brain)}

    def failing(self):
        return [r for r in check_brain.check_brain(self.brain) if not r.ok]

    def test_a_fresh_brain_passes_every_check(self):
        self.assertEqual(self.failing(), [])
        self.assertIn("checks passed", check_brain.report(self.brain, check_brain.check_brain(self.brain)))

    def test_every_required_row_in_brain_md_has_a_check(self):
        text = (REPO / "BRAIN.md").read_text(encoding="utf-8")
        section = text.split("## Required", 1)[1].split("\n## ", 1)[0]
        rows = [line.split("|")[1].strip() for line in section.splitlines()
                if line.startswith("|") and not line.startswith("|---") and not line.startswith("| What")]
        self.assertEqual(rows, [row for row, _ in check_brain.REQUIRED])

    def test_a_missing_remote_is_reported_with_the_fix(self):
        git(self.brain, "remote", "remove", "origin")
        [r] = self.failing()
        self.assertIn("no remote named origin", r.problem)
        self.assertIn("remote add origin", r.fix)

    def test_not_on_the_agents_branch(self):
        git(self.brain, "checkout", "-q", "main")
        [r] = self.failing()
        self.assertIn("only writes on 'agent'", r.problem)
        self.assertIn("checkout agent", r.fix)

    def test_no_agent_branch_at_all(self):
        git(self.brain, "checkout", "-q", "main")
        git(self.brain, "branch", "-q", "-D", "agent")
        [r] = self.failing()
        self.assertIn("no branch named agent", r.problem)

    def test_no_main_branch(self):
        git(self.brain, "branch", "-q", "-m", "main", "trunk")
        git(self.brain, "update-ref", "-d", "refs/remotes/origin/main")
        problems = [r.problem for r in self.failing()]
        self.assertEqual(problems, ["there is no branch named main."])

    def test_no_git_identity(self):
        git(self.brain, "config", "--unset", "user.email")
        [r] = self.failing()
        self.assertIn("user.email", r.problem)

    def test_inbox_not_ignored(self):
        (self.brain / ".gitignore").write_text(".cache/\n")
        [r] = self.failing()
        self.assertIn("does not ignore inbox/", r.problem)

    def test_a_gitignore_that_covers_only_one_name_fails(self):
        (self.brain / ".gitignore").write_text("inbox/captures/probe.md\n.cache/\n")
        [r] = self.failing()
        self.assertIn("does not ignore inbox/", r.problem)

    def test_rulebook_missing_and_empty(self):
        rulebook = self.brain / "agent/AGENT_INSTRUCTIONS.md"
        rulebook.write_text("  \n")
        [r] = self.failing()
        self.assertIn("is empty", r.problem)
        rulebook.unlink()
        [r] = self.failing()
        self.assertIn("is missing", r.problem)

    def test_queue_file_missing(self):
        (self.brain / "agent/requests.md").unlink()
        problems = [r.problem for r in self.failing()]
        self.assertTrue(any("agent/requests.md is missing" in p for p in problems), problems)

    def test_a_bad_queue_line_is_named_by_line_number(self):
        path = self.brain / "agent/requests.md"
        path.write_text(path.read_text() + "- [ ] tomorrow | note | hello | due: -\n")
        [r] = self.failing()
        lines = path.read_text().splitlines()
        self.assertIn(f"line {len(lines)} is not a queue line", r.problem)

    def test_a_repeated_queue_line_is_named(self):
        path = self.brain / "agent/requests.md"
        first = [l for l in path.read_text().splitlines() if l.startswith("- [ ]")][0]
        path.write_text(path.read_text() + first + "\n")
        [r] = self.failing()
        self.assertIn("repeats line", r.problem)

    def test_a_queue_without_its_heading(self):
        (self.brain / "agent/requests.md").write_text("# Requests\n")
        [r] = self.failing()
        self.assertIn("no '## Queue' heading", r.problem)

    def test_ticked_lines_in_all_three_endings_pass(self):
        lines = [
            "- [x] 2026-11-13 18:02 | reminder | inbox/captures/2026-11-13-1802.md | due: - | done 2026-11-14 -> no change (founder marked done)",
            "- [x] 2026-11-13 18:03 | capture | inbox/captures/2026-11-13-1803.md | due: - | done 2026-11-14 -> dropped (founder)",
            "- [x] 2026-11-13 18:04 | capture | inbox/captures/2026-11-13-1804.md | due: - | done 2026-11-14 -> replaced by inbox/captures/2026-11-14-0900.md",
        ]
        path = self.brain / "agent/requests.md"
        path.write_text(path.read_text() + "\n".join(lines) + "\n")
        self.assertEqual(self.failing(), [])

    def test_not_a_git_repository_still_checks_the_files(self):
        plain = self.base / "plain"
        plain.mkdir()
        (plain / "agent").mkdir()
        (plain / "agent/AGENT_INSTRUCTIONS.md").write_text("rules\n")
        results = check_brain.check_brain(plain)
        problems = [r.problem for r in results if not r.ok]
        self.assertIn(f"{plain} is not a git repository.", problems)
        self.assertTrue(any("requests.md is missing" in p for p in problems))
        self.assertFalse([r for r in results if r.what == "agent/AGENT_INSTRUCTIONS.md, not empty" and not r.ok])

    def test_no_folder_at_all(self):
        [r] = check_brain.check_brain(self.base / "nowhere")
        self.assertIn("there is no folder", r.problem)
        self.assertIn("munshi init", r.fix)

    def test_command_line_exit_codes_and_wording(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["check-brain", str(self.brain)]), 0)
        self.assertIn("checks passed", out.getvalue())
        (self.brain / ".gitignore").write_text("")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["check-brain", str(self.brain)]), 1)
        self.assertIn("missing 1 of 8 things", out.getvalue())
        self.assertIn("Fix: echo 'inbox/' >>", out.getvalue())


class _FakeOllama(BaseHTTPRequestHandler):
    models = ["qwen3:4b-instruct", "qwen3:4b"]

    def do_GET(self):
        body = json.dumps({"models": [{"name": m} for m in self.models]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ModelCheckTest(unittest.TestCase):
    def serve(self, models):
        handler = type("H", (_FakeOllama,), {"models": models})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_all_there(self):
        host = self.serve(["qwen3:4b-instruct", "qwen3:4b"])
        self.assertEqual(llm.check_model(host, ["qwen3:4b-instruct", "qwen3:4b"]), "")

    def test_a_model_that_is_not_pulled(self):
        host = self.serve(["qwen3:4b"])
        line = llm.check_model(host, ["qwen3:4b-instruct", "qwen3:4b"])
        self.assertEqual(line, "The model qwen3:4b-instruct is not pulled. Run: ollama pull qwen3:4b-instruct")
        self.assertNotIn("\n", line)

    def test_two_models_not_pulled(self):
        host = self.serve([])
        line = llm.check_model(host, ["a:1", "b:2"])
        self.assertEqual(line, "The model a:1 and b:2 are not pulled. Run: ollama pull a:1 && ollama pull b:2")

    def test_a_name_without_a_tag_means_latest(self):
        host = self.serve(["llama3:latest"])
        self.assertEqual(llm.check_model(host, ["llama3"]), "")

    def test_ollama_not_running(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
        host = f"http://127.0.0.1:{server.server_address[1]}"
        server.server_close()  # nothing listens here now
        line = llm.check_model(host, ["qwen3:4b-instruct"])
        self.assertIn("Ollama is not answering at " + host, line)
        self.assertIn("ollama serve", line)
        self.assertNotIn("\n", line)

    def test_cli_says_so_on_stderr(self):
        from munshi.config import Config

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            line = cli.warn_if_model_missing(Config(host="http://127.0.0.1:9"))
        self.assertTrue(line)
        self.assertEqual(err.getvalue().strip(), "note: " + line)

    def test_the_startup_check_does_not_ask_for_the_thinking_model(self):
        from munshi.config import Config

        host = self.serve(["qwen3:4b-instruct"])  # what the quickstart pulls
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.warn_if_model_missing(Config(host=host)), "")
        self.assertEqual(err.getvalue(), "")

    def test_a_model_the_server_does_not_know_is_named_in_the_error(self):
        import urllib.error

        body = io.BytesIO(json.dumps({"error": "model 'x' not found"}).encode())
        problem = urllib.error.HTTPError("http://h/api/chat", 404, "Not Found", {}, body)
        with mock.patch("urllib.request.urlopen", side_effect=problem):
            with self.assertRaises(llm.ModelError) as caught:
                llm.chat("http://h", "x:1", [])
        self.assertEqual(str(caught.exception), "the model x:1 is not pulled. Run: ollama pull x:1")

    def test_an_unreachable_server_says_how_to_start_it(self):
        import urllib.error

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(llm.ModelError) as caught:
                llm.chat("http://h", "x", [])
        self.assertIn("ollama serve", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
