# Working on Receivables

- Run `python -m unittest discover tests` from this directory. CSV and JSON tests need no dependencies. Keep optional workbook imports inside workbook paths.
- Use `Decimal` for monetary values and separate totals by currency. Preserve file and row evidence in calculation results.
- Keep report assets bundled and offline. Escape user-controlled HTML, Markdown and CSV text. Retain a stable path suffix for distinct names.
- Treat notices, scopes, and approval evidence as part of the product. The application records drafts and decisions locally. It never delivers messages or writes to an accounting system.
- Use fictional examples only. Document a new data assumption in `docs/how-it-works.md`.
- After changing anything in `receivables/` or `samples/`, run `python tools/build.py` so the browser bundle in `docs/app/` matches. A test fails if it does not. `dist/receivables-skill.zip` is a release asset and is not committed.
