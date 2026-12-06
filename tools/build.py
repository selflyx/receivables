"""Build the browser bundle (docs/app/receivables.zip) and the uploadable skill (dist/receivables-skill.zip).

Run from the repository root:  python tools/build.py
Both archives are deterministic, so tests can check that the committed browser bundle matches the source.
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_BUNDLE = ROOT / "docs" / "app" / "receivables.zip"
SKILL_BUNDLE = ROOT / "dist" / "receivables-skill.zip"
SKIP_PARTS = {"__pycache__", "state", "reports"}


def _files(base: Path, patterns: tuple[str, ...]) -> list[Path]:
    found = set()
    for pattern in patterns:
        for path in base.glob(pattern):
            if path.is_file() and not SKIP_PARTS & set(path.relative_to(ROOT).parts) and path.name != "desktop.ini":
                found.add(path)
    return sorted(found)


def _package() -> list[Path]:
    return _files(ROOT / "receivables", ("*.py", "templates/*"))


def web_entries() -> list[tuple[str, bytes]]:
    entries = [(p.relative_to(ROOT).as_posix(), p.read_bytes()) for p in _package()]
    samples = _files(ROOT / "samples" / "clients", ("*/*.csv", "*/*.toml", "*/*.json"))
    entries += [(p.relative_to(ROOT).as_posix(), p.read_bytes()) for p in samples]
    return entries


def skill_entries() -> list[tuple[str, bytes]]:
    skill = ROOT / "skills" / "receivables"
    entries = [("receivables/" + p.relative_to(skill).as_posix(), p.read_bytes())
               for p in _files(skill, ("SKILL.md", "references/*.md", "scripts/*.py"))]
    entries += [("receivables/scripts/" + p.relative_to(ROOT).as_posix(), p.read_bytes()) for p in _package()]
    entries += [("receivables/" + name, (ROOT / name).read_bytes()) for name in ("LICENSE", "NOTICE")]
    entries += [("receivables/LICENSES/" + p.name, p.read_bytes()) for p in _files(ROOT / "LICENSES", ("*.txt",))]
    return entries


def archive_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data.replace(b"\r\n", b"\n"))
    return buffer.getvalue()


def main() -> int:
    for path, entries in ((WEB_BUNDLE, web_entries()), (SKILL_BUNDLE, skill_entries())):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(archive_bytes(entries))
        print(f"{path.relative_to(ROOT)}  {len(entries)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
