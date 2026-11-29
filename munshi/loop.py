"""The agent's loop: one message in, one reply out.

Code acts; the model sorts and writes. A model this size is not relied on
to report what it did, so:

  1. Plain code handles the first word: raw, think, private, note, remind,
     find, status, stop, resume, sync, outbox, open, done, drop, edit, show,
     yes, no; and a greeting gets the menu. "none" after a list, and a bare
     day or time just after a reminder, are answered in code too.
  2. Otherwise the model sorts the message into one fixed label.
  3. Code carries out the label and sends the confirmation.
  4. Only a lookup that found something is answered in the model's words,
     from passages the search supplied. Code lists the sources.
"""

from __future__ import annotations

import json
import functools
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Optional

from . import actions, brainsearch, checklist, llm, offers, poetry, queue_edits, voice, wiki
from .config import Config
from .dates import find_due, find_due_date, parse_iso, say_due
from .guard import GuardError, WriteGuard
from .outbox import Outbox
from .prompt import (
    LABELS,
    PENDING_NOTE,
    clean_rewrite,
    rewrite_request,
    SHER_REQUEST,
    SHER_SCHEMA,
    SORT_SCHEMA,
    answer_request,
    load_rulebook,
    sort_request,
)
from .state import State

PREFIXES = ("raw", "think", "private", "note", "remind", "find", "wiki", "sher")
COMMANDS = ("status", "stop", "resume", "sync", "outbox", "open", "sher")
GREETINGS = ("hi", "hello", "hey", "menu", "help", "namaste", "salaam", "adaab", "ram ram")

@functools.lru_cache(maxsize=None)
def _greeting(name: str = ""):
    """A greeting, optionally followed by "there" or the agent's configured name."""
    extra = "|".join(["there"] + ([re.escape(name.lower())] if name else []))
    return re.compile(r"(?:%s)(?:\s+(?:%s))?[\s!.,?]*" % ("|".join(GREETINGS), extra))


MENU_BODY = """note <text> - keep it
remind <text> - a reminder; name a day or a time (fri, 5pm, in 2 hours)
private <text> - kept on the Pi, off GitHub
find <question> - search the brain
wiki <question> - offline Wikipedia
open - your to-dos and notes, numbered
done 1 3 - tick those off (or done and a few words)
drop 4 - clear a note or to-do you don't need
show 5, edit 5 <words> - read one in full, or change it
remind 6 fri 5pm - give one a day or time
yes, yes 1, no - answer a reminder offer from a note
sher, or sher <word> - a couplet
raw or think <question> - ask the model directly
status, sync, outbox, stop, resume"""


def menu(v: voice.Voice) -> str:
    return f"{v.say('menu_head')}\n\n{MENU_BODY}\n\n{v.say('menu_tail')}"


MENU = menu(voice.Voice("plain"))

EMPTY_MESSAGE = "That message was empty."
# The plain wording. What is sent comes from the agent's voice.
PAUSED = voice.PLAIN["paused"]
REFUSED = voice.PLAIN["refused"]
NOT_FOUND = voice.PLAIN["not_found"]


# "an inspirational sher", "give me a sher by Mir", "a couplet on hope": a
# message that is a request for a sher. "this sher was by Ghalib" is not.
_SHER_ASK = re.compile(
    r"(?:(?:please\s+)?(?:give|send|share|tell|recite)\s+(?:me\s+)?)?(?:an?|one|some|another)?\s*"
    r"(?:[\w'-]+\s+){0,3}?(?:sher|shayari|couplet)"
    r"(?:\s+(?:by|of|from|on|about|for|ka|ki|ke)\b.*)?[\s?.!]*",
    re.IGNORECASE | re.DOTALL,
)

# The program lists sources itself; drop any the model appends.
_SOURCE_LINES = re.compile(r"(?:\n[ \t]*sources?[ \t]*:[^\n]*)+\s*\Z", re.IGNORECASE)


