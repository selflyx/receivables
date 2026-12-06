"""Build one uploadable zip per skill (dist/<skill>.zip) for Claude.ai.

Run from the repository root:  python tools/build.py
Each zip holds the skill folder plus a copy of the receivables package and licences, so it runs on its own.
The zips are deterministic and are release assets, not committed.
"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SKIP_PARTS = {"__pycache__", "state", "reports"}


def _files(base: Path, patterns: tuple[str, ...]) -> list[Path]:
    found = set()
    for pattern in patterns:
        for path in base.glob(pattern):
            if path.is_file() and not SKIP_PARTS & set(path.relative_to(ROOT).parts) and path.name != "desktop.ini":
                found.add(path)
    return sorted(found)


def skill_names() -> list[str]:
    return sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md"))


def skill_entries(name: str) -> list[tuple[str, bytes]]:
    skill = ROOT / "skills" / name
    entries = [(f"{name}/" + p.relative_to(skill).as_posix(), p.read_bytes())
               for p in _files(skill, ("SKILL.md", "references/*.md", "scripts/*.py"))]
    package = _files(ROOT / "receivables", ("*.py", "templates/*"))
    entries += [(f"{name}/scripts/" + p.relative_to(ROOT).as_posix(), p.read_bytes()) for p in package]
    entries += [(f"{name}/" + doc, (ROOT / doc).read_bytes()) for doc in ("LICENSE", "NOTICE")]
    entries += [(f"{name}/LICENSES/" + p.name, p.read_bytes()) for p in _files(ROOT / "LICENSES", ("*.txt",))]
    return entries


def archive_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data.replace(b"\r\n", b"\n"))
    return buffer.getvalue()


def main() -> int:
    DIST.mkdir(exist_ok=True)
    for old in DIST.glob("*.zip"):
        old.unlink()
    for name in skill_names():
        entries = skill_entries(name)
        (DIST / f"{name}.zip").write_bytes(archive_bytes(entries))
        print(f"dist/{name}.zip  {len(entries)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
