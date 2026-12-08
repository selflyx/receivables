# Receivables

**Weekly receivables skills for Claude. Every number ties to your export.**

Give Claude this week's open-invoice export from QuickBooks Online or Xero. It tells you what changed since last week, who to call first, drafts the chase emails, and shows the checks behind every figure. A script does the arithmetic, so the numbers do not depend on the model. Nothing is sent anywhere.

![Sample data. The weekly review shows overdue amounts, what changed and check status for each company.](docs/screenshot.png)

For controllers and finance teams reviewing one company, and fractional CFOs and firms reviewing several.

## Install

**Claude (claude.ai, desktop)**

1. Download `ar-weekly-review.zip` from the [latest release](https://github.com/selflyx/receivables/releases/latest). Add any other skill zip you want.
2. In Claude's settings, open **Skills** and upload the zip. Code execution must be on.

**Claude Code**

```
/plugin marketplace add selflyx/receivables
/plugin install receivables@selflyx
```

All eight skills install together.

**Any agent that reads skills**

```
npx skills add selflyx/receivables
```

## Say to Claude

Attach this week's export, and last week's if you have it:

> *"What changed in our receivables this week, and who should we call first?"*
>
> *"Draft the chase emails for everything over 30 days."*
>
> *"Here are this week's deposits. Which invoices do they pay?"*
>
> *"Does AR tie to the GL? Here is the trial balance line."*

Claude answers from the script's output and gives you the report, drafts and statements as files. Drafts stay drafts until a person sends them.

## The skills

| Skill | What it does |
| --- | --- |
| `ar-weekly-review` | What changed since last week, ageing, DSO, call list, chase drafts and checks in one report. Start here. |
| `ar-aging-and-dso` | Ageing buckets by currency, DSO, average days to pay. |
| `ar-call-priority` | Who to call first, with the reason and score, including broken payment promises. |
| `ar-chase-drafts` | One chase email draft per customer, tone set by the oldest debt. Late-fee proposals from your own policy. |
| `ar-customer-statements` | A printable statement of account per customer. |
| `ar-cash-application` | Matches deposits to invoices by reference, then amount. Anything unclear stays unapplied for review. |
| `ar-gl-tie-out` | Ties the AR control account to the ageing, per currency, to the cent. |
| `ar-export-check` | Duplicates, missing due dates, credits and totals that do not tie, before anyone relies on the export. |

## What it checks

| Check | Evidence |
| --- | --- |
| `AR_TOTAL_TIES` | Open rows tie to the control total, by currency. |
| `NO_DUPLICATES` | Repeated customer and invoice keys are excluded and listed with source rows. |
| `DUE_DATES_PRESENT` | Open invoices with missing dates appear in the unknown bucket. |
| `CURRENCY_GROUPED` | Each currency has its own totals. Missing currency is flagged. |
| `GL_TIE_OUT` | Where provided, the AR control balance ties to ageing within 0.01 in each currency. |
| `DEPOSITS_APPLIED` | Where provided, each deposit is allocated or its remainder sits in the open queue. |

A missing invoice is never treated as paid. It is reported as missing from the export, for review.

## Files

- **Invoice export:** customer, invoice number and open balance or invoice total. Add due date, issue date, currency, status and paid date when you have them. QuickBooks Online and Xero column names are recognised. See [Exporting receivables](CONNECTORS.md).
- **Deposits (optional):** `date,payer,amount,reference`.
- **GL AR balances (optional):** `account,balance` for the AR control accounts.

Try it on the fictional companies in [`samples/clients`](samples/clients). Northwind Supply has a duplicate row and a missing due date on purpose, so two checks fail.

## Every week, from a folder

Keep one folder per company and save each week's export as `YYYY-MM-DD.csv`. One command compares every company with its last run, writes one report and saves the state for next week. Python 3.10+, no install.

```sh
python -m receivables weekly --clients clients --out reports --open
```

Chase drafts and late-fee proposals stay drafts until a named reviewer runs `approve` or `reject`. Decisions go into a hash-chained log in the client folder. `python -m receivables --help` lists every command. The rules behind each figure are in [How it works](docs/how-it-works.md).

## Review a skill

If you run receivables for a living, read a skill and tell us what is wrong with it. Open an [issue](https://github.com/selflyx/receivables/issues). Practitioners who review a skill are named here with their permission.

## Your data stays with you

The scripts read local files and write local reports. They have no network code, send no email and post nothing to your ledger. In Claude, files stay in Claude's sandbox. Confirm that your workspace is approved for client financial data before you use it.

Run the tests with `python -m unittest discover tests`.

---

Built by [Selflyx](https://selflyx.com), applied AI engineering for accounting and finance. Our engineers embed with finance teams, build systems around how the work runs, and keep them running.
