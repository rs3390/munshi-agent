"""What the built-in search reads, and what it leaves alone."""

import unittest

from munshi.search import SEARCH_DIRS, search
from tests.helpers import BrainFixture


class SearchScopeTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)

    def test_identity_is_not_a_searched_folder(self):
        self.assertNotIn("identity", SEARCH_DIRS)

    def test_a_note_in_identity_is_not_found(self):
        self.fx.write("identity/background.md", "# Background\n\n## Who I am\n\nI keep zeppelins in a hangar.\n")
        self.assertEqual(search(self.fx.brain, "zeppelins hangar"), [])

    def test_the_same_words_in_knowledge_are_found(self):
        self.fx.write("identity/background.md", "# Background\n\n## Who I am\n\nI keep zeppelins in a hangar.\n")
        self.fx.write("knowledge/topics/airships.md", "# Airships\n\n## Hangars\n\nZeppelins live in a hangar.\n")
        found = search(self.fx.brain, "zeppelins hangar")
        self.assertEqual([p.path for p in found], ["knowledge/topics/airships.md"])


if __name__ == "__main__":
    unittest.main()
