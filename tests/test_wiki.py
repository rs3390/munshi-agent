"""Offline Wikipedia: a tiny ZIM built here, read the way the Pi reads the real one."""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from munshi import llm, wiki
from munshi.config import Config
from munshi.loop import Agent, split_prefix
from tests.helpers import GIT_ENV, BrainFixture

try:
    from libzim.writer import Creator, Hint, Item, StringProvider

    HAVE_LIBZIM = True
except ImportError:  # the Pi needs: sudo apt install python3-libzim
    HAVE_LIBZIM = False

PAGES = {
    "Chandni_Chowk": ("Chandni Chowk",
                      "<p>Chandni Chowk is one of the oldest and busiest markets in Old Delhi, India. "
                      "It was built in the 17th century by Mughal emperor Shah Jahan.<sup>[1]</sup></p>"
                      "<table><tr><td>Infobox junk</td></tr></table>"),
    "Gurdwara_Sis_Ganj_Sahib": ("Gurdwara Sis Ganj Sahib",
                               "<p>Gurdwara Sis Ganj Sahib is a gurdwara in Chandni Chowk, Delhi. Who built "
                               "it, and who built Chandni Chowk around it, is told in the market's history; "
                               "Chandni Chowk was built up around the gurdwara's lane.</p>"),
    "Suba_of_Delhi": ("Suba of Delhi",
                      "<p>The Suba of Delhi was a province of the Mughal Empire. Who built its capital's "
                      "markets, such as Chandni Chowk, and who built its forts, is part of its story.</p>"),
    "Mirza_Ghalib": ("Mirza Ghalib",
                     "<p>Mirza Asadullah Baig Khan, known as Ghalib, was an Urdu and Persian poet of the "
                     "Mughal Empire, who lived in Ballimaran near Chandni Chowk.</p>"),
    # Added 2026-11-22: the founder's failed questions and the namesake.
    "Chandni_Chowk,_Kolkata": ("Chandni Chowk, Kolkata",
                               "<p>Chandni Chowk is a market in central Kolkata, West Bengal, known for "
                               "electronics shops. It is named after the Chandni Chowk of Delhi.</p>"),
    "Transformers": ("Transformers",
                     "<p>Transformers is a media franchise produced by Hasbro and Takara Tomy, about robots "
                     "that change into vehicles, with toys, films and comics.</p>"),
    "Transformer": ("Transformer",
                    "<p>A transformer is an electrical device that transfers energy between circuits by "
                    "electromagnetic induction, used to raise or lower voltage on the grid.</p>"),
    "Transformer_(deep_learning_architecture)": ("Transformer (deep learning architecture)",
                    "<p>The transformer is a deep learning architecture based on the multi-head attention "
                    "mechanism, proposed in a 2017 paper by researchers at Google.</p>"),
    "Attention_Is_All_You_Need": ("Attention Is All You Need",
                    "<p>Attention Is All You Need is a 2017 research paper in machine learning by eight "
                    "scientists at Google. It introduced the transformer architecture.</p>"),
}


if HAVE_LIBZIM:
    class Page(Item):
        def __init__(self, path, title, body):
            super().__init__()
            self._path, self._title, self._body = path, title, body

        def get_path(self):
            return self._path

        def get_title(self):
            return self._title

        def get_mimetype(self):
            return "text/html"

        def get_contentprovider(self):
            return StringProvider(f"<html><head><title>{self._title}</title></head><body>{self._body}</body></html>")

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: True}


def build_zim(folder: Path, indexed: bool = True) -> Path:
    path = folder / "wikipedia_test_mini.zim"
    with Creator(str(path)).config_indexing(indexed, "eng") as creator:
        creator.set_mainpath("Chandni_Chowk")
        for slug, (title, body) in PAGES.items():
            creator.add_item(Page(slug, title, body))
        for name, value in (("Title", "Test"), ("Language", "eng"), ("Creator", "test"),
                            ("Publisher", "test"), ("Name", "test"), ("Description", "test"),
                            ("Date", "2026-11-21")):
            creator.add_metadata(name, value)
    return path


