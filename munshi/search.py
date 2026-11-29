"""A plain keyword search over the brain's Markdown.

This is the stand-in until the proper index (step 4). It reads the files on
each question, scores passages by how many of the question's words they hold,
gives rarer words more weight, and returns the best few.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

# The curated layer only. Raw intake, the agent's own files, scratch space and
# identity/ (who the founder is, read by people and not searched) are never
# searched. The brain's own search script skips identity/ too.
SEARCH_DIRS = ("knowledge", "startup", "writing", "outputs/briefings", "chief-of-staff")
SKIP_NAMES = {"_template.md", "README.md"}

PASSAGE_CHARS = 450
MAX_FILE_BYTES = 400_000

_STOPWORDS = set(
    """a about after again all also am an and any are as at be been being but by can could did do
    does for from had has have he her him his how i if in into is it its me my of on or our out
    say says said she so some than that the their them then there these they this to up us was
    we were what when where which who why will with would you your tell know find show give
    brain note notes file""".split()
)
# A question's word and the word the notes tend to use for the same thing.
_SYNONYMS = {
    "conclude": ["takeaway", "conclusion"],
    "concluded": ["takeaway", "conclusion"],
    "conclusion": ["takeaway"],
    "learn": ["takeaway", "lesson"],
    "learned": ["takeaway", "lesson"],
    "decide": ["decision"],
    "decided": ["decision"],
    "think": ["takeaway", "view"],
    "thought": ["takeaway", "view"],
}


@dataclass
class Passage:
    path: str
    heading: str
    text: str
    score: float
    # True when this is the "My takeaway" section of a note whose frontmatter
    # says takeaway_status: pending. The text is then prompts, not conclusions.
    pending_takeaway: bool = False
    # The note's takeaway_status, when the search reports it.
    takeaway_status: str = ""


_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


def split_frontmatter(text: str) -> tuple:
    """Return (frontmatter, body). Frontmatter is metadata, never a passage."""
    match = _FRONTMATTER.match(text)
    if not match:
        return "", text
    return match.group(1), text[match.end():]


def takeaway_is_pending(frontmatter: str) -> bool:
    return bool(re.search(r"^takeaway_status:\s*pending\s*$", frontmatter, re.MULTILINE))


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def query_groups(question: str) -> list:
    """One group per meaningful word in the question: the word and its synonyms."""
    words = re.findall(r"[a-z0-9][a-z0-9'&-]*", question.lower())
    groups: list = []
    for word in words:
        word = word.strip("'-")
        if len(word) < 3 or word in _STOPWORDS:
            continue
        group = []
        for candidate in [word] + _SYNONYMS.get(word, []):
            stem = _stem(candidate)
            if stem not in group:
                group.append(stem)
        if group not in groups:
            groups.append(group)
    return groups


def query_terms(question: str) -> list:
    terms: list = []
    for group in query_groups(question):
        for stem in group:
            if stem not in terms:
                terms.append(stem)
    return terms


def _markdown_files(brain: Path):
    for folder in SEARCH_DIRS:
        base = brain / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            if path.name in SKIP_NAMES or path.is_symlink():
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                yield path, path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue


def _split(text: str):
    """Yield (heading, passage) pairs: by heading, then by paragraph if long."""
    heading = ""
    block: list = []

    def flush():
        body = "\n".join(block).strip()
        if not body:
            return
        if len(body) <= PASSAGE_CHARS:
            yield heading, body
            return
        chunk = ""
        for paragraph in re.split(r"\n\s*\n", body):
            if chunk and len(chunk) + len(paragraph) > PASSAGE_CHARS:
                yield heading, chunk.strip()
                chunk = ""
            chunk += paragraph + "\n\n"
        if chunk.strip():
            yield heading, chunk.strip()

    for line in text.splitlines():
        if line.startswith("#"):
            yield from flush()
            block = []
            heading = line.lstrip("#").strip()
        else:
            block.append(line)
    yield from flush()


def _trim(text: str) -> str:
    if len(text) <= PASSAGE_CHARS:
        return text
    cut = text[:PASSAGE_CHARS]
    stop = max(cut.rfind(". "), cut.rfind("\n"))
    return (cut[: stop + 1] if stop > PASSAGE_CHARS // 2 else cut).rstrip() + " …"


def search(brain: Path, question: str, limit: int = 3) -> list:
    """Return up to `limit` passages that best match the question."""
    groups = query_groups(question)
    terms = query_terms(question)
    if not terms:
        return []
    # A passage must touch at least half of the question's words to count.
    needed = (len(groups) + 1) // 2
    patterns = {term: re.compile(r"\b" + re.escape(term)) for term in terms}

    files = list(_markdown_files(Path(brain)))
    if not files:
        return []

    # How many files mention each word: rare words count for more.
    seen_in = {term: 0 for term in terms}
    lowered_files = []
    for path, raw in files:
        frontmatter, text = split_frontmatter(raw)
        lowered = text.lower()
        name = path.stem.lower()
        lowered_files.append((path, text, takeaway_is_pending(frontmatter), name))
        for term, pattern in patterns.items():
            if pattern.search(lowered) or term in name:
                seen_in[term] += 1
    weight = {
        term: math.log(1 + len(files) / count) if count else 0.0 for term, count in seen_in.items()
    }
    if not any(weight.values()):
        return []

    found: list = []
    for path, text, pending, name in lowered_files:
        name_score = sum(weight[term] * 2 for term in terms if term in name)
        for heading, body in _split(text):
            haystack = (heading + "\n" + body).lower()
            body_score = sum(
                weight[term] * min(len(pattern.findall(haystack)), 3)
                for term, pattern in patterns.items()
            )
            # A section whose heading names the topic is likely the answer.
            heading_lower = heading.lower()
            body_score += sum(
                weight[term] * 2 for term, pattern in patterns.items() if pattern.search(heading_lower)
            )
            if body_score == 0 and name_score == 0:
                continue
            touched = sum(
                1
                for group in groups
                if any(patterns[stem].search(haystack) or stem in name for stem in group)
            )
            if touched < needed:
                continue
            # A passage in a matching file still needs some substance of its own.
            if body_score == 0 and len(body) < 80:
                continue
            found.append(
                Passage(
                    path=str(path.relative_to(brain)),
                    heading=heading,
                    text=_trim(body),
                    score=round(body_score + name_score, 3),
                    pending_takeaway=pending and heading.strip().lower() == "my takeaway",
                )
            )

    found.sort(key=lambda passage: passage.score, reverse=True)
    return found[:limit]
