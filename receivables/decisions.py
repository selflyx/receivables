"""Per-client review decisions with a verifiable SHA-256 chain."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from .state import atomic_write

GENESIS = "0" * 64
STATUSES = {"approve": "approved", "reject": "rejected"}
HASH = re.compile(r"[0-9a-f]{64}")
FIELDS = {"timestamp", "draft_id", "action", "reviewer", "note", "previous_sha256", "sha256"}


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(path: Path) -> tuple[list[dict], str, str]:
    if not path.exists():
        return [], GENESIS, ""
    raw = path.read_bytes().decode("utf-8")
    if raw and not raw.endswith("\n"):
        raise ValueError(f"{path}: incomplete log line")
    previous_hash = GENESIS
    records = []
    seen = set()
    for line_no, line in enumerate(raw.split("\n")[:-1], 1):
        try:
            record = json.loads(line)
            if not isinstance(record, dict) or set(record) != FIELDS:
                raise ValueError("invalid fields")
            if not all(isinstance(field, str) for field in record.values()):
                raise ValueError("invalid field types")
            if record["action"] not in STATUSES or not record["reviewer"].strip() or not record["draft_id"]:
                raise ValueError("invalid decision")
            if record["action"] == "reject" and not record["note"].strip():
                raise ValueError("missing rejection note")
            timestamp = datetime.fromisoformat(record["timestamp"])
            if timestamp.tzinfo != timezone.utc:
                raise ValueError("invalid UTC timestamp")
            if record["draft_id"] in seen:
                raise ValueError("repeated decision for the same draft")
            if record["previous_sha256"] != previous_hash:
                raise ValueError("previous-line SHA-256 differs")
            payload = {key: value for key, value in record.items() if key != "sha256"}
            if not HASH.fullmatch(record["sha256"]) or _digest(_canonical(payload)) != record["sha256"]:
                raise ValueError("decision SHA-256 differs")
            if _canonical(record) != line:
                raise ValueError("line differs from canonical encoding")
        except (ValueError, TypeError) as error:
            raise ValueError(f"{path}:{line_no}: {error}") from error
        previous_hash = _digest(line)
        seen.add(record["draft_id"])
        records.append(record)
    return records, previous_hash, raw


def verify_log(path: Path) -> dict:
    try:
        records, head, _ = _load(path)
        return {"ok": True, "entries": len(records), "head": head, "file": str(path)}
    except (OSError, ValueError) as error:
        return {"ok": False, "entries": None, "head": None, "file": str(path), "error": str(error)}


def apply_review(path: Path, drafts: list[dict]) -> list[dict]:
    records, _, _ = _load(path)
    by_id = {record["draft_id"]: record for record in records}
    output = []
    for draft in drafts:
        item = {**draft, "status": "draft"}
        decision = by_id.get(draft["id"])
        if decision:
            item.update(status=STATUSES[decision["action"]], reviewer=decision["reviewer"],
                        note=decision["note"], decided_at=decision["timestamp"])
        output.append(item)
    return output


def record_decision(path: Path, drafts: list[dict], draft_id: str, action: str,
                    reviewer: str, note: str = "") -> dict:
    if action not in STATUSES:
        raise ValueError("Decision must be approve or reject")
    name, note = reviewer.strip(), note.strip()
    if not name or (action == "reject" and not note):
        raise ValueError("A reviewer name is required and rejection needs a note")
    if any(ord(char) < 32 for char in name):
        raise ValueError("Reviewer name must be one line")
    if not any(draft.get("id") == draft_id for draft in drafts):
        raise ValueError(f"Draft {draft_id!r} is not in this client's latest draft register")
    records, previous_hash, raw = _load(path)
    if any(record["draft_id"] == draft_id for record in records):
        raise ValueError(f"Draft {draft_id!r} already has a decision")
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "draft_id": draft_id, "action": action, "reviewer": name, "note": note,
        "previous_sha256": previous_hash,
    }
    record = {**payload, "sha256": _digest(_canonical(payload))}
    atomic_write(path, raw + _canonical(record) + "\n")
    return {**record, "status": STATUSES[action]}
