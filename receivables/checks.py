"""Financial checks and evidence exports for a normalized ledger snapshot."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from .money import UNKNOWN, ZERO, currency_code, row_evidence, safe_csv_cell


@dataclass(frozen=True)
class CheckResult:
    id: str
    ok: bool
    expected: object
    actual: object
    difference: object
    evidence: list[str]
    detail: str
    tolerance: Decimal = ZERO

    def to_dict(self):
        return {
            "id": self.id,
            "ok": self.ok,
            "expected": self.expected,
            "actual": self.actual,
            "difference": self.difference,
            "evidence": self.evidence,
            "detail": self.detail,
            "tolerance": self.tolerance,
        }


def ledger_totals(snap):
    """Recompute balances from accepted open invoice rows for each currency."""
    totals = defaultdict(lambda: ZERO)
    evidence = defaultdict(list)
    for invoice in snap["invoices"]:
        amount = invoice["amount_due"]
        if amount:
            currency = currency_code(invoice.get("currency"))
            if currency != UNKNOWN:
                totals[currency] += amount
            evidence[currency].extend(invoice.get("evidence", []))
    return dict(totals), {key: list(dict.fromkeys(rows)) for key, rows in evidence.items()}


def _table_rows(path, numbered_rows, required):
    numbered_rows = iter(numbered_rows)
    nonempty = ((line, cells) for line, cells in numbered_rows if any(c not in ("", None) for c in cells))
    header = next(nonempty, None)
    if header is None:
        raise ValueError(f"{path}: no header row")
    line, cells = header
    names = [str(value or "").strip().casefold() for value in cells]
    while names and not names[-1]:
        names.pop()
    missing = set(required) - set(names)
    if (not names or "" in names or len(set(names)) != len(names) or missing):
        detail = "missing " + ", ".join(sorted(missing)) if missing else "blank or repeated column names"
        raise ValueError(f"{path}:{line}: invalid headers ({detail})")
    output = []
    for line, cells in nonempty:
        if any(value not in ("", None) for value in cells[len(names):]):
            raise ValueError(f"{path}:{line}: more values than header columns")
        fields = dict.fromkeys(names)
        fields.update(zip(names, cells))
        output.append((fields, f"{path}:{line}"))
    return output


def _csv_rows(reader):
    while True:
        start = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            return
        yield start, cells


def read_table(source, required):
    """Read CSV or an optional workbook, retaining the starting row number."""
    path = Path(source)
    if path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ValueError("Excel input requires the optional [xlsx] extra") from exc
        try:
            workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        except OSError:
            raise
        except Exception as exc:
            raise ValueError(f"{path}: could not read workbook ({exc})") from exc
        try:
            return _table_rows(path, enumerate(workbook.active.values, 1), required)
        finally:
            workbook.close()
    if path.suffix.lower() != ".csv":
        raise ValueError(f"{path}: expected a CSV or XLSX file")
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return _table_rows(path, _csv_rows(csv.reader(handle, strict=True)), required)
    except (csv.Error, UnicodeError) as exc:
        raise ValueError(f"{path}: invalid UTF-8 CSV ({exc})") from exc


def write_table(source, headers, rows: Iterable):
    """Keep spreadsheet cells literal and monetary precision intact."""
    path = Path(source)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import Workbook
            from openpyxl.cell import WriteOnlyCell
        except ImportError as exc:
            raise ValueError("Excel output requires the optional [xlsx] extra") from exc
        workbook = Workbook(write_only=True)
        worksheet = workbook.create_sheet("Receivables")

        def append(values):
            cells = []
            for value in values:
                cell = WriteOnlyCell(worksheet, value="" if value is None else str(value))
                cell.data_type = "s"
                cells.append(cell)
            worksheet.append(cells)

        append(headers)
        for values in rows:
            append(values)
        workbook.save(path)
        return path
    if path.suffix.lower() != ".csv":
        raise ValueError(f"{path}: expected a CSV or XLSX file")
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for values in rows:
            writer.writerow([safe_csv_cell(value) if value is not None else "" for value in values])
    return path


def build_exception_list(records):
    """Keep each supporting row and impose a stable order for review."""
    return sorted(
        records,
        key=lambda item: (
            str(item.get("code") or ""), str(item.get("customer") or "").casefold(),
            str(item.get("invoice") or ""), tuple(item.get("evidence", [])),
        ),
    )


def write_exceptions(path, exceptions):
    columns = ("code", "customer", "invoice", "detail", "evidence")
    rows = (
        [item.get(column) if column != "evidence" else "; ".join(item.get(column, []))
         for column in columns]
        for item in build_exception_list(exceptions)
    )
    return write_table(path, columns, rows)


def _cash_control(cash):
    expected = defaultdict(lambda: ZERO)
    actual = defaultdict(lambda: ZERO)
    queued = defaultdict(lambda: ZERO)
    evidence_rows = [
        row for deposit in cash["deposits"] for row in (deposit, *deposit["allocations"])
    ]
    evidence = row_evidence(evidence_rows + cash.get("errors", []))
    queue_counts = defaultdict(int)
    queue_currencies = defaultdict(set)
    ok = cash.get("ok", True)
    for item in cash["open_queue"]:
        if item["amount"] is None:
            ok = False
            continue
        queued[item["deposit_id"]] += item["amount"]
        queue_counts[item["deposit_id"]] += 1
        queue_currencies[item["deposit_id"]].add(item["currency"])
    for deposit in cash["deposits"]:
        identifier = deposit["id"]
        remainder = queued.pop(identifier, ZERO)
        count = queue_counts.pop(identifier, 0)
        currencies = queue_currencies.pop(identifier, set())
        amount = deposit["amount"]
        if amount is None:
            ok = False
            continue
        currency = deposit["currency"]
        allocations = deposit["allocations"]
        applied = sum((row["amount"] for row in allocations), ZERO)
        ok &= (
            applied == deposit["applied"] and remainder == deposit["unapplied"]
            and applied + remainder == amount and applied >= ZERO and remainder >= ZERO
            and count == int(remainder > ZERO) and (not count or currencies == {currency})
            and all(row["currency"] == currency and row["amount"] > ZERO for row in allocations)
        )
        if currency != UNKNOWN:
            expected[currency] += amount
            actual[currency] += applied + remainder
    differences = {currency: actual[currency] - expected[currency] for currency in expected}
    return CheckResult(
        "DEPOSITS_APPLIED", bool(ok and not queued), dict(expected), dict(actual), differences,
        evidence or cash.get("evidence", []),
        "Each deposit must reconcile to its allocations and one open remainder where needed.",
    )


def evaluate(snap, gl=None, cash=None):
    """Return pass/fail findings with evidence and per-currency amounts."""
    invoices = snap["invoices"]
    exceptions = snap.get("exceptions", [])
    evidence = row_evidence(invoices) or [
        f"{source['file']}:1" for source in snap.get("sources", []) if source.get("file")
    ]
    actual, _ = ledger_totals(snap)
    expected = {
        currency: amount for currency, amount in snap["control_totals"].items() if currency != UNKNOWN
    }
    currencies = sorted(expected.keys() | actual.keys())
    actual = {currency: actual.get(currency, ZERO) for currency in currencies}
    expected = {currency: expected.get(currency, ZERO) for currency in currencies}
    difference = {currency: actual[currency] - expected[currency] for currency in currencies}
    unreadable = [row for row in exceptions if row.get("code") in ("unreadable_amount", "invalid_amount")]
    duplicates = [row for row in exceptions if row.get("code") == "duplicate_row"]
    missing_dates = [inv for inv in invoices if inv["amount_due"] and not inv.get("due_date")]
    unknown_currencies = [
        inv for inv in invoices if (inv["amount_due"] or inv.get("total") is not None)
        and currency_code(inv.get("currency")) == UNKNOWN
    ]
    results = [
        CheckResult(
            "AR_TOTAL_TIES", not any(difference.values()) and not unreadable,
            expected, actual, difference, list(dict.fromkeys(evidence + row_evidence(unreadable))),
            "Recomputed accepted ledger rows against source control totals by currency."
            + (" Unreadable amounts prevent a complete tie." if unreadable else ""),
        ),
        CheckResult(
            "NO_DUPLICATES", not duplicates, 0, len(duplicates), len(duplicates),
            row_evidence(duplicates) or evidence,
            "Repeated customer and invoice rows were excluded and listed for review."
            if duplicates else "No repeated customer and invoice rows were excluded.",
        ),
        CheckResult(
            "DUE_DATES_PRESENT", not missing_dates, 0, len(missing_dates), len(missing_dates),
            row_evidence(missing_dates) or evidence,
            "Open invoices without a due date remain visible in the unknown ageing bucket.",
        ),
        CheckResult(
            "CURRENCY_GROUPED", not unknown_currencies, 0, len(unknown_currencies), len(unknown_currencies),
            row_evidence(unknown_currencies) or evidence,
            "Known-currency totals stay separate. Confirm a currency for any unidentified records.",
        ),
    ]
    if gl is not None:
        balances = gl["by_currency"]
        results.append(CheckResult(
            "GL_TIE_OUT", gl["ok"],
            {currency: value["expected"] for currency, value in balances.items()},
            {currency: value["actual"] for currency, value in balances.items()},
            {currency: value["difference"] for currency, value in balances.items()},
            gl["evidence"], "Compared the ageing balance to the supplied AR GL accounts by currency.",
            gl["tolerance"],
        ))
    if cash is not None:
        results.append(_cash_control(cash))
    return [result.to_dict() for result in results]
