"""Session persistence: one JSON file per session, atomic UTF-8 writes, validated IDs."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .engine.schemas import Session

_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def valid_id(session_id: str) -> bool:
    return bool(_ID.match(session_id or ""))


class SessionStore:
    def __init__(self, base_dir: Path):
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)

    def path(self, session_id: str) -> Path:
        if not valid_id(session_id):
            raise ValueError("invalid session id")
        return self.base / f"{session_id}.json"

    def calls_path(self, session_id: str) -> Path:
        return self.path(session_id).with_suffix(".calls.jsonl")

    def save(self, s: Session) -> None:
        path = self.path(s.id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(s.model_dump_json(indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def load(self, session_id: str) -> Session | None:
        try:
            path = self.path(session_id)
        except ValueError:
            return None
        if not path.is_file():
            return None
        return Session.model_validate_json(path.read_text(encoding="utf-8"))

    def list(self) -> list[dict[str, Any]]:
        out = []
        for path in self.base.glob("*.json"):
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            # The verdict on the author's own idea. Older files do not store it: there, the last one given on v1.
            on_v1 = (r["synthesis"] for r in reversed(d.get("rounds", [])) if r.get("synthesis") and r.get("proposal_version") == 1)
            verdict = d.get("idea_verdict") or next(on_v1, None) or {}
            out.append({
                "id": d["id"], "title": d.get("title", ""), "created_at": d.get("created_at", ""),
                "updated_at": d.get("updated_at", ""), "state": d.get("state"), "rounds": len(d.get("rounds", [])),
                "config_id": d.get("config_id"), "mode": d.get("mode"), "calls_used": d.get("calls_used", 0),
                "verdict": verdict.get("verdict"), "mock": d.get("mock", False),
            })
        return sorted(out, key=lambda x: x["created_at"], reverse=True)

    def calls(self, session_id: str) -> list[dict[str, Any]]:
        path = self.calls_path(session_id)
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def append_call(self, session_id: str, record_json: str) -> None:
        with open(self.calls_path(session_id), "a", encoding="utf-8") as f:
            f.write(record_json + "\n")
