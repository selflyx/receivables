# Working on Receivables

- Run `python -m unittest discover tests` from this directory. CSV and JSON tests need no dependencies. Keep optional workbook imports inside workbook paths.
- Use `Decimal` for monetary values and separate totals by currency. Preserve file and row evidence in calculation results.
- Keep report assets bundled and offline. Escape user-controlled HTML, Markdown and CSV text. Retain a stable path suffix for distinct names.
- Treat notices, scopes, and approval evidence as part of the product. The application records drafts and decisions locally. It never delivers messages or writes to an accounting system.
- Use fictional examples only. Document a new data assumption in `docs/how-it-works.md`.
- Skills live in `skills/<name>/` with a `SKILL.md` and the shared launcher `scripts/rcv.py` (identical in every skill; a test checks it). The launcher finds the `receivables` package at the repository root or bundled beside it.
- `python tools/build.py` writes one uploadable zip per skill to `dist/` (release assets, not committed).
