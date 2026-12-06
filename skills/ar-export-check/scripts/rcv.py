"""Run the receivables package from this skill folder."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Bundled copy (uploaded skill) first, then the repository root (plugin or clone).
for candidate in (HERE, HERE.parents[2]):
    if (candidate / "receivables" / "__init__.py").is_file():
        sys.path.insert(0, str(candidate))
        break

from receivables.cli import main  # noqa: E402

raise SystemExit(main())
