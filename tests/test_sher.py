"""`sher <request>`: the model reads the request, code picks the couplet.
Added 2026-11-22 after "sher by Faiz" returned Ghalib and "an inspirational
sher" returned nothing. The lines below are test text, not poetry.
"""

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from munshi import llm, poetry
from munshi.config import Config
from munshi.loop import Agent
from tests.helpers import GIT_ENV, BrainFixture

SHERS = [
    ("g1", "Ghalib", ["test line one with faiz in it", "test line two of the first"]),
    ("g2", "Ghalib", ["test line with himmat and hausla", "test line about the manzil"]),
    ("g3", "Ghalib", ["test line on dilli", "test line closing it"]),
    ("m1", "Mir", ["test line of ishq", "test line with dil"]),
    ("m2", "Mir", ["test line with himmat for mir", "test line ending mir"]),
]


class Model:
    """Answers the request-reading call with a set reply; counts calls."""

    def __init__(self, reply=None, fail=False):
        self.reply, self.fail, self.calls = reply or {}, fail, []

    def __call__(self, host, model, messages, **kwargs):
        self.calls.append(messages)
        if self.fail:
            raise llm.ModelError("down")
        reply = {"poet": "", "themes": [], "words": []}
        reply.update(self.reply)
        return llm.Reply(text=json.dumps(reply), model=model, stats={})


class SherTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        old = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        self.file = Path(self.fx.state_dir) / "shers.jsonl"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.file, "w", encoding="utf-8") as out:
            for sid, poet, lines in SHERS:
                out.write(json.dumps({"id": sid, "poet": poet, "ghazal": lines[0], "lines": lines}) + "\n")
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir, poetry_file=self.file)

    def ask(self, text, model):
        agent = Agent(self.cfg, chat=model, now=lambda: datetime(2026, 11, 22, 9, 0))
        return agent.handle(text).text

    def test_a_poet_not_in_the_diwan_is_named_not_swapped(self):
        model = Model()
        reply = self.ask("sher by Faiz", model)
        self.assertTrue(reply.startswith("Faiz isn't in my diwan."), reply)
        self.assertNotIn("faiz in it", reply)  # the 15 Nov bug: the word faiz in a Ghalib line
        self.assertEqual(model.calls, [])  # named in code, no model needed

    def test_a_poet_the_model_names_is_checked_too(self):
        reply = self.ask("sher from the poet of Bol ke lab azad hain tere", Model({"poet": "Faiz Ahmad Faiz"}))
        self.assertTrue(reply.startswith("Faiz Ahmad Faiz isn't in my diwan."), reply)

    def test_a_poet_in_the_diwan_gives_only_his_verse(self):
        for _ in range(5):
            self.assertTrue(self.ask("sher by Mir", Model()).endswith("— Mir"))

    def test_an_english_theme_reaches_the_urdu_words(self):
        # The 15 Nov request; works from the theme list even if the model adds nothing.
        reply = self.ask("an inspirational sher", Model({"themes": ["inspiration"]}))
        self.assertIn("himmat", reply)

    def test_poet_and_theme_together(self):
        reply = self.ask("an inspirational sher by Mir", Model({"poet": "Mir", "themes": ["courage"]}))
        self.assertEqual(reply, "test line with himmat for mir\ntest line ending mir\n— Mir")

    def test_the_models_words_are_used(self):
        reply = self.ask("sher about the old city", Model({"themes": ["city"], "words": ["dilli"]}))
        self.assertIn("dilli", reply)

    def test_nothing_on_the_theme_says_so_for_that_poet(self):
        reply = self.ask("a sher by Mir about the sea", Model({"poet": "Mir", "themes": ["sea"], "words": ["samandar"]}))
        self.assertEqual(reply, "No couplet of Mir's on that in my diwan.")

    def test_a_word_already_in_the_diwan_skips_the_model(self):
        model = Model()
        self.assertIn("dilli", self.ask("sher dilli", model))
        self.assertEqual(model.calls, [])

    def test_the_model_being_down_still_gets_a_sher(self):
        self.assertIn("himmat", self.ask("sher on courage", Model(fail=True)))

    def test_the_model_is_told_not_to_write_verse(self):
        model = Model({"themes": ["hope"]})
        self.ask("a hopeful sher", model)
        self.assertIn("Never write", model.calls[0][-1]["content"])


class RequestTest(unittest.TestCase):
    def test_what_counts_as_asking_for_a_sher(self):
        from munshi.loop import split_prefix
        for text in ("an inspirational sher", "give me a sher by Mir", "a couplet on hope",
                     "sher by Faiz", "Ghalib ka sher", "send me another sher"):
            self.assertEqual(split_prefix(text)[0], "sher", text)
        for text in ("this sher was by Ghalib - I asked for a sher by Faiz",
                     "note the sher he quoted", "the sher in the brief was lovely"):
            self.assertNotEqual(split_prefix(text)[0], "sher", text)


class PoetNameTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(poetry.find_poet("sher by meer taqi meer"), ("Mir", ""))
        self.assertEqual(poetry.find_poet("mir anees ka marsiya"), ("Anees", ""))
        self.assertEqual(poetry.find_poet("Ghalib on wine"), ("Ghalib", ""))
        self.assertEqual(poetry.find_poet("sher by Faiz"), ("", "Faiz"))
        self.assertEqual(poetry.find_poet("something by Iqbal please"), ("", "Iqbal"))
        self.assertEqual(poetry.find_poet("a sher on hope"), ("", ""))


if __name__ == "__main__":
    unittest.main()
