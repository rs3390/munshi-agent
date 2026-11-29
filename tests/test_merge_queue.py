"""Sync settles a conflict in the queue file line by line. Added 2026-11-22,
after the first such conflict: drops on Signal beside ticks made in a session."""

import os
import unittest

from munshi.guard import GuardError, WriteGuard, merge_queue
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture, git

A = "- [ ] 2026-11-19 13:12 | capture | inbox/captures/2026-11-19-1312.md | due: -"
B = "- [ ] 2026-11-20 10:01 | capture | inbox/captures/2026-11-20-1001.md | due: -"
C = "- [ ] 2026-11-21 22:34 | capture | inbox/captures/2026-11-21-2234.md | due: -"
A_DROPPED = A.replace("- [ ]", "- [x]") + " | done 2026-11-22 -> dropped (founder)"
C_DROPPED = C.replace("- [ ]", "- [x]") + " | done 2026-11-22 -> dropped (founder)"
B_FILED = B.replace("- [ ]", "- [x]") + " | done 2026-11-22 -> startup/faculty-relationships.md"
NEW = "- [ ] 2026-11-22 10:54 | reminder | inbox/captures/2026-11-22-1054.md | due: 2026-11-23 14:00"
NEW_DONE = ("- [x] 2026-11-22 10:51 | reminder | inbox/captures/2026-11-22-1051-2.md | due: 2026-11-22 10:56"
            " | done 2026-11-22 -> no change (founder marked done)")


def queue(*lines):
    return REQUESTS_HEADER + "\n".join(lines) + "\n"


class MergeQueueTest(unittest.TestCase):
    def test_todays_conflict(self):
        """The 22 Nov case: agent dropped A and C and added two lines; main filed B."""
        text, problem = merge_queue(queue(A, B, C), queue(A_DROPPED, B, C_DROPPED, NEW_DONE, NEW), queue(A, B_FILED, C))
        self.assertEqual(problem, "")
        self.assertEqual(text, queue(A_DROPPED, B_FILED, C_DROPPED, NEW_DONE, NEW))

    def test_mains_tick_stands_when_both_ticked(self):
        text, _ = merge_queue(queue(B), queue(B.replace("- [ ]", "- [x]") + " | done 2026-11-22 -> dropped (founder)"),
                              queue(B_FILED))
        self.assertEqual(text, queue(B_FILED))

    def test_mains_header_edits_come_through(self):
        theirs = queue(A, B).replace("# Requests", "# Requests (rules updated)")
        text, problem = merge_queue(queue(A, B), queue(A_DROPPED, B), theirs)
        self.assertEqual(problem, "")
        self.assertTrue(text.startswith("# Requests (rules updated)"))

    def test_anything_else_stops_the_merge(self):
        base = queue(A, B)
        cases = {
            "removed on agent": (queue(B), queue(A, B_FILED)),
            "removed on main": (queue(A_DROPPED, B), queue(B_FILED)),
            "reworded on agent": (queue(A.replace("1312", "1313"), B), queue(A, B_FILED)),
            "unticked on main": (queue(A_DROPPED, B), queue(A, B).replace("- [ ] 2026-11-20", "- [?] 2026-11-20")),
            "header changed on agent": (base.replace("# Requests", "# Mine"), queue(A, B_FILED)),
            "a stray line on agent": (queue(A, B, "anything at all"), queue(A, B_FILED)),
        }
        for name, (ours, theirs) in cases.items():
            text, problem = merge_queue(base, ours, theirs)
            self.assertEqual(text, "", name)
            self.assertTrue(problem, name)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.guard = WriteGuard(self.fx.brain)
        # Both branches start from the same queue.
        git(self.fx.brain, "checkout", "-q", "main")
        self.fx.write("agent/requests.md", queue(A, B, C))
        git(self.fx.brain, "commit", "-q", "-am", "queue")
        git(self.fx.brain, "push", "-q", "origin", "main")
        git(self.fx.brain, "checkout", "-q", "agent")
        git(self.fx.brain, "merge", "-q", "main")

    def on_main(self, text, path="agent/requests.md"):
        git(self.fx.brain, "checkout", "-q", "main")
        self.fx.write(path, text)
        git(self.fx.brain, "add", "-A")
        git(self.fx.brain, "commit", "-q", "-m", "a session on main")
        git(self.fx.brain, "push", "-q", "origin", "main")
        git(self.fx.brain, "checkout", "-q", "agent")

    def on_agent(self, text, path="agent/requests.md"):
        self.fx.write(path, text)
        git(self.fx.brain, "add", "-A")
        git(self.fx.brain, "commit", "-q", "-m", "Bob on agent")

    def test_sync_settles_todays_conflict(self):
        self.on_agent(queue(A_DROPPED, B, C_DROPPED, NEW_DONE, NEW))
        self.on_main(queue(A, B_FILED, C))
        self.assertTrue(self.guard.merge_main())
        self.assertEqual(self.fx.read("agent/requests.md"), queue(A_DROPPED, B_FILED, C_DROPPED, NEW_DONE, NEW))
        self.assertEqual(git(self.fx.brain, "status", "--porcelain"), "")
        self.assertEqual(len(git(self.fx.brain, "log", "-1", "--format=%P").split()), 2)  # a merge commit
        self.assertFalse(self.guard.commit_requests("Bob: queue sync"))  # nothing left over

    def test_a_merge_without_a_conflict_says_so(self):
        self.on_main(queue(A, B, C), path="knowledge/new.md")
        self.assertFalse(self.guard.merge_main())

    def test_a_conflict_in_another_file_still_stops(self):
        self.on_agent(queue(A_DROPPED, B, C))
        self.on_agent("# agent\n", path="startup/context.md")
        self.on_main(queue(A, B_FILED, C))
        self.on_main("# main\n", path="startup/context.md")
        with self.assertRaises(GuardError):
            self.guard.merge_main()
        self.assertEqual(self.fx.read("agent/requests.md"), queue(A_DROPPED, B, C))
        self.assertEqual(git(self.fx.brain, "status", "--porcelain"), "")

    def test_a_queue_conflict_it_cannot_settle_still_stops(self):
        self.on_agent(queue(A_DROPPED, B.replace("1001", "1002"), C))
        self.on_main(queue(A, B_FILED, C))
        with self.assertRaises(GuardError):
            self.guard.merge_main()
        self.assertEqual(git(self.fx.brain, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