def split_prefix(text: str, name: str = "") -> tuple:
    """Return (mode, body). A prefix is one word, then a space or a colon."""
    stripped = text.strip()
    lowered = stripped.lower()
    if lowered in COMMANDS:
        return lowered, ""
    if _greeting(name.lower()).fullmatch(lowered):
        return "menu", ""
    if checklist.parse_done(stripped) is not None:
        return "done", stripped
    if offers.parse_answer(stripped) is not None:
        return offers.parse_answer(stripped)[0], stripped
    if lowered.rstrip(".! ") == "done":
        return "done_last", ""
    verb = re.match(r"(done|drop|edit|show)\b[\s:]*(.*)\Z", stripped, re.IGNORECASE | re.DOTALL)
    if verb:
        word, rest = verb.group(1).lower(), verb.group(2).strip()
        if word == "done":
            return "done_words", rest
        if word == "drop" and (not rest or checklist.parse_numbers(rest)):
            return "drop", rest
        if word in ("edit", "show") and re.match(r"\d{1,2}\b", rest):
            return word, rest
    for word in PREFIXES:
        if lowered == word:
            return word, ""
        if lowered.startswith(word) and stripped[len(word)] in " :":
            return word, stripped[len(word) + 1 :].strip()
    if len(stripped) <= 120 and _SHER_ASK.fullmatch(stripped):
        return "sher", stripped
    return "agent", stripped


