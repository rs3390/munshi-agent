"""News for the morning brief: fetch feeds, rank headlines against interests.

The feeds and interests are a file in the brain,
agent/skills/morning-brief/feeds.md, so they are edited like any note. Code
fetches and ranks; feed text never reaches the model, because it is written
by outsiders and could carry instructions.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("munshi")

FEEDS_FILE = "agent/skills/morning-brief/feeds.md"
MAX_BYTES = 2_000_000
FETCH_TIMEOUT = 15
MAX_AGE = timedelta(hours=48)
TOP, PER_INTEREST = 5, 2
SEEN_KEEP = 600
ATOM = "{http://www.w3.org/2005/Atom}"
_STOP = set("about after their there these those which while with from into over under news".split())


@dataclass
class Settings:
    feeds: list  # (name, url)
    interests: list
    min_score: float


@dataclass
class Headline:
    source: str
    title: str
    link: str
    summary: str
    published: Optional[datetime]
    score: float = 0.0
    interest: int = -1


def load_settings(brain: Path) -> Optional[Settings]:
    try:
        text = (Path(brain) / FEEDS_FILE).read_text(encoding="utf-8")
    except OSError:
        return None
    feeds, interests, section = [], [], ""
    min_score = 0.6
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        found = re.match(r"min_score:\s*([0-9.]+)", line)
        if found:
            min_score = float(found.group(1))
        if not line.startswith("- "):
            continue
        item = line[2:].strip()
        if section == "feeds" and "|" in item:
            name, url = (part.strip() for part in item.split("|", 1))
            if url.startswith(("https://", "http://")):
                feeds.append((name, url))
        elif section == "interests" and item:
            interests.append(item)
    return Settings(feeds, interests, min_score)


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "munshi/1 (personal news brief)"})
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("feed too large")
    return data


def _clean(text: Optional[str], limit: int) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"&[a-z#0-9]+;", " ", text)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _when(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _split_publisher(headline: "Headline") -> "Headline":
    """Google News titles end " - Publisher"; move that into the source."""
    if headline.source.startswith("Google News") and " - " in headline.title:
        title, publisher = headline.title.rsplit(" - ", 1)
        if title and 0 < len(publisher) <= 60:
            headline.title, headline.source = title.strip(), f"{publisher.strip()} via Google News"
    return headline


def parse(source: str, data: bytes) -> list:
    """Headlines from RSS or Atom. Only http(s) links are kept."""
    root = ElementTree.fromstring(data)
    found = []
    for item in root.iter("item"):
        found.append(Headline(source, _clean(item.findtext("title"), 160), (item.findtext("link") or "").strip(),
                              _clean(item.findtext("description"), 240), _when(item.findtext("pubDate"))))
    for entry in root.iter(ATOM + "entry"):
        link = next((l.get("href", "") for l in entry.iter(ATOM + "link") if l.get("rel", "alternate") == "alternate"), "")
        found.append(Headline(source, _clean(entry.findtext(ATOM + "title"), 160), link.strip(),
                              _clean(entry.findtext(ATOM + "summary"), 240),
                              _when(entry.findtext(ATOM + "published") or entry.findtext(ATOM + "updated"))))
    return [_split_publisher(h) for h in found if h.title and h.link.startswith(("https://", "http://"))]


def _keyword_scores(interests: list, texts: list) -> list:
    """Fallback without the embedding model: share of an interest's words in the headline."""
    words = [{w for w in re.findall(r"[a-z]{5,}", i.lower()) if w not in _STOP} for i in interests]
    scores = []
    for text in texts:
        present = set(re.findall(r"[a-z]{5,}", text.lower()))
        best = max(range(len(words)), key=lambda n: len(words[n] & present), default=0)
        hits = len(words[best] & present) if words else 0
        scores.append([0.7 if hits >= 2 else 0.6 if hits == 1 else 0.0, best])
    return scores


