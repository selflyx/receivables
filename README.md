# Selflyx Receivables

Your weekly receivables, in one command: what changed, who to call, and checks that prove the numbers.

![Sample data. The Receivables overview shows each client's overdue amounts and check status.](docs/screenshot.png)

For fractional CFOs reviewing several clients and finance teams reviewing one company. Use it from the command line or with a local assistant. Python 3.10 or newer is enough for CSV and JSON.

## Quick start

From the repository's parent directory:

```sh
cd receivables
python -m receivables weekly --clients samples/clients --out samples/reports --as-of 2026-11-24
python -m receivables weekly --clients samples/clients --out samples/reports
```

Open `samples/reports/2026-12-01/index.html`. The fictional example contains an intentional duplicate and a missing due date, so the second command writes the report and returns exit code `1`. Repeating that command with the same files reports no invoice changes and keeps the control failures visible. If you have already run the samples, use a fresh copy of the sample client folders to replay both weeks.

## Weekly use

1. Keep one folder per company under `clients/`. Save the invoice export as `YYYY-MM-DD.csv`. Use the export's effective date. The newest date across clients becomes the report date unless you pass `--as-of`. Each client uses its newest eligible file. Its export date appears in the report.
2. Run `python -m receivables weekly --clients clients --out reports`. Open `reports/<date>/index.html` by double-clicking, or add `--open`. Client pages, evidence, printable statements and draft files are local.
3. Review changes, then call priorities and drafts. Only a named reviewer can record an approval or rejection. Run weekly again to refresh the report after a decision.

```sh
python -m receivables approve --clients clients --client example-company --draft DRAFT_ID --by "Alex Chen"
python -m receivables reject --clients clients --client example-company --draft DRAFT_ID --by "Alex Chen" --note "Invoice is disputed"
python -m receivables verify-log --clients clients
```

The effective client ID is the folder name, not its display name. Omit `--clients` on a decision when the folder is `./clients`, or set `RECEIVABLES_CLIENTS`. `status --clients clients` gives one line per client. Every report and decision command accepts `--json`. An input error or failed check returns exit code `1`. Reports with failed checks still serve as review records.

### Files and currencies

- Invoice exports need customer, invoice number and open balance or a usable invoice total. Include the due date, issue date, currency, status and payment date when available. Keep invoice rows for the same company together. See [Connectors](CONNECTORS.md) for export options. CSV evidence uses the physical starting line of each record. JSON uses the position of the invoice in the decoded record sequence. XLSX uses the worksheet row.
- To supply missing currency or label the company, add `clients/<id>/client.toml` with quoted values such as `display_name = "Example Company"`, `currency = "USD"` and `reviewer = "Alex Chen"`. The reviewer setting identifies the expected reviewer. The actual decision still records the name supplied with `--by`.
- Include `promises.json` for broken-payment-promise ranking. Each object can specify `customer`, `due` (ISO date), `status` and optionally `currency`. Keep a separate data folder for each client.
- Optional files use the invoice export date. `deposits-YYYY-MM-DD.csv` has `date,payer,amount,reference`; `gl-ar-YYYY-MM-DD.csv` has `account,balance`. Add a `currency` column to disambiguate multi-currency data. The GL file must contain the AR control accounts only. Cash application produces allocations for review and leaves the invoice export and ledger balances intact.
- For XLSX inputs or optional companion XLSX reports, install the `xlsx` extra separately. Use `--xlsx` on weekly for companion workbook output. The default writes CSV. Once installed, either workflow runs offline.

### What changed

The first run labels open items `NEW`. Later runs compare the saved invoice population with the current export. A lower positive balance is `PARTLY_PAID`, which can also reflect a credit or adjustment. `PAID` requires a zero balance with explicit payment evidence. A missing invoice without that proof is `DISAPPEARED` and needs review. Status precedence and amount totals are in [How it works](docs/how-it-works.md).

Payments are not implied by an open-only export. Include paid rows, sales and history if you want stronger evidence for paid invoices, DSO and payment behaviour. Ageing uses the as-of date and the open balances actually supplied. It does not recreate historical balances from a newer export.

### Single-company commands

Each command accepts `--input FILE`, `--as-of YYYY-MM-DD` and `--json`. Start with `aging`, `dso`, `priority`, `briefs`, `statement`, `latefee` or `exceptions`. Run the command with `--help` for filters and output paths. For example:

```sh
python -m receivables aging --input clients/example-company/2026-12-01.csv --as-of 2026-12-01
python -m receivables latefee --input clients/example-company/2026-12-01.csv --as-of 2026-12-01 --rate 2 --per month --grace 7 --min 25
```

Late fees remain proposals. Use confirmed customer terms. Weekly runs omit fees by default. Enable them only with an explicit `--late-fee-rate` for workspaces that share that policy. To register standalone drafts for review, supply `--clients` and `--client` with the same inputs and date used in the latest weekly run.

To install the terminal command from this folder, use `python -m pip install .`. For optional workbooks use `python -m pip install ".[xlsx]"`. The direct `python -m receivables` form works from the package folder without installation.

## Use with Claude Code or Codex

Copy `skills/receivables` into `.claude/skills/` for Claude Code or `.agents/skills/` for Codex. Open the workspace in the host and ask, “What changed in receivables this week?” The skill uses numbers and evidence from the local JSON output. Run review decisions yourself. Before sharing financial records with any host model, confirm that the host and its data handling are authorised for those records.

## What it checks

| Check | Evidence |
| --- | --- |
| `AR_TOTAL_TIES` | Accepted open rows tie to the control total, by currency. |
| `NO_DUPLICATES` | Repeated customer and invoice keys are excluded and listed with source rows. |
| `DUE_DATES_PRESENT` | Open invoices with missing dates appear in the unknown bucket. |
| `CURRENCY_GROUPED` | Known currencies have separate totals. Unidentified currency is flagged. |
| `GL_TIE_OUT` | Where provided, the AR control balance ties to ageing within 0.01 in each currency. |
| `DEPOSITS_APPLIED` | Where provided, each deposit is allocated or its remainder sits in the open queue. |

## Your data stays on your machine

The package reads local files and writes local state, draft artifacts and reports. HTML uses no external assets. The package does not fetch ledgers, send email or post transactions. Record approvals and draft notes locally. A verified hash chain detects changes against the recorded chain. It is not an identity system or external immutable archive.

Run the checks on this package with `python -m unittest discover tests`.

Built by Selflyx, applied AI engineering for accounting and finance. [selflyx.com](https://selflyx.com)