class IntroTest(unittest.TestCase):
    def test_intro_keeps_paragraphs_and_drops_tables_and_footnotes(self):
        text = wiki.intro(PAGES["Chandni_Chowk"][1], 600)
        self.assertIn("built in the 17th century", text)
        self.assertNotIn("[1]", text)
        self.assertNotIn("Infobox", text)

    def test_intro_cuts_at_a_sentence(self):
        text = wiki.intro(PAGES["Chandni_Chowk"][1], 90)
        self.assertTrue(text.endswith("India."), text)

    def test_phrases_keep_small_words_inside_a_title(self):
        phrases = wiki.phrases("paper on transformer, attention is all you need")
        self.assertEqual(phrases[0], "attention is all you need")  # the part after the comma, whole
        self.assertIn("transformer", phrases)
        self.assertLess(phrases.index("attention is all you need"), phrases.index("transformer"))
        self.assertEqual(wiki.phrases("transformers paper")[0], "transformers")  # "paper" is the kind

    def test_wiki_is_a_prefix(self):
        self.assertEqual(split_prefix("wiki who built chandni chowk"), ("wiki", "who built chandni chowk"))


@unittest.skipUnless(HAVE_LIBZIM, "libzim not installed")
class ZimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls._tmp.name) / "indexed"
        cls.folder.mkdir()
        build_zim(cls.folder)
        cls.titles_only = Path(cls._tmp.name) / "titles-only"  # no full-text index: titles must do it
        cls.titles_only.mkdir()
        build_zim(cls.titles_only, indexed=False)

    @classmethod
    def tearDownClass(cls):
        wiki._archives.clear()
        cls._tmp.cleanup()

    def test_exact_title_beats_articles_that_only_mention_it(self):
        # 2026-11-21 on the Pi: the whole question went to full text first and
        # Sis Ganj and Suba of Delhi filled every slot.
        found = wiki.search(self.folder, "who built chandni chowk")
        self.assertEqual(found[0].title, "Chandni Chowk")

    def test_title_and_full_text_search(self):
        found = wiki.search(self.folder, "chandni chowk")
        self.assertEqual(found[0].title, "Chandni Chowk")
        self.assertIn("Shah Jahan", found[0].text)
        found = wiki.search(self.folder, "Ballimaran poet")
        self.assertIn("Mirza Ghalib", [a.title for a in found])

    def test_a_title_with_small_words_is_found(self):
        # 2026-11-22 on the Pi: "is" was dropped before titles were tried.
        for folder in (self.folder, self.titles_only):
            found = wiki.search(folder, "paper on transformer, attention is all you need")
            self.assertEqual(found[0].title, "Attention Is All You Need", folder.name)

    def test_a_kind_word_picks_the_right_namesake(self):
        # 2026-11-22 on the Pi: "transformers paper" reached the toy franchise.
        for folder in (self.folder, self.titles_only):
            titles = [a.title for a in wiki.search(folder, "transformers paper")]
            self.assertIn(titles[0], ("Attention Is All You Need", "Transformer (deep learning architecture)"), folder.name)
            self.assertNotIn("Transformers", titles, folder.name)

    def test_a_namesake_is_dropped_unless_asked_for(self):
        # 2026-11-21: Chandni Chowk, Kolkata came back beside the Delhi article.
        titles = [a.title for a in wiki.search(self.folder, "who built chandni chowk")]
        self.assertNotIn("Chandni Chowk, Kolkata", titles)
        titles = [a.title for a in wiki.search(self.folder, "chandni chowk kolkata")]
        self.assertEqual(titles[0], "Chandni Chowk, Kolkata")

    def test_the_check_shows_its_working(self):
        lines = wiki.explain(self.folder, "transformers paper")
        self.assertTrue(any(line.startswith("phrases:") for line in lines))
        self.assertTrue(any("Attention Is All You Need" in line for line in lines))

    def test_agent_answers_from_the_articles_and_lists_them(self):
        fx = BrainFixture()
        self.addCleanup(fx.cleanup)
        old = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        seen = []

        def chat(host, model, messages, **kwargs):
            seen.append(messages)
            return llm.Reply(text="Shah Jahan built it.\nSources: Wikipedia", model=model, stats={})

        cfg = replace(Config(), brain_path=fx.brain, state_dir=fx.state_dir, wiki_dir=self.folder)
        agent = Agent(cfg, chat=chat, now=lambda: datetime(2026, 11, 21, 9, 0))
        reply = agent.handle("wiki who built chandni chowk")
        self.assertEqual(reply.text, "Shah Jahan built it.")
        self.assertEqual(reply.sources[0], "Wikipedia: Chandni Chowk")
        self.assertIn("Extracts from an offline copy of Wikipedia", seen[0][-1]["content"])
        self.assertEqual(len(seen[0]), 1)  # no rulebook, no brain


class MissingTest(unittest.TestCase):
    def test_no_file_says_what_to_do(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(wiki.WikiUnavailable) as ctx:
                wiki.search(Path(empty), "anything")
            self.assertIn("no .zim file", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
