"""Client discovery and atomic local state."""
from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

EXPORT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\.(csv|json|xlsx)", re.IGNORECASE)
CONFIG_LINE = re.compile(r"""([a-z_]+)\s*=\s*("(?:[^"\\]|\\.)*"|'[^']*')\s*(?:#.*)?""")
SCHEMA = 1


@dataclass(frozen=True)
class Client:
    id: str
    name: str
    directory: Path
    currency: str | None = None
    reviewer: str | None = None


def json_value(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Unsupported JSON type: {type(value).__name__}")


def as_json(data, *, indent=None):
    return json.dumps(data, default=json_value, ensure_ascii=False, indent=indent, allow_nan=False)


def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".receivables-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _read_client_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    if tomllib is not None:
        with path.open("rb") as handle:
            value = tomllib.load(handle)
        return value.get("client", value)
    result = {}
    for num, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#") or line == "[client]":
            continue
        match = CONFIG_LINE.fullmatch(line)
        if not match:
            raise ValueError(f"{path}:{num}: Python 3.10 supports quoted client setting values only")
        key, value = match.groups()
        if key in result:
            raise ValueError(f"{path}:{num}: duplicate setting {key}")
        result[key] = json.loads(value) if value[0] == '"' else value[1:-1]
    return result


def client_at(directory: Path) -> Client:
    config = _read_client_toml(directory / "client.toml")
    if not isinstance(config, dict):
        raise ValueError(f"{directory / 'client.toml'}: expected client settings")
    default_name = directory.name.replace("-", " ").replace("_", " ")
    if default_name.islower():
        default_name = default_name.title()
    name = config.get("display_name", config.get("name", default_name))
    currency = config.get("currency")
    reviewer = config.get("reviewer")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{directory / 'client.toml'}: display_name must be nonblank text")
    if currency is not None:
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency):
            raise ValueError(f"{directory / 'client.toml'}: currency must be a three-letter code")
        currency = currency.upper()
    if reviewer is not None and (not isinstance(reviewer, str) or not reviewer.strip()):
        raise ValueError(f"{directory / 'client.toml'}: reviewer must be nonblank text")
    return Client(directory.name, name.strip(), directory, currency, reviewer.strip() if reviewer else None)


def clients_in(root: Path) -> list[Client]:
    if not root.is_dir():
        raise ValueError(f"Clients directory does not exist: {root}")
    clients = [
        client_at(folder)
        for folder in sorted(root.iterdir(), key=lambda path: (path.name.casefold(), path.name))
        if folder.is_dir() and not folder.is_symlink()
        and not folder.name.startswith(".") and folder.name.casefold() != "state"
    ]
    if len({client.id.casefold() for client in clients}) != len(clients):
        raise ValueError("Client directory names differ only in letter case")
    return clients


def get_client(root: Path, name: str) -> Client:
    for client in clients_in(root):
        if client.id == name:
            return client
    raise ValueError(f"Client folder {name!r} was not found under {root}")


def exports(client: Client) -> list[tuple[date, Path]]:
    found = []
    for path in client.directory.iterdir():
        match = EXPORT_RE.fullmatch(path.name)
        if match and path.is_file() and not path.is_symlink():
            try:
                day = date.fromisoformat(match.group(1))
            except ValueError as error:
                raise ValueError(f"Invalid invoice export date: {path.name}") from error
            found.append((day, path))
    return sorted(found, key=lambda item: (item[0], item[1].name))


def choose_export(available: list[tuple[date, Path]], as_of: date) -> tuple[date, Path]:
    eligible = [entry for entry in available if entry[0] <= as_of]
    if not eligible:
        raise ValueError(f"No dated invoice export on or before {as_of}")
    newest = eligible[-1]
    if len(eligible) > 1 and eligible[-2][0] == newest[0]:
        raise ValueError(f"Several invoice exports share {newest[0]}; keep one per date")
    return newest


def companion(client: Client, stem: str, day: date) -> Path | None:
    paths = [
        client.directory / f"{stem}-{day.isoformat()}.{ext}"
        for ext in ("csv", "xlsx")
    ]
    found = [path for path in paths if path.is_file() and not path.is_symlink()]
    if len(found) > 1:
        raise ValueError(f"Several {stem} exports share {day}; keep one per date")
    return found[0] if found else None


def read_state(root: Path, client: Client) -> dict | None:
    path = root / "state" / f"{client.id}.json"
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema") != SCHEMA or value.get("client") != client.id:
        raise ValueError(f"Unrecognized state file: {path}")
    return value


def save_state(root: Path, client: Client, data: dict) -> None:
    value = {"schema": SCHEMA, "client": client.id, **data}
    atomic_write(root / "state" / f"{client.id}.json", as_json(value, indent=2) + "\n")


@contextmanager
def workspace_lock(root: Path):
    """Serialize report and decision updates within one clients directory."""
    if not root.is_dir():
        raise ValueError(f"Clients directory does not exist: {root}")
    directory = root / "state"
    directory.mkdir(exist_ok=True)
    lock = directory / ".receivables.lock"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise ValueError(
            f"Another receivables command holds {lock}. If an interrupted command left it "
            "behind, confirm that it has stopped before removing the empty lock directory."
        ) from error
    try:
        yield
    finally:
        lock.rmdir()
