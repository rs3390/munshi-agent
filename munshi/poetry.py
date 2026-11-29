"""The diwan: classical couplets, quoted exactly, chosen by code.

He is always correct about his poetry, so no model ever writes, recalls or
edits a verse. Every couplet comes word for word from the corpus built here,
from Rekhta's texts as collected in github.com/amir9ume/urdu_ghazals_rekhta,
and is shown with its poet. Only poets long out of copyright are kept.

The corpus lives on the Pi only (deploy/fetch-poetry.sh builds it), never in
a repository: the transliterations are Rekhta's work, used here privately.
"""

from __future__ import annotations

import difflib
import json
import random
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

# Folder in the dataset -> how the agent names the poet. Classical poets only:
# all died before 1925, so their verse is free of copyright everywhere.
POETS = {
    "mirza-ghalib": "Ghalib",
    "meer-taqi-meer": "Mir",
    "bahadur-shah-zafar": "Zafar",
    "dagh-dehlvi": "Dagh",
    "wali-mohammad-wali": "Wali",
    "meer-anees": "Anees",
    "naji-shakir": "Naji",
    "altaf-hussain-hali": "Hali",
    "akbar-allahabadi": "Akbar Allahabadi",
    "ameer-khusrau": "Khusrau",
}
# How the founder may name each poet in the diwan. Longest first when matching,
# so "mir anees" is Anees and not Mir. Added 2026-11-22.
POET_NAMES = {
    "Ghalib": ("ghalib", "mirza ghalib", "asad", "asadullah khan"),
    "Mir": ("mir", "meer", "mir taqi", "meer taqi", "mir taqi mir", "meer taqi meer"),
    "Zafar": ("zafar", "bahadur shah zafar", "bahadur shah"),
    "Dagh": ("dagh", "daagh", "dagh dehlvi", "daagh dehlvi", "dagh dehlavi"),
    "Wali": ("wali", "wali dakhani", "wali deccani", "wali mohammad wali"),
    "Anees": ("anees", "anis", "mir anees", "meer anees", "mir anis"),
    "Naji": ("naji", "naji shakir"),
    "Hali": ("hali", "altaf hussain hali", "maulana hali"),
    "Akbar Allahabadi": ("akbar allahabadi", "akbar ilahabadi", "akbar"),
    "Khusrau": ("khusrau", "khusro", "amir khusrau", "ameer khusrau", "amir khusro"),
}
# Poets he may ask for who are not in the diwan: their verse is still in
# copyright, or not in the dataset. Named so the answer can say so plainly.
OUTSIDE_POETS = {
    "faiz": "Faiz", "faiz ahmad faiz": "Faiz", "iqbal": "Iqbal", "allama iqbal": "Iqbal",
    "faraz": "Faraz", "ahmad faraz": "Faraz", "firaq": "Firaq", "firaq gorakhpuri": "Firaq",
    "jaun": "Jaun Elia", "jaun elia": "Jaun Elia", "john elia": "Jaun Elia", "sahir": "Sahir",
    "sahir ludhianvi": "Sahir", "gulzar": "Gulzar", "majaz": "Majaz", "parveen shakir": "Parveen Shakir",
    "nida fazli": "Nida Fazli", "jigar": "Jigar", "jigar moradabadi": "Jigar", "josh malihabadi": "Josh",
    "kaifi azmi": "Kaifi Azmi", "majrooh": "Majrooh", "majrooh sultanpuri": "Majrooh",
    "nasir kazmi": "Nasir Kazmi", "momin": "Momin", "momin khan momin": "Momin", "zauq": "Zauq",
    "dard": "Dard", "khwaja mir dard": "Dard", "jan nisar akhtar": "Jan Nisar Akhtar",
    "javed akhtar": "Javed Akhtar", "rahat indori": "Rahat Indori", "bashir badr": "Bashir Badr",
}
# English themes -> Roman Urdu words a couplet on them would hold. The verse
# itself always comes from the diwan; this only aims the word search.
THEMES = {
    ("inspiration", "inspirational", "inspiring", "courage", "brave", "strength", "resolve", "motivation",
     "motivational", "determination", "hope", "hopeful", "perseverance"):
        ("himmat", "hausla", "umeed", "manzil", "junoon", "azm", "jurat", "toofan"),
    ("love", "romantic", "romance", "lover", "beloved"): ("ishq", "mohabbat", "yaar", "dil", "mehboob"),
    ("sorrow", "sad", "grief", "pain", "melancholy", "heartbreak"): ("gham", "dard", "aansu", "ashk", "ranj"),
    ("longing", "waiting", "wait", "desire"): ("intezaar", "aarzoo", "tamanna", "hasrat"),
    ("separation", "parting"): ("hijr", "judai", "firaq", "furqat"),
    ("union", "meeting"): ("visal", "wasl", "mulaqat"),
    ("wine", "tavern", "drink", "drinking"): ("mai", "saqi", "maikhana", "jaam", "sharab", "paimana"),
    ("death", "mortality"): ("maut", "qaza", "mar"),
    ("life", "living"): ("zindagi", "hayat", "jeena"),
    ("time", "age", "era"): ("waqt", "zamana", "daur"),
    ("delhi",): ("dilli", "dehli"),
    ("night",): ("raat", "shab"),
    ("beauty", "beautiful"): ("husn", "jamal", "haseen"),
    ("god", "faith", "divine", "prayer"): ("khuda", "iman", "dua", "sajda"),
    ("world",): ("duniya", "jahan", "aalam"),
    ("friend", "friendship"): ("dost", "yaar", "rafeeq"),
    ("patience",): ("sabr", "sabar"),
    ("heart",): ("dil", "jigar"),
    ("dream", "dreams"): ("khwab", "khwaab"),
    ("spring",): ("bahar", "gul", "chaman"),
}
REQUEST_FILLER = set("""
sher shers shayari couplet couplets verse poem a an the by of from on about please give me some one
ka ki ke se par any kuch ek another more read send
""".split())


