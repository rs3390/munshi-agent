"""Small facts the agent keeps between runs: paused or not, last sync."""

from __future__ import annotations

import json
from pathlib import Path


class State:
    def __init__(self, folder: Path):
        self.path = Path(folder).expanduser() / "state.json"

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        temp.replace(self.path)

    def get(self, key: str, default=None):
        return self._read().get(key, default)

    def set(self, **values) -> None:
        data = self._read()
        data.update(values)
        self._write(data)

    @property
    def paused(self) -> bool:
        return bool(self.get("paused", False))
