"""Messages the agent sends unprompted: briefs, nudges, skill results.

Kept on the Pi, never in the brain or on GitHub. Until a messenger exists the
founder reads them with the `outbox` command; a messenger bridge will send
from the same folder. Unread messages sit in new/, read ones move to read/.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path


class Outbox:
    def __init__(self, folder: Path):
        folder = Path(folder).expanduser()
        self.new = folder / "new"
        self.done = folder / "read"

    def put(self, source: str, text: str, now: datetime) -> Path:
        self.new.mkdir(parents=True, exist_ok=True)
        base = f"{now:%Y-%m-%d-%H%M}-{source}"
        for attempt in range(1, 100):
            path = self.new / (f"{base}.md" if attempt == 1 else f"{base}-{attempt}.md")
            try:
                with open(path, "x", encoding="utf-8") as handle:
                    handle.write(text.rstrip() + "\n")
                return path
            except FileExistsError:
                continue
        raise OSError("too many outbox messages in the same minute")

    def unread(self) -> list:
        return sorted(self.new.glob("*.md")) if self.new.is_dir() else []

    def listing(self) -> list:
        """[(name, text)] of unread messages, oldest first, left unread."""
        return [(path.name, path.read_text(encoding="utf-8").rstrip()) for path in self.unread()]

    def mark_read(self, names) -> int:
        """Mark the named unread messages read. Unknown names are ignored."""
        self.done.mkdir(parents=True, exist_ok=True)
        moved = 0
        for name in names:
            path = self.new / str(name)
            if path.parent == self.new and path.name == str(name) and path.is_file():
                path.replace(self.done / path.name)
                moved += 1
        return moved

    def take(self) -> list:
        """Return the unread messages, oldest first, and mark them read."""
        self.done.mkdir(parents=True, exist_ok=True)
        taken = []
        for path in self.unread():
            taken.append(path.read_text(encoding="utf-8").rstrip())
            path.replace(self.done / path.name)
        return taken
