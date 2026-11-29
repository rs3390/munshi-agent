"""personas/template/: the starting point for a persona, and what its README promises."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from munshi import poetry, voice
from munshi.prompt import persona_card

REPO = Path(__file__).resolve().parent.parent
PACK = REPO / "personas" / "template"
README = (PACK / "README.md").read_text(encoding="utf-8")


class TemplateContentsTest(unittest.TestCase):
    def test_the_template_holds_three_files_and_no_persona_ships(self):
        self.assertEqual(sorted(p.name for p in PACK.iterdir()), ["PERSONA.md", "README.md", "VOICE.md"])
        self.assertEqual([p.name for p in (REPO / "personas").iterdir() if not p.name.startswith(".")], ["template"])

    def test_the_voice_skeleton_lists_every_key_in_order_with_its_plain_line(self):
        text = (PACK / "VOICE.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"(?m)^## (\S+)$", text), list(voice.PLAIN))
        for key, plain in voice.PLAIN.items():
            comment = f"## {key}\n<!-- plain:" + (f" {plain} -->" if plain else " -->")
            self.assertIn(comment, text, key)

    def test_the_skeleton_says_nothing_until_filled_in(self):
        lines, problems = voice.parse_voice_file((PACK / "VOICE.md").read_text(encoding="utf-8"))
        self.assertEqual((lines, problems), ({}, []))

    def test_every_plain_line_survives_as_a_persona_line(self):
        text = "\n".join(f"## {key}\n- {plain}" for key, plain in voice.PLAIN.items())
        lines, problems = voice.parse_voice_file(text)
        self.assertEqual(problems, [])
        self.assertEqual(lines, {k: [v] for k, v in voice.PLAIN.items() if v})

    def test_the_character_card_is_read_by_the_agent_and_fits(self):
        with tempfile.TemporaryDirectory() as brain:
            (Path(brain) / "agent").mkdir()
            (Path(brain) / "agent/PERSONA.md").write_text((PACK / "PERSONA.md").read_text(encoding="utf-8"))
            card = persona_card(Path(brain))
        self.assertTrue(card.startswith("[Replace this paragraph."))
        self.assertTrue(card.rstrip().endswith("never to write or quote poetry.]"), "the card is cut at 800 characters")

    def test_the_repository_ships_no_picture(self):
        pictures = [p for p in REPO.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".svg")]
        self.assertEqual(pictures, [])

    def test_set_avatar_needs_a_picture(self):
        script = (REPO / "deploy" / "set-avatar.sh").read_text(encoding="utf-8")
        self.assertIn('IMAGE="${1:-}"', script)
        self.assertIn("usage: deploy/set-avatar.sh", script)


class ReadmeKeepsItsPromisesTest(unittest.TestCase):
    def test_it_says_how_to_switch_a_persona_on(self):
        for phrase in ("voice = persona", "agent/PERSONA.md", "agent/VOICE.md", "MUNSHI_VOICE=persona",
                       "brief_couplet = true", "set-avatar.sh", "`sync`"):
            self.assertIn(phrase, README)

    def test_the_voice_setting_it_describes_is_the_codes(self):
        self.assertEqual(voice.VOICES, ("plain", "persona"))
        self.assertTrue(voice.Voice("anything").plain)

    def test_the_format_it_describes_is_the_one_the_parser_reads(self):
        example = re.search(r"```\n(## captured.*?)\n```", README, re.DOTALL).group(1)
        lines, problems = voice.parse_voice_file(example)
        self.assertEqual(problems, [])
        self.assertEqual(lines, {"captured": ["Noted.", "In the log."], "reminder_dated": ["Logged for {date}."]})
        self.assertIn("never the same one twice running", README)

    def test_poetry_credit_and_source(self):
        for phrase in ("not in this repository", "github.com/amir9ume/urdu_ghazals_rekhta", "Rekhta Foundation",
                       "rekhta.org", "died before 1925"):
            self.assertIn(phrase, README)

    def test_it_lists_exactly_the_poets_the_code_keeps(self):
        for poet in poetry.POETS.values():
            self.assertIn(poet, README)

    def test_the_line_length_it_quotes_is_the_codes(self):
        self.assertIn(f"over {poetry.MAX_LINE} characters", README)

    def test_the_example_line_has_the_shape_the_code_writes_and_reads(self):
        example = json.loads(re.search(r"```\n(\{.*\})\n```", README).group(1))
        with tempfile.TemporaryDirectory() as folder:
            ghazals = Path(folder) / "dataset" / "mirza-ghalib" / "en"
            ghazals.mkdir(parents=True)
            (ghazals / "x-mirza-ghalib-ghazals").write_text("first line\nsecond line\n", encoding="utf-8")
            out = Path(folder) / "shers.jsonl"
            self.assertEqual(poetry.build(Path(folder) / "dataset", out), 1)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(set(example), set(written))
            self.assertEqual((len(example["lines"]), len(written["lines"])), (2, 2))
            mine = Path(folder) / "mine.jsonl"
            mine.write_text(json.dumps(example, ensure_ascii=False) + "\n", encoding="utf-8")
            [sher] = poetry.load(mine)
        self.assertEqual((sher.id, sher.poet, len(sher.lines)), (example["id"], example["poet"], 2))
        for key in example:
            self.assertIn(f"`{key}`", README)

    def test_a_bad_line_really_does_disable_the_whole_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shers.jsonl"
            good = json.dumps({"id": "a#1", "poet": "Mir", "ghazal": "g", "lines": ["one", "two"]})
            path.write_text(good + "\n" + json.dumps({"id": "a#2", "poet": "Mir"}) + "\n", encoding="utf-8")
            self.assertEqual(poetry.load(path), [])
        self.assertIn("the whole file is ignored", README)


if __name__ == "__main__":
    unittest.main()
