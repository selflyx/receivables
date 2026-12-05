"""Compare open receivables with a supplied GL control balance by currency."""

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .checks import ledger_totals, read_table, write_table
from .money import UNKNOWN, ZERO, currency_code, parse_money, row_evidence


def reconcile_gl(source, snap, tolerance=Decimal("0.01")):
    if not tolerance.is_finite() or tolerance < ZERO:
        raise ValueError("GL tie-out tolerance must be finite and nonnegative")
    path = Path(source)
    rows = read_table(path, ("account", "balance"))
    ageing, ageing_evidence = ledger_totals(snap)
    ledger_currencies = {currency_code(inv.get("currency")) for inv in snap["invoices"]}
    ledger_currencies.discard(UNKNOWN)
    if not ledger_currencies and currency_code(snap.get("configured_currency")) != UNKNOWN:
        ledger_currencies.add(currency_code(snap["configured_currency"]))
    default = next(iter(ledger_currencies)) if len(ledger_currencies) == 1 else None
    unidentified = ageing_evidence.get(UNKNOWN, [])
    by_account = []
    balances = defaultdict(lambda: ZERO)
    currency_evidence = defaultdict(list)
    seen = set()
    errors = []
    if unidentified:
        errors.append({
            "code": "gl_ledger_currency_unknown",
            "detail": "Confirm the currency of open ledger rows before tying out AR.",
            "evidence": unidentified,
        })
    if not rows:
        errors.append({
            "code": "gl_input_empty", "detail": "The GL export contains no account balances.",
            "evidence": [f"{path}:1"],
        })
    for row, evidence in rows:
        account = str(row["account"] or "").strip()
        supplied_currency = str(row.get("currency") or "").strip()
        currency = currency_code(supplied_currency or (default if not unidentified else None))
        amount = parse_money(row["balance"])
        detail = None
        if not account or amount is None:
            detail = "The GL row needs an account and a readable balance."
        elif currency == UNKNOWN:
            detail = "The GL row needs an explicit currency when the ledger does not identify one currency."
        elif (account, currency) in seen:
            detail = "The same GL account and currency appear more than once."
        if detail:
            errors.append({"code": "invalid_gl_row", "detail": detail, "evidence": [evidence]})
            continue
        seen.add((account, currency))
        balances[currency] += amount
        currency_evidence[currency].append(evidence)
        by_account.append({"account": account, "amount": amount, "currency": currency, "evidence": [evidence]})
    comparison = {}
    for currency in sorted(ageing.keys() | balances.keys()):
        actual = ageing.get(currency, ZERO)
        expected = balances.get(currency)
        difference = None if expected is None else actual - expected
        evidence = ageing_evidence.get(currency, []) + currency_evidence[currency]
        comparison[currency] = {
            "actual": actual, "expected": expected, "difference": difference,
            "ok": difference is not None and abs(difference) <= tolerance,
            "evidence": evidence,
        }
    return {
        "by_currency": comparison,
        "accounts": by_account,
        "ok": not errors and bool(comparison) and all(item["ok"] for item in comparison.values()),
        "errors": errors,
        "tolerance": tolerance,
        "evidence": row_evidence(list(comparison.values()) + errors),
    }


def write_report(path, report):
    """Export the comparison as a CSV or optional XLSX file."""
    columns = ("currency", "actual", "expected", "difference", "tolerance", "ok", "detail", "evidence")

    def rows():
        for currency, row in report["by_currency"].items():
            yield (currency, row["actual"], row["expected"], row["difference"],
                   report["tolerance"], row["ok"], "", "; ".join(row["evidence"]))
        for error in report["errors"]:
            yield ("", None, None, None, report["tolerance"], False,
                   error["detail"], "; ".join(error["evidence"]))

    return write_table(path, columns, rows())
