"""Personal defaults live in config, not in code."""

import tempfile
import unittest
from pathlib import Path

from munshi import eval_commitments as ev
from munshi.config import Config, ConfigError, load_config
from munshi.prompt import REWRITE_NOTE_WORDS, clean_rewrite, rewrite_request

REPO = Path(__file__).resolve().parent.parent


def write_ini(text: str) -> str:
    folder = tempfile.mkdtemp()
    path = Path(folder) / "config.ini"
    path.write_text(text, encoding="utf-8")
    return str(path)


class PersonalDefaultsTest(unittest.TestCase):
    def test_nothing_personal_is_set_by_default(self):
        cfg = Config()
        self.assertEqual(cfg.founder_name, "")
        self.assertEqual(cfg.rewrite_drop, ())
        self.assertEqual(cfg.name, "Bob")
        self.assertEqual(cfg.voice, "plain")
        self.assertFalse(cfg.brief_couplet)

    def test_settings_are_read_from_the_file(self):
        cfg = load_config(write_ini("[agent]\nfounder_name = Sam\n[search]\nrewrite_drop = Course, Seminar ,, \n"))
        self.assertEqual(cfg.founder_name, "Sam")
        self.assertEqual(cfg.rewrite_drop, ("course", "seminar"))

    def test_the_voice_and_the_brief_couplet_are_read_from_the_file(self):
        cfg = load_config(write_ini("[agent]\nvoice = Persona\nbrief_couplet = true\n"))
        self.assertEqual((cfg.voice, cfg.brief_couplet), ("persona", True))

    def test_the_example_config_loads_and_names_the_starter_founder(self):
        cfg = load_config(str(REPO / "config.example.ini"))
        self.assertEqual(cfg.founder_name, "Raj")
        self.assertEqual(cfg.rewrite_drop, ())
        self.assertEqual((cfg.voice, cfg.brief_couplet), ("plain", False))

    def test_the_founders_name_counts_as_self_in_the_promise_eval(self):
        self.assertFalse(ev.who_matches("self", "Sam"))
        self.assertTrue(ev.who_matches("self", "Sam", founder="Sam"))
        self.assertTrue(ev.who_matches("self", "me"))
        self.assertTrue(ev.who_matches("self", "the founder"))
        self.assertFalse(ev.who_matches("self", "Justin", founder="Sam"))

    def test_no_name_is_hard_coded_as_a_self_name(self):
        self.assertEqual(ev.SELF_NAMES, {"", "me", "myself", "self", "i", "founder", "the founder"})


class RewriteWordsTest(unittest.TestCase):
    def test_built_in_words_are_always_dropped(self):
        self.assertEqual(clean_rewrite("kaizen", "kaizen founder startup notes"), "kaizen")

    def test_nothing_describing_one_persons_notes_is_built_in(self):
        for word in ("school", "case", "cases", "course", "courses", "study", "energy-startup"):
            self.assertEqual(clean_rewrite("kaizen", f"kaizen {word}"), f"kaizen {word}", word)

    def test_configured_words_are_dropped_unless_the_question_used_them(self):
        self.assertEqual(clean_rewrite("kaizen", "kaizen seminar", ("seminar",)), "kaizen")
        self.assertEqual(clean_rewrite("a seminar on kaizen", "kaizen seminar", ("seminar",)), "kaizen seminar")

    def test_the_request_names_the_built_in_and_configured_words(self):
        text = rewrite_request("what is kaizen?", ("seminar", "course"))
        self.assertIn("Question: what is kaizen?", text)
        self.assertIn("(" + ", ".join(REWRITE_NOTE_WORDS) + ", seminar, course)", text)


if __name__ == "__main__":
    unittest.main()


class WritesOutsideTheBrainTest(unittest.TestCase):
    """Found by an outside review, 2026-11-28: state_dir inside the brain let `stop` change a tracked file."""

    def test_state_dir_inside_the_brain_is_refused(self):
        brain = tempfile.mkdtemp()
        path = write_ini(f"[brain]\npath = {brain}\n\n[agent]\nstate_dir = {brain}/knowledge\n")
        with self.assertRaises(ConfigError) as caught:
            load_config(path)
        self.assertIn("state_dir", str(caught.exception))

    def test_token_file_inside_the_brain_is_refused(self):
        brain = tempfile.mkdtemp()
        path = write_ini(f"[brain]\npath = {brain}\n\n[api]\ntoken_file = {brain}/token\n")
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_the_defaults_are_outside(self):
        brain = tempfile.mkdtemp()
        load_config(write_ini(f"[brain]\npath = {brain}\n"))