@dataclass
class Agent:
    cfg: Config
    chat: Callable[..., llm.Reply] = llm.chat
    now: Callable[[], datetime] = datetime.now
    guard: Optional[WriteGuard] = None
    state: Optional[State] = None
    voice: Optional[voice.Voice] = None
    _system: Optional[str] = field(default=None, repr=False)

    def __post_init__(self):
        if self.guard is None:
            self.guard = WriteGuard(self.cfg.brain_path)
        if self.state is None:
            self.state = State(self.cfg.state_dir)
        if self.voice is None:
            self.voice = voice.for_config(self.cfg)

    # --- entry point -------------------------------------------------------

    def handle(self, text: str, on_token: Optional[Callable[[str], None]] = None) -> llm.Reply:
        mode, body = split_prefix(text, self.cfg.name)

        if mode == "status":
            return self._status()
        if mode == "stop":
            self.state.set(paused=True)
            return llm.Reply(text=self.voice.say("stop"), label="stop")
        if mode == "resume":
            self.state.set(paused=False)
            return llm.Reply(text=self.voice.say("resume"), label="resume")
        if mode == "sync":
            return self._sync_with_main()
        if mode == "outbox":
            return self._read_outbox()
        if mode == "menu":
            return llm.Reply(text=menu(self.voice), label="menu")
        if mode == "sher":
            return self._sher(body)
        if mode == "open":
            return self._open_list()
        if mode == "done":
            return self._mark_done(checklist.parse_done(body))
        if mode in ("yes", "no"):
            kind, numbers = offers.parse_answer(body)
            return offers.answer(self, kind, numbers)
        if mode == "done_last":
            return queue_edits.done_last_ping(self) or llm.Reply(
                text="Done with what? Send done and the number from open, or done and a few words.", label="done"
            )
        if mode == "done_words":
            ticked_one = queue_edits.done_by_words(self, body)
            if ticked_one:
                return ticked_one
            mode, body = "agent", text.strip()  # nothing fits: sort it like any message
        if mode == "drop":
            return queue_edits.drop(self, checklist.parse_numbers(body))
        if mode == "show":
            return queue_edits.show(self, int(re.match(r"\d+", body).group()))
        if mode == "edit":
            number = re.match(r"\d+", body).group()
            return queue_edits.edit(self, int(number), body[len(number):].strip(" :"))

        if not body:
            return llm.Reply(text=EMPTY_MESSAGE)

        if mode == "raw":
            return self._direct(self.cfg.default_model, body, self.cfg.keep_alive, on_token=on_token)
        if mode == "think":
            return self._direct(
                self.cfg.reasoning_model, body, self.cfg.reasoning_keep_alive, think=True, on_token=on_token
            )
        if mode == "private":
            day, at = find_due(body, self.now())
            return self._save(body, kind="private", due=day, at=at)
        if mode == "note":
            return self._save(body, kind="capture")
        if mode == "remind":
            numbered = re.match(r"(\d{1,2})\s+(.+)\Z", body, re.DOTALL)
            if numbered and queue_edits.is_bare_when(numbered.group(2), self.now()):
                return queue_edits.reschedule(self, int(numbered.group(1)), numbered.group(2))
            day, at = find_due(body, self.now())
            return self._save(text.strip(), kind="reminder", due=day, at=at)
        if mode == "find":
            # A lookup, decided in code: a bare phrase is never mistaken for a note.
            return self._lookup(body, on_token=on_token)
        if mode == "wiki":
            return self._wiki(body, on_token=on_token)

        if queue_edits.is_none(body, self.cfg.name):
            answered = queue_edits.answer_none(self)
            if answered:
                return answered
        moved = queue_edits.follow_up(self, body)
        if moved:
            return moved

        label, due, sort_stats = self._sort(body)
        if label == "capture":
            reply = self._save(body, kind="capture")
        elif label == "reminder":
            day, at = find_due(body, self.now())
            if at is not None:  # a named time settles the day too: "at 5pm" is today or tomorrow
                due = day
            reply = self._save(body, kind="reminder", due=due, at=at if due == day else None)
        elif label == "queue":
            reply = self._queue(body)
        elif label == "refuse":
            reply = llm.Reply(text=self.voice.say("refused"), label="refuse")
        else:
            reply = self._lookup(body, on_token=on_token)
        reply.stats = llm.combine_stats(sort_stats, reply.stats)
        return reply

    # --- the model's two jobs ---------------------------------------------

    def system(self) -> str:
        """The fixed opening, read from the brain once per run."""
        if self._system is None:
            self._system = load_rulebook(self.cfg.rulebook_path)
        return self._system

    def _sort(self, body: str) -> tuple:
        """Ask the model for a label. Anything unexpected becomes 'queue'."""
        today = self.now().date()
        reply = self.chat(
            self.cfg.host,
            self.cfg.default_model,
            [
                {"role": "system", "content": self.system()},
                {"role": "user", "content": sort_request(body, today)},
            ],
            options={"num_ctx": self.cfg.num_ctx, "temperature": 0, "num_predict": 40},
            output_schema=SORT_SCHEMA,
            keep_alive=self.cfg.keep_alive,
            timeout=self.cfg.timeout_seconds,
        )
        label, model_due = "queue", None
        try:
            parsed = json.loads(reply.text)
            if isinstance(parsed, dict):
                if parsed.get("label") in LABELS:
                    label = parsed["label"]
                model_due = parse_iso(str(parsed.get("due", "")))
        except ValueError:
            pass

        due: Optional[date] = None
        if label == "reminder":
            # Trust the calendar arithmetic done in code over the model's.
            due = find_due_date(body, today)
            if due is None and model_due is not None and model_due >= today:
                due = model_due
        return label, due, reply.stats

    def _rewrite(self, question: str) -> tuple:
        """(keywords, stats). The model names what a vague question is about.
        Sent after the rulebook, so the rulebook already read is reused."""
        try:
            reply = self.chat(
                self.cfg.host,
                self.cfg.default_model,
                [
                    {"role": "system", "content": self.system()},
                    {"role": "user", "content": rewrite_request(question, self.cfg.rewrite_drop)},
                ],
                options={"num_ctx": self.cfg.num_ctx, "temperature": 0, "num_predict": 40},
                keep_alive=self.cfg.keep_alive,
                timeout=self.cfg.search_timeout,
            )
        except llm.ModelError:
            return "", {}
        return clean_rewrite(question, reply.text, self.cfg.rewrite_drop)[:200], reply.stats

    def _lookup(self, question: str, on_token=None) -> llm.Reply:
        keywords, rewrite_stats = "", {}
        if self.cfg.search_rewrite and brainsearch.available(self.cfg):
            keywords, rewrite_stats = self._rewrite(question)
        query = f"{question} {keywords}".strip()
        passages, _engine = brainsearch.search_brain(self.cfg, query, original=question)
        if not passages:
            return llm.Reply(text=self.voice.say("not_found"), label="lookup")
        reply = self.chat(
            self.cfg.host,
            self.cfg.default_model,
            [
                {"role": "system", "content": self.system()},
                {"role": "user", "content": answer_request(question, passages)},
            ],
            options={
                "num_ctx": self.cfg.num_ctx,
                "temperature": self.cfg.temperature,
                "num_predict": self.cfg.answer_tokens,
            },
            keep_alive=self.cfg.keep_alive,
            timeout=self.cfg.timeout_seconds,
            on_token=on_token,
        )
        reply.text = _SOURCE_LINES.sub("", reply.text).strip()
        sources, notes = [], []
        for passage in passages:
            if passage.path not in sources:
                sources.append(passage.path)
            if passage.pending_takeaway or passage.takeaway_status == "pending":
                note = PENDING_NOTE.format(path=passage.path)
                if note not in notes:
                    notes.append(note)
        if rewrite_stats:
            reply.stats = llm.combine_stats(rewrite_stats, reply.stats)
        reply.label = "lookup"
        reply.sources = sources
        reply.notes = notes  # stated by code, whatever the model wrote
        return reply

    def _wiki(self, question: str, on_token=None) -> llm.Reply:
        """Offline Wikipedia: code finds the articles, the model answers from them."""
        try:
            articles = wiki.search(self.cfg.wiki_dir, question, chars=self.cfg.wiki_chars)
        except wiki.WikiUnavailable as exc:
            return llm.Reply(text=f"Wikipedia isn't set up on this Pi: {exc}", label="wiki")
        if not articles:
            return llm.Reply(text=self.voice.say("no_wiki_hit"), label="wiki")
        reply = self.chat(
            self.cfg.host,
            self.cfg.default_model,
            [{"role": "user", "content": wiki.answer_request(question, articles)}],
            options={
                "num_ctx": self.cfg.num_ctx,
                "temperature": self.cfg.temperature,
                "num_predict": self.cfg.answer_tokens,
            },
            keep_alive=self.cfg.keep_alive,
            timeout=self.cfg.timeout_seconds,
            on_token=on_token,
        )
        reply.text = _SOURCE_LINES.sub("", reply.text).strip()
        reply.label = "wiki"
        reply.sources = [a.path for a in articles]
        return reply

    def _direct(self, model, body, keep_alive, think=None, on_token=None) -> llm.Reply:
        """Straight to a model: no rulebook, no brain, nothing saved."""
        options = {"num_ctx": self.cfg.num_ctx, "temperature": self.cfg.temperature}
        if think is None:
            options["num_predict"] = self.cfg.max_reply_tokens
        reply = self.chat(
            self.cfg.host,
            model,
            [{"role": "user", "content": body}],
            options=options,
            keep_alive=keep_alive,
            think=think,
            timeout=self.cfg.timeout_seconds,
            on_token=on_token,
        )
        reply.label = "think" if think else "raw"
        return reply

    # --- actions, all through the guard -----------------------------------

    def _save(self, text: str, *, kind: str, due: Optional[date] = None, at=None) -> llm.Reply:
        if self.state.paused:
            return llm.Reply(text=self.voice.say("paused"), label=kind)
        try:
            _path, line = actions.save_capture_line(self.guard, text, self.now(), kind=kind, due=due, at=at)
        except GuardError as exc:
            return llm.Reply(text=f"Not saved. {exc}", label="error")
        if kind == "capture" and self.cfg.promise_setup.strip().lower() != "off":
            offers.enqueue(self.state, text, self.now())  # read later; the offer comes from the outbox
        synced = self._sync_queue(f"{self.cfg.name}: queue +1 ({kind})")
        waiting = actions.pending_count(self.guard)
        if kind == "reminder":
            # A bare day or time sent next moves this one (queue_edits.follow_up).
            self.state.set(last_reminder={"line": line, "at": self.now().strftime("%Y-%m-%d %H:%M")})
            head = (
                self.voice.say("reminder_dated", date=say_due(due, at)) if due
                else f"{self.voice.say('reminder_undated')} {self.voice.say('undated_hint')}"
            )
        elif kind == "private":
            head = self.voice.say("private")
        else:
            head = self.voice.say("captured")
        return llm.Reply(text=f"{head} {waiting} waiting.{synced}", label=kind)

    def _queue(self, text: str) -> llm.Reply:
        if self.state.paused:
            return llm.Reply(text=self.voice.say("paused"), label="queue")
        try:
            actions.queue_task(self.guard, text, self.now())
        except GuardError as exc:
            return llm.Reply(text=f"Not queued. {exc}", label="error")
        synced = self._sync_queue(f"{self.cfg.name}: queue +1 (task)")
        waiting = actions.pending_count(self.guard)
        return llm.Reply(text=f"{self.voice.say('queued')} {waiting} waiting.{synced}", label="queue")

    def _sync_queue(self, message: str) -> str:
        """Commit the queue and push it. Returns a note to add to the reply, or ''."""
        try:
            self.guard.commit_requests(message)
        except GuardError as exc:
            self.state.set(last_sync_ok=False, last_sync_note=str(exc))
            return f" Not committed: {exc}"
        if not self.cfg.push:
            return ""
        try:
            self.guard.push()
        except GuardError as exc:
            self.state.set(last_sync_ok=False, last_sync_note=str(exc))
            return " Saved on the Pi; not yet pushed to GitHub."
        self.state.set(last_sync_ok=True, last_sync=self.now().strftime("%Y-%m-%d %H:%M"), last_sync_note="")
        return ""

    def _sync_with_main(self) -> llm.Reply:
        if self.state.paused:
            return llm.Reply(text=self.voice.say("paused"), label="sync")
        try:
            self.guard.commit_requests(f"{self.cfg.name}: queue sync")
            merged_queue = self.guard.merge_main()
            if self.cfg.push:
                self.guard.push()
        except GuardError as exc:
            self.state.set(last_sync_ok=False, last_sync_note=str(exc))
            return llm.Reply(text=f"Sync failed. {exc}", label="error")
        self._system = None  # the rulebook may have changed
        self.state.set(last_sync_ok=True, last_sync=self.now().strftime("%Y-%m-%d %H:%M"), last_sync_note="")
        note = " The queue had changed on both sides; merged line by line." if merged_queue else ""
        return llm.Reply(text=f"Synced with main.{note}", label="sync")

    def _open_list(self) -> llm.Reply:
        lines = checklist.open_lines(self.guard.root())
        if not lines:
            return llm.Reply(text=self.voice.say("nothing_open"), label="open")
        checklist.remember(self.state, lines, self.now())
        text = checklist.render(self.guard.root(), lines, self.now().date())
        return llm.Reply(text=f"{text}\n\n{self.voice.say('open_tail')}", label="open")

    def _mark_done(self, which) -> llm.Reply:
        if self.state.paused:
            return llm.Reply(text=self.voice.say("paused"), label="done")
        try:
            done, problems = checklist.mark_done(self.guard, self.state, which, self.now().date(), self.voice,
                                                 now=self.now())
        except GuardError as exc:
            return llm.Reply(text=f"Nothing ticked. {exc}", label="error")
        parts = []
        if done:
            synced = self._sync_queue(f"{self.cfg.name}: ticked {len(done)} the founder marked done")
            parts.append(self.voice.say("ticked_head") + "\n" + "\n".join(f"- {text}" for text in done) + synced)
        parts += problems
        parts.append(f"{actions.pending_count(self.guard)} waiting.")
        return llm.Reply(text="\n".join(parts), label="done")

    def _sher(self, about: str) -> llm.Reply:
        """A couplet, word for word from the diwan.

        Since 2026-11-22 the model may read the request (poet, themes, Roman
        Urdu words); code then searches the diwan. A request already in the
        diwan's own words, or naming only a poet, needs no model. A poet not
        in the diwan is named, never swapped for another.
        """
        corpus = poetry.load(self.cfg.poetry_file)
        if not corpus:
            return llm.Reply(text=self.voice.say("no_diwan"), label="sher")
        if not about:
            return llm.Reply(text=poetry.pick(corpus, self.state, self.now().date()).text(), label="sher")
        poet, outside = poetry.find_poet(about)
        if outside:
            return self._not_in_diwan(outside)
        words = poetry.request_words(about, poetry.POET_NAMES.get(poet, ()))
        themes, stats = [], {}
        if words and not poetry.in_vocabulary(corpus, words):
            asked = self._read_sher_request(about)
            stats = asked.get("stats", {})
            if asked.get("poet") and not poet:
                poet, outside = poetry.find_poet(asked["poet"])
                if not poet:
                    return self._not_in_diwan(asked["poet"].strip())
            themes = asked.get("themes", [])
            words = words + [w for w in asked.get("words", []) if isinstance(w, str)]
            words = [w for w in words if w not in poetry.POET_NAMES.get(poet, ())]
        pool = [s for s in corpus if s.poet == poet] if poet else corpus
        search_words = poetry.theme_words(themes + words) + words
        among = poetry.search(pool, " ".join(search_words)) if search_words else pool
        if not among:
            key = "no_sher_by" if poet else "no_sher"
            return llm.Reply(text=self.voice.say(key, poet=poet), label="sher", stats=stats)
        sher = poetry.pick(corpus, self.state, self.now().date(), among=among)
        return llm.Reply(text=sher.text(), label="sher", stats=stats)

    def _not_in_diwan(self, name: str) -> llm.Reply:
        poets = ", ".join(list(poetry.POET_NAMES)[:-1]) + " and " + list(poetry.POET_NAMES)[-1]
        return llm.Reply(text=self.voice.say("not_in_diwan", poet=name, poets=poets), label="sher")

    def _read_sher_request(self, about: str) -> dict:
        """{"poet", "themes", "words", "stats"} from the model, or {} if it can't be reached or read."""
        try:
            reply = self.chat(
                self.cfg.host,
                self.cfg.default_model,
                [{"role": "user", "content": SHER_REQUEST.format(request=about)}],
                options={"num_ctx": self.cfg.num_ctx, "temperature": 0, "num_predict": 120},
                output_schema=SHER_SCHEMA,
                keep_alive=self.cfg.keep_alive,
                timeout=self.cfg.timeout_seconds,
            )
            parsed = json.loads(reply.text)
        except (llm.ModelError, ValueError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {
            "poet": parsed.get("poet") if isinstance(parsed.get("poet"), str) else "",
            "themes": [t for t in parsed.get("themes", []) if isinstance(t, str)][:3],
            "words": [w for w in parsed.get("words", []) if isinstance(w, str)][:6],
            "stats": reply.stats,
        }

    @property
    def outbox(self) -> Outbox:
        return Outbox(self.cfg.state_dir / "outbox")

    def _read_outbox(self) -> llm.Reply:
        messages = self.outbox.take()
        if not messages:
            return llm.Reply(text="Outbox empty.", label="outbox")
        return llm.Reply(text="\n\n---\n\n".join(messages), label="outbox")

    def _status(self) -> llm.Reply:
        lines = [f"{actions.pending_count(self.guard)} waiting in the queue."]
        unread = len(self.outbox.unread())
        if unread:
            lines.append(f"{unread} unread in the outbox. Send outbox to read.")
        try:
            lines.append(f"Branch: {self.guard.branch()}.")
        except GuardError as exc:
            lines.append(f"Brain clone problem: {exc}")
        last = self.state.get("last_sync")
        lines.append(f"Last push: {last}." if last else "Last push: none yet.")
        if self.state.get("last_sync_ok") is False:
            lines.append(f"Last sync problem: {self.state.get('last_sync_note')}")
        lines.append("Paused." if self.state.paused else "Running.")
        lines.append(f"Model: {self.cfg.default_model}.")
        return llm.Reply(text="\n".join(lines), label="status")
