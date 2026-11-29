"""The diwan: building it, searching it, and quoting from it. It works in any voice."""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from munshi import poetry, voice
from munshi.config import Config
from munshi.loop import Agent
from munshi.skills import morning_brief
from munshi.state import State
from tests.helpers import GIT_ENV, BrainFixture
from tests.test_agent import FakeModel

GHAZAL = (
    "aa ki mirī jaan ko qarār nahīñ hai\n"
    "tāqat-e-bedād-e-intizār nahīñ hai\n"
    "dete haiñ jannat hayāt-e-dahr ke badle\n"
    "nashsha ba-andāza-e-ḳhumār nahīñ hai\n"
)
ODD = "one line\nanother\na third\n"
MODERN = "a modern line\nstill in copyright\n"


def make_dataset(root: Path) -> Path:
    for folder, name, text in (
        ("mirza-ghalib", "aa-ki-mirii-jaan-mirza-ghalib-ghazals", GHAZAL),
        ("mirza-ghalib", "odd-mirza-ghalib-ghazals", ODD),
        ("faiz-ahmad-faiz", "modern-faiz-ahmad-faiz-ghazals", MODERN),
    ):
        (root / folder / "en").mkdir(parents=True, exist_ok=True)
        (root / folder / "en" / name).write_text(text, encoding="utf-8")
    return root


class PoetryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.out = self.base / "shers.jsonl"
        self.count = poetry.build(make_dataset(self.base / "dataset"), self.out)
        self.corpus = poetry.load(self.out)

    def test_build_keeps_classical_couplets_exactly(self):
        self.assertEqual(self.count, 2)  # the odd-lined ghazal and the modern poet are left out
        first = self.corpus[0]
        self.assertEqual(first.poet, "Ghalib")
        self.assertEqual(first.lines, ("aa ki mirī jaan ko qarār nahīñ hai", "tāqat-e-bedād-e-intizār nahīñ hai"))
        self.assertTrue(first.text().endswith("\n— Ghalib"))
        self.assertNotIn("Faiz", {s.poet for s in self.corpus})

    def test_search_allows_spelling_drift_on_long_words_only(self):
        self.assertEqual(poetry.search(self.corpus, "intezaar")[0].id, self.corpus[0].id)
        self.assertEqual(poetry.search(self.corpus, "jannat")[0].id, self.corpus[1].id)
        self.assertEqual(poetry.search(self.corpus, "zebra"), [])
        self.assertEqual(poetry.normalise("Intizār"), poetry.normalise("intizaar"))

    def test_pick_does_not_repeat_within_a_year(self):
        state = State(self.base / "state")
        seen = {poetry.pick(self.corpus, state, date(2026, 11, 13)).id for _ in range(2)}
        self.assertEqual(len(seen), 2)
        # A year later both are fresh again.
        self.assertIsNotNone(poetry.pick(self.corpus, state, date(2027, 11, 14)))

    def test_missing_corpus_loads_empty(self):
        self.assertEqual(poetry.load(self.base / "nope.jsonl"), [])


class AgentPoetryTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        os.environ["MUNSHI_VOICE"] = "plain"
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.poetry_file = Path(self.fx.state_dir) / "shers.jsonl"
        poetry.build(make_dataset(Path(self.fx.state_dir) / "dataset"), self.poetry_file)
        self.model = FakeModel()
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir,
                           poetry_file=self.poetry_file)
        self.now = datetime(2026, 11, 13, 7, 30)

    def agent(self, **changes):
        return Agent(replace(self.cfg, **changes), chat=self.model, now=lambda: self.now)

    def brief(self, **changes):
        return morning_brief.run(self.agent(**changes), self.now, fetcher=lambda url, timeout=20: b"")

    def test_sher_comes_from_the_diwan_without_the_model(self):
        agent = self.agent()
        reply = agent.handle("sher intezaar")
        self.assertEqual(reply.text, "aa ki mirī jaan ko qarār nahīñ hai\ntāqat-e-bedād-e-intizār nahīñ hai\n— Ghalib")
        self.assertTrue(agent.handle("sher").text.endswith("— Ghalib"))
        self.assertEqual(self.model.calls, [])  # words in the diwan, or nothing asked: no model
        # A request in other words is read by the model first.
        self.assertEqual(agent.handle("sher zebra").text, voice.PLAIN["no_sher"])
        self.assertEqual(len(self.model.calls), 1)

    def test_no_diwan_says_so(self):
        agent = self.agent(poetry_file=Path("/nonexistent/shers.jsonl"))
        self.assertIn("fetch-poetry.sh", agent.handle("sher").text)

    def test_the_brief_has_no_couplet_by_default(self):
        self.assertFalse(self.cfg.brief_couplet)
        text = self.brief()
        self.assertTrue(text.startswith("Morning brief, Fri 13 Nov"))
        self.assertNotIn("— Ghalib", text)

    def test_the_brief_carries_a_couplet_when_the_setting_is_on(self):
        text = self.brief(brief_couplet=True)
        self.assertTrue(text.rstrip().endswith("— Ghalib"))

    def test_the_couplet_does_not_depend_on_the_voice(self):
        os.environ["MUNSHI_VOICE"] = "persona"  # no VOICE.md in this brain: the lines are plain
        with self.assertLogs("munshi", "WARNING"):
            on = self.brief(brief_couplet=True)
            off = self.brief(brief_couplet=False)
        self.assertTrue(on.rstrip().endswith("— Ghalib"))
        self.assertNotIn("— Ghalib", off)

    def test_the_setting_on_with_no_diwan_adds_nothing(self):
        text = self.brief(brief_couplet=True, poetry_file=Path("/nonexistent/shers.jsonl"))
        self.assertTrue(text.startswith("Morning brief"))
        self.assertNotIn("—", text.split("\n")[-1])


if __name__ == "__main__":
    unittest.main()
