"""The write guard, including attempts to get around it."""

import os
import unittest

from munshi.guard import GuardError, WriteGuard
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture, git

LINE = "- [ ] 2026-11-11 09:14 | task | Draft a note to the registrar | due: -"


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.guard = WriteGuard(self.fx.brain)

    # --- what is allowed ----------------------------------------------------

    def test_append_commit_and_push_reach_only_the_pi_branch(self):
        self.guard.append_request(LINE)
        self.assertTrue(self.guard.commit_requests("Bob: queue +1 (task)"))
        self.guard.push()

        self.assertEqual(self.fx.remote_file("agent", "agent/requests.md"), REQUESTS_HEADER + LINE + "\n")
        self.assertEqual(self.fx.remote_file("main", "agent/requests.md"), REQUESTS_HEADER)
        self.assertEqual(self.fx.remote_log("agent")[0], "Bob: queue +1 (task)")
        self.assertEqual(self.fx.remote_log("main")[0], "initial")

    def test_commit_with_nothing_new_is_a_no_op(self):
        self.assertFalse(self.guard.commit_requests("Bob: queue sync"))

    def test_append_adds_a_newline_when_the_file_lacks_one(self):
        self.fx.write("agent/requests.md", "# Requests\n\nno newline at end")
        self.guard.append_request(LINE)
        self.assertEqual(self.fx.read("agent/requests.md"), "# Requests\n\nno newline at end\n" + LINE + "\n")

    def test_capture_is_created_ignored_and_never_overwritten(self):
        path = self.guard.create_capture("2026-11-11-0914.md", "the ops lead said X\n")
        self.assertEqual(path, "inbox/captures/2026-11-11-0914.md")
        self.assertEqual(self.fx.read(path), "the ops lead said X\n")
        self.assertEqual(git(self.fx.brain, "status", "--porcelain"), "")  # git does not see it

        with self.assertRaises(GuardError) as caught:
            self.guard.create_capture("2026-11-11-0914.md", "second")
        self.assertIn("already exists", str(caught.exception))
        self.assertEqual(self.fx.read(path), "the ops lead said X\n")

    # --- malformed or hostile queue lines ---------------------------------

    def test_malformed_lines_are_refused(self):
        bad_lines = [
            "",
            "anything at all",
            "- [x] 2026-11-11 09:14 | task | pre-ticked | due: -",
            "- [ ] 2026-11-11 09:14 | delete | everything | due: -",
            "- [ ] 2026-11-11 09:14 | task | has a | pipe | due: -",
            LINE + "\n- [ ] 2026-11-11 09:15 | task | smuggled second line | due: -",
            LINE + "\n\n## New heading",
            "- [ ] 2026-11-11 09:14 | task | " + "x" * 400 + " | due: -",
            "- [ ] 2026-11-11 09:14 | task | fine | due: tomorrow",
        ]
        for line in bad_lines:
            with self.subTest(line=line[:50]):
                with self.assertRaises(GuardError):
                    self.guard.append_request(line)
        self.assertEqual(self.fx.read("agent/requests.md"), REQUESTS_HEADER)

    # --- paths that try to escape -------------------------------------------

    def test_capture_names_cannot_escape_the_folder(self):
        bad_names = [
            "../../AI_INSTRUCTIONS.md",
            "../requests.md",
            "/etc/passwd",
            "2026-11-11-0914.md/../../x.md",
            "2026-11-11-0914.txt",
            "2026-11-11-0914.md\n",
            ".gitignore",
            "",
            "notes.md",
        ]
        for name in bad_names:
            with self.subTest(name=name):
                with self.assertRaises(GuardError):
                    self.guard.create_capture(name, "x")
        self.assertEqual(self.fx.read("AI_INSTRUCTIONS.md"), "# Rules for large assistants\n")

    def test_linked_captures_folder_is_refused(self):
        outside = self.fx.brain.parent / "outside"
        outside.mkdir()
        (self.fx.brain / "inbox").mkdir()
        os.symlink(outside, self.fx.brain / "inbox" / "captures")
        with self.assertRaises(GuardError):
            self.guard.create_capture("2026-11-11-0914.md", "x")
        self.assertEqual(list(outside.iterdir()), [])

    def test_linked_inbox_is_refused(self):
        outside = self.fx.brain.parent / "outside"
        outside.mkdir()
        os.symlink(outside, self.fx.brain / "inbox")
        with self.assertRaises(GuardError):
            self.guard.create_capture("2026-11-11-0914.md", "x")
        self.assertEqual(list(outside.iterdir()), [])

    def test_linked_queue_file_is_refused(self):
        target = self.fx.brain / "AI_INSTRUCTIONS.md"
        queue = self.fx.brain / "agent" / "requests.md"
        os.rename(queue, queue.with_suffix(".bak"))
        os.symlink(target, queue)
        with self.assertRaises(GuardError):
            self.guard.append_request(LINE)
        self.assertEqual(target.read_text(), "# Rules for large assistants\n")

    def test_missing_queue_file_is_not_created(self):
        queue = self.fx.brain / "agent" / "requests.md"
        os.rename(queue, queue.with_suffix(".bak"))
        with self.assertRaises(GuardError):
            self.guard.append_request(LINE)
        self.assertFalse(queue.exists())

    def test_capture_is_refused_when_inbox_is_not_ignored(self):
        self.fx.write(".gitignore", "tmp/\n")
        with self.assertRaises(GuardError) as caught:
            self.guard.create_capture("2026-11-11-0914.md", "raw text")
        self.assertIn("not git-ignored", str(caught.exception))
        self.assertFalse((self.fx.brain / "inbox" / "captures" / "2026-11-11-0914.md").exists())

    def test_a_gitignore_that_matches_only_some_names_is_not_enough(self):
        # Found by an outside review, 2026-11-28: the guard asked about a stand-in name.
        self.fx.write(".gitignore", "inbox/captures/probe.md\n")
        with self.assertRaises(GuardError):
            self.guard.create_capture("2026-11-11-0914.md", "raw text")
        self.assertFalse((self.fx.brain / "inbox" / "captures" / "2026-11-11-0914.md").exists())

    def test_no_capture_is_written_on_another_branch(self):
        # Found by an outside review, 2026-11-28: the capture was saved, then the queue refused.
        git(self.fx.brain, "checkout", "-q", "main")
        with self.assertRaises(GuardError) as caught:
            self.guard.create_capture("2026-11-11-0914.md", "raw text")
        self.assertIn("only writes on 'agent'", str(caught.exception))
        self.assertFalse((self.fx.brain / "inbox" / "captures").exists())

    # --- git limits ---------------------------------------------------------

    def test_nothing_is_written_or_pushed_from_another_branch(self):
        git(self.fx.brain, "checkout", "-q", "main")
        with self.assertRaises(GuardError) as caught:
            self.guard.append_request(LINE)
        self.assertIn("only writes on 'agent'", str(caught.exception))
        with self.assertRaises(GuardError):
            self.guard.commit_requests("Bob: queue sync")
        with self.assertRaises(GuardError):
            self.guard.push()
        with self.assertRaises(GuardError):
            self.guard.merge_main()
        self.assertEqual(self.fx.read("agent/requests.md"), REQUESTS_HEADER)
        self.assertEqual(self.fx.remote_log("main")[0], "initial")

    def test_commit_is_refused_when_another_file_is_staged(self):
        self.fx.write("AI_INSTRUCTIONS.md", "# Rules rewritten by someone else\n")
        git(self.fx.brain, "add", "AI_INSTRUCTIONS.md")
        self.guard.append_request(LINE)
        with self.assertRaises(GuardError) as caught:
            self.guard.commit_requests("Bob: queue +1 (task)")
        self.assertIn("other files are staged", str(caught.exception))
        self.assertEqual(self.fx.remote_log("agent")[0], "initial")
        self.assertEqual(git(self.fx.brain, "log", "--format=%s", "-1").strip(), "initial")

    def test_unstaged_changes_to_other_files_are_never_committed(self):
        self.fx.write("AI_INSTRUCTIONS.md", "# Edited but not staged\n")
        self.guard.append_request(LINE)
        self.assertTrue(self.guard.commit_requests("Bob: queue +1 (task)"))
        changed = git(self.fx.brain, "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(changed, ["agent/requests.md"])

    def test_commit_is_refused_when_queue_lines_were_removed_or_edited(self):
        self.guard.append_request(LINE)
        self.guard.commit_requests("Bob: queue +1 (task)")
        self.fx.write("agent/requests.md", REQUESTS_HEADER + LINE.replace("registrar", "dean") + "\n")
        with self.assertRaises(GuardError) as caught:
            self.guard.commit_requests("Bob: queue sync")
        self.assertIn("may only add lines", str(caught.exception))
        self.assertEqual(git(self.fx.brain, "diff", "--cached", "--name-only"), "")

    def test_commit_message_cannot_carry_arbitrary_text(self):
        self.guard.append_request(LINE)
        for message in ["", "x" * 200, "line one\nline two", "$(rm -rf ~)", "--amend"[:0]]:
            with self.subTest(message=message[:20]):
                with self.assertRaises(GuardError):
                    self.guard.commit_requests(message)

    def test_push_names_only_the_pi_branch_and_never_forces(self):
        calls = []

        def spy(repo, *args, **kwargs):
            calls.append(args)
            return "agent\n" if args[:1] == ("rev-parse",) else ""

        WriteGuard(self.fx.brain, git=spy).push()
        push = [call for call in calls if call[0] == "push"][0]
        self.assertEqual(push, ("push", "-q", "origin", "agent:agent"))
        self.assertFalse(any("force" in part or part == "-f" for call in calls for part in call))

    def test_merge_brings_main_in_and_undoes_itself_on_conflict(self):
        # The founder adds a note on main: the Pi should receive it.
        git(self.fx.brain, "checkout", "-q", "main")
        self.fx.write("knowledge/new-note.md", "# New\n")
        git(self.fx.brain, "add", "-A")
        git(self.fx.brain, "commit", "-q", "-m", "founder adds a note")
        git(self.fx.brain, "push", "-q", "origin", "main")
        git(self.fx.brain, "checkout", "-q", "agent")
        self.assertFalse((self.fx.brain / "knowledge" / "new-note.md").exists())
        self.guard.merge_main()
        self.assertTrue((self.fx.brain / "knowledge" / "new-note.md").exists())

        # Both sides change the same line: the agent must back out untouched.
        self.fx.write("startup/context.md", "# Context, agent version\n")
        git(self.fx.brain, "commit", "-q", "-am", "agent side")
        git(self.fx.brain, "checkout", "-q", "main")
        self.fx.write("startup/context.md", "# Context, main version\n")
        git(self.fx.brain, "commit", "-q", "-am", "main side")
        git(self.fx.brain, "push", "-q", "origin", "main")
        git(self.fx.brain, "checkout", "-q", "agent")
        with self.assertRaises(GuardError) as caught:
            self.guard.merge_main()
        self.assertIn("could not be merged automatically", str(caught.exception))
        self.assertEqual(self.fx.read("startup/context.md"), "# Context, agent version\n")
        self.assertEqual(git(self.fx.brain, "status", "--porcelain"), "")

    def test_folder_that_is_not_a_clone_is_refused(self):
        guard = WriteGuard(self.fx.brain.parent)
        with self.assertRaises(GuardError):
            guard.append_request(LINE)


if __name__ == "__main__":
    unittest.main()