def score(cfg, interests: list, headlines: list) -> str:
    """Fills each headline's score. Returns "meaning" or "keyword"."""
    texts = [f"{h.title}. {h.summary}" for h in headlines]
    python = Path(cfg.search_python).expanduser()
    cache = str(cfg.brain_path.expanduser() / ".cache" / "search" / "models")
    scores, how = None, "meaning"
    if python.is_file() and texts:
        try:
            done = subprocess.run(
                [str(python), str(Path(__file__).with_name("news_rank.py"))],
                input=json.dumps({"interests": interests, "texts": texts, "cache": cache}),
                capture_output=True, text=True, timeout=180,
            )
            if done.returncode == 0:
                scores = json.loads(done.stdout)["scores"]
            else:
                log.warning("news ranking failed: %s", done.stderr.strip()[-200:])
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as error:
            log.warning("news ranking failed: %s", error)
    if scores is None:
        scores, how = _keyword_scores(interests, texts), "keyword"
    for headline, (value, index) in zip(headlines, scores):
        headline.score, headline.interest = value, index
    return how


def gather(cfg, now: datetime, fetcher: Callable[[str], bytes] = fetch, report: Optional[list] = None) -> tuple:
    """(settings, every recent headline scored, how they were scored)."""
    settings = load_settings(cfg.brain_path.expanduser())
    if settings is None or not settings.feeds or not settings.interests:
        return settings, [], ""
    cutoff = now.astimezone(timezone.utc) - MAX_AGE  # a naive time is read as local
    headlines = []
    for name, url in settings.feeds:
        try:
            items = parse(name, fetcher(url))
        except Exception as error:  # one broken feed must not stop the brief
            log.warning("feed %s failed: %s", name, error)
            if report is not None:
                report.append((name, f"failed: {error}"))
            continue
        recent = [h for h in items if h.published is None or h.published >= cutoff]
        if report is not None:
            report.append((name, f"ok, {len(items)} items, {len(recent)} from the last 48 h"))
        headlines += recent
    unique = {}
    for headline in headlines:
        unique.setdefault(headline.title.lower(), headline)
    headlines = list(unique.values())
    how = score(cfg, settings.interests, headlines)
    return settings, headlines, how


def _key(headline: Headline) -> str:
    return hashlib.sha1(headline.title.lower().encode("utf-8")).hexdigest()[:16]


def pick(settings: Settings, headlines: list, seen: set) -> list:
    chosen, per, pairs = [], {}, set()
    for headline in sorted(headlines, key=lambda h: h.score, reverse=True):
        if headline.score < settings.min_score or _key(headline) in seen:
            continue
        if per.get(headline.interest, 0) >= PER_INTEREST:
            continue
        # One publisher per interest: a series of near-identical pieces fills one slot.
        if (headline.source, headline.interest) in pairs:
            continue
        pairs.add((headline.source, headline.interest))
        per[headline.interest] = per.get(headline.interest, 0) + 1
        chosen.append(headline)
        if len(chosen) >= TOP:
            break
    return chosen


def section(agent, now: datetime, fetcher: Callable[[str], bytes] = fetch) -> str:
    """The brief's News lines, or "" when there is nothing worth showing."""
    settings, headlines, _how = gather(agent.cfg, now, fetcher)
    if not settings or not headlines:
        return ""
    seen = list(agent.state.get("news_seen", []) or [])
    chosen = pick(settings, headlines, set(seen))
    if not chosen:
        return ""
    agent.state.set(news_seen=(seen + [_key(h) for h in chosen])[-SEEN_KEEP:])
    lines = ["News"]
    for headline in chosen:
        lines.append(f"- {headline.title} ({headline.source})\n  {headline.link}")
    return "\n".join(lines)


def check(agent, now: datetime, fetcher: Callable[[str], bytes] = fetch) -> str:
    """For the founder: which feeds work, and the top scores, to tune min_score."""
    report: list = []
    settings, headlines, how = gather(agent.cfg, now, fetcher, report)
    if settings is None:
        return f"No feeds file at {FEEDS_FILE}."
    lines = [f"{name}: {status}" for name, status in report]
    lines.append(f"\nScored by {how or 'nothing'}; min_score {settings.min_score}. Best 15:")
    for headline in sorted(headlines, key=lambda h: h.score, reverse=True)[:15]:
        interest = settings.interests[headline.interest].split(":")[0] if headline.interest >= 0 else "-"
        mark = "*" if headline.score >= settings.min_score else " "
        lines.append(f"{mark} {headline.score:.2f}  [{interest}]  {headline.title} ({headline.source})")
    return "\n".join(lines)