def _phrase_in(text: str, phrase: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", text) is not None


def find_poet(text: str) -> tuple:
    """(diwan poet, '') or ('', poet not in the diwan) or ('', '') for a request."""
    lowered = " ".join(unmark(t) for t in _tokens(text))
    inside = sorted(((alias, poet) for poet, aliases in POET_NAMES.items() for alias in aliases),
                    key=lambda pair: -len(pair[0]))
    outside = sorted(OUTSIDE_POETS.items(), key=lambda pair: -len(pair[0]))
    for alias, poet in sorted(inside + [(a, "\0" + p) for a, p in outside], key=lambda pair: -len(pair[0])):
        if _phrase_in(lowered, alias):
            return ("", poet[1:]) if poet.startswith("\0") else (poet, "")
    return "", ""


def theme_words(themes) -> list:
    """Roman Urdu search words for English themes: "inspiration" -> himmat, hausla, ..."""
    words = []
    for theme in themes:
        key = unmark(str(theme))
        for names, urdu in THEMES.items():
            if key in names or (len(key) > 4 and any(key.startswith(n[:5]) for n in names)):
                words += [w for w in urdu if w not in words]
    return words


def request_words(text: str, poet_aliases: tuple = ()) -> list:
    """The request's own words, without filler and without the poet's name."""
    lowered = " ".join(unmark(t) for t in _tokens(text))
    for alias in sorted(poet_aliases, key=len, reverse=True):
        lowered = re.sub(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])", " ", lowered)
    return [w for w in lowered.split() if w and w not in REQUEST_FILLER]


def in_vocabulary(corpus: list, words: list) -> bool:
    """True when the diwan's own search finds every word, spelt its loose way
    (intezaar = intizār): a Roman Urdu request, no model needed."""
    return bool(words) and all(search(corpus, w) for w in words)


MAX_LINE = 75      # longer lines wrap badly on a phone
NO_REPEAT_DAYS = 365


@dataclass(frozen=True)
class Sher:
    id: str
    poet: str
    ghazal: str        # the ghazal's first line, to find it again
    lines: tuple

    def text(self) -> str:
        return "\n".join(self.lines) + f"\n— {self.poet}"


# --- building the corpus, on the Pi -----------------------------------------

