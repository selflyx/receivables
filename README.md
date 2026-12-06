# Receivables

Your weekly receivables in one step: what changed since last week, who to call first, and checks that prove every number.

![Sample data. The Receivables overview shows each client's overdue amounts, what changed and check status.](docs/screenshot.png)

For fractional CFOs reviewing several clients and finance teams reviewing one company. It reads the open-invoice export you already get from QuickBooks Online or Xero. Every figure traces to a row in that file. Nothing is sent anywhere.

## Four ways to use it

| | Best for | What you need |
| --- | --- | --- |
| [In your browser](#1-in-your-browser) | Trying it in two minutes | A browser |
| [In Claude](#2-in-claude) | Asking questions about your receivables | A Claude account |
| [In Claude Code or Codex](#3-in-claude-code-or-codex) | A folder per client, run by your assistant | Claude Code or Codex |
| [From a folder, every week](#use-it-every-week) | Repeatable weekly review with saved history | Python 3.10+ |

### 1. In your browser

Open **[selflyx.github.io/receivables](https://selflyx.github.io/receivables/)**. Drop this week's export, and last week's if you have it. The report appears on the page and you can download it.

It runs entirely in your browser. Your files are never uploaded. Use **Try with sample data** to see a full report first.

### 2. In Claude

1. Download `receivables-skill.zip` from the [latest release](https://github.com/selflyx/receivables/releases/latest).
2. In Claude, open **Settings → Capabilities → Skills** and upload the zip. Code execution must be on.
3. Start a chat, attach this week's export and last week's, and ask: *"What changed in our receivables this week, and who should we call first?"*

Claude runs the package on your files, answers from its numbers, and gives you the report as a file. It keeps chase drafts as drafts. Confirm that your Claude workspace is approved for client financial data before you share it.

### 3. In Claude Code or Codex

Claude Code:

```
/plugin marketplace add selflyx/receivables
/plugin install receivables@selflyx
```

Codex, or Claude Code without the plugin: copy `skills/receivables` into `.agents/skills/` (Codex) or `.claude/skills/` (Claude Code) and keep this repository next to it. Then ask, *"Run this week's receivables for the clients folder."*

## Use it every week

Keep one folder per company. Save each week's export with its date as the file name.

```
clients/
  harbor-dental/
    2026-11-24.csv
    2026-12-01.csv
  northwind-supply/
    2026-12-01.csv
```

Run one command. It compares each company with its last run, writes one dashboard for all of them, and saves the state for next week.

```sh
python -m receivables weekly --clients clients --out reports --open
```

To try it on the samples, replay both weeks:

```sh
python -m receivables weekly --clients samples/clients --out samples/reports --as-of 2026-11-24
python -m receivables weekly --clients samples/clients --out samples/reports --open
```

The fictional samples contain a duplicate row and a missing due date on purpose, so two checks fail and the command returns `1`. The report is still complete.

To compare two files for one company without a folder:

```sh
python -m receivables compare --previous last-week.csv --current this-week.csv --client "Harbor Dental" --out reports --open
```

### Approving drafts

Chase emails and late-fee proposals stay drafts until a named reviewer decides. Decisions go into a hash-chained log in the client folder.

```sh
python -m receivables approve --clients clients --client harbor-dental --draft DRAFT_ID --by "Alex Chen"
python -m receivables reject --clients clients --client harbor-dental --draft DRAFT_ID --by "Alex Chen" --note "Invoice is disputed"
python -m receivables verify-log --clients clients
```

Run `weekly` again to see the decision on the dashboard. Nothing is ever sent.

### Install

`python -m receivables` works from this folder with no install. To install the `receivables` command, run `python -m pip install .`. For Excel inputs or Excel companion reports, use `python -m pip install ".[xlsx]"`.

## What it reports

1. **What changed since last week:** new, newly overdue, moved to an older bucket, partly paid, paid, still open, and missing from the export (missing is never treated as paid).
2. **Call first:** a ranked list with the reason and score for each customer.
3. **Drafts waiting for approval:** chase emails in a tone that matches the age of the debt, and optional late-fee proposals.
4. **Checks:** pass or fail, with expected, actual and the source rows.
5. **Ageing and DSO** by currency, plus printable customer statements.
6. **Cash application** when you add a deposits file, and **AR to GL tie-out** when you add GL balances.

## What it checks

| Check | Evidence |
| --- | --- |
| `AR_TOTAL_TIES` | Open rows tie to the control total, by currency. |
| `NO_DUPLICATES` | Repeated customer and invoice keys are excluded and listed with source rows. |
| `DUE_DATES_PRESENT` | Open invoices with missing dates appear in the unknown bucket. |
| `CURRENCY_GROUPED` | Each currency has its own totals. Missing currency is flagged. |
| `GL_TIE_OUT` | Where provided, the AR control balance ties to ageing within 0.01 in each currency. |
| `DEPOSITS_APPLIED` | Where provided, each deposit is allocated or its remainder sits in the open queue. |

## Files

- **Invoice export:** customer, invoice number and open balance or invoice total. Add due date, issue date, currency, status and paid date when you have them. Column names from QuickBooks Online and Xero are recognised. See [Exporting receivables](CONNECTORS.md).
- **`client.toml` (optional):** `display_name = "Harbor Dental"`, `currency = "USD"`, `reviewer = "Alex Chen"`.
- **`promises.json` (optional):** payment promises, used in call ranking.
- **`deposits-YYYY-MM-DD.csv` (optional):** `date,payer,amount,reference`.
- **`gl-ar-YYYY-MM-DD.csv` (optional):** `account,balance` for the AR control accounts.

The rules behind each change type and total are in [How it works](docs/how-it-works.md). Single-company commands (`aging`, `dso`, `priority`, `briefs`, `statement`, `latefee`, `exceptions`) are listed with `python -m receivables --help`.

## Your data stays with you

The package reads local files and writes local reports. It has no network code, sends no email and posts nothing to your ledger. The browser version runs the same code inside your browser. The hash-chained decision log detects edits to recorded decisions. It is not an identity system.

Run the tests with `python -m unittest discover tests`.

---

Built by [Selflyx](https://selflyx.com), applied AI engineering for accounting and finance. Our engineers embed with finance teams, build systems around how the work runs, and keep them running.