def build(dataset: Path, out: Path) -> int:
    """Read the dataset's Roman (en) texts and write one couplet per line of JSON."""
    count = 0
    out = Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    temp = out.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as sink:
        for folder, poet in POETS.items():
            source = Path(dataset) / folder / "en"
            if not source.is_dir():
                continue
            for ghazal in sorted(source.iterdir()):
                lines = [" ".join(l.split()) for l in ghazal.read_text(encoding="utf-8").splitlines()]
                lines = [l for l in lines if l]
                if len(lines) < 2 or len(lines) % 2:
                    continue  # not clean couplets: skip rather than guess
                slug = ghazal.name.replace(f"-{folder}-ghazals", "")
                for n in range(0, len(lines), 2):
                    pair = (lines[n], lines[n + 1])
                    if max(len(l) for l in pair) > MAX_LINE:
                        continue
                    record = {"id": f"{slug}#{n // 2 + 1}", "poet": poet, "ghazal": lines[0], "lines": pair}
                    sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                    count += 1
    temp.replace(out)
    return count


def load(path: Path) -> list:
    try:
        with open(Path(path).expanduser(), encoding="utf-8") as source:
            return [Sher(r["id"], r["poet"], r["ghazal"], tuple(r["lines"])) for r in map(json.loads, source)]
    except (OSError, ValueError, KeyError):
        return []


# --- choosing -----------------------------------------------------------------

def _recent(state, today: date) -> dict:
    shown = dict(state.get("shers_shown", {}) or {})
    return {k: v for k, v in shown.items() if (today - date.fromisoformat(v)).days < NO_REPEAT_DAYS}


def _remember(state, sher: Sher, today: date) -> None:
    shown = _recent(state, today)
    shown[sher.id] = today.isoformat()
    state.set(shers_shown=shown)


def pick(corpus: list, state, today: date, rng: Optional[random.Random] = None,
         among: Optional[list] = None) -> Optional[Sher]:
    """A couplet not shown in the last year, from `among` if given."""
    pool = among if among is not None else corpus
    if not pool:
        return None
    seen = _recent(state, today)
    fresh = [s for s in pool if s.id not in seen] or pool
    sher = (rng or random.Random()).choice(fresh)
    _remember(state, sher, today)
    return sher


# --- searching Roman Urdu, which is spelt many ways ----------------------------

def unmark(word: str) -> str:
    """dillī -> dilli: no marks, letters kept."""
    flat = unicodedata.normalize("NFKD", word.lower())
    flat = "".join(c for c in flat if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", flat)


def normalise(word: str) -> str:
    """intizār, intezaar and intizaar all come out close: no marks, no doubled letters."""
    return re.sub(r"(.)\1+", r"\1", unmark(word))


def _tokens(text: str) -> list:
    return [t for t in re.split(r"[\s\-'.,!?]+", text) if t]


def _words(text: str) -> set:
    return {w for w in (normalise(t) for t in _tokens(text)) if len(w) > 1}


def search(corpus: list, query: str) -> list:
    """Couplets sharing the most words with the query, best match first:
    the same letters (dilli = dillī) count 3, the same word spelt looser
    (intezaar = intizaar) 2, a near spelling of a long word 1."""
    tokens = [t for t in _tokens(query) if len(normalise(t)) > 2]
    if not tokens or not corpus:
        return []
    indexed = []
    for sher in corpus:
        words = _tokens(" ".join(sher.lines))
        indexed.append((sher, {unmark(w) for w in words}, {normalise(w) for w in words}))
    vocabulary = sorted(set().union(*(loose for _, _, loose in indexed)))
    wanted = []
    for t in tokens:
        loose = normalise(t)
        close = difflib.get_close_matches(loose, vocabulary, n=8, cutoff=0.85) if len(loose) >= 5 else []
        wanted.append((unmark(t), loose, {c for c in close if c != loose and abs(len(c) - len(loose)) <= 2}))
    best, scored = 0, []
    for sher, exact, loose_words in indexed:
        score = 0
        for word, loose, near in wanted:
            score += 3 if word in exact else 2 if loose in loose_words else 1 if near & loose_words else 0
        if score and score >= best:
            if score > best:
                best, scored = score, []
            scored.append(sher)
    return scored


def main(argv: list) -> int:
    """python3 -m munshi poetry-build <dataset folder> [out file]"""
    from .config import load_config

    if not argv:
        print("usage: python3 -m munshi poetry-build <dataset folder> [out file]")
        return 2
    out = Path(argv[1]) if len(argv) > 1 else load_config().poetry_file
    count = build(Path(argv[0]), out)
    print(f"{count} couplets in {out.expanduser()}")
    return 0 if count else 1
