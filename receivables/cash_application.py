"""Prepare cash allocation suggestions and a queue for receipts without a safe match."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from itertools import combinations

from .checks import read_table, write_table
from .money import UNKNOWN, ZERO, currency_code, parse_money, row_evidence


SUBSET_POOL_LIMIT = 16
SUBSET_SIZE_LIMIT = 4


def _name(value):
    return " ".join(str(value or "").split()).casefold()


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        return None


def _key(invoice):
    return invoice["currency"], invoice["customer"], invoice["number"]


def _is_reference(number, reference):
    if not reference or not number:
        return False
    if number.casefold() == reference.strip().casefold():
        return True
    if len(re.sub(r"[^A-Za-z0-9]", "", number)) < 3:
        return False
    return re.search(
        r"(?<![A-Za-z0-9_-])" + re.escape(number) + r"(?![A-Za-z0-9_-])", reference, flags=re.I
    ) is not None


def _allocate(deposit, invoice, amount, rule, remaining, evidence=()):
    deposit["allocations"].append({
        "invoice": invoice["number"], "customer": invoice["customer"],
        "currency": invoice["currency"], "amount": amount, "rule": rule,
        "evidence": list(dict.fromkeys([*deposit["evidence"], *invoice["evidence"], *evidence])),
    })
    deposit["applied"] += amount
    remaining[_key(invoice)] -= amount


def _unique_subset(pool, amount, remaining):
    if not 2 <= len(pool) <= SUBSET_POOL_LIMIT:
        return (), False
    match = ()
    for size in range(2, min(SUBSET_SIZE_LIMIT, len(pool)) + 1):
        for group in combinations(pool, size):
            if sum((remaining[_key(inv)] for inv in group), ZERO) == amount:
                if match:
                    return (), True
                match = group
    return match, False


def process_deposit(deposit, invoices, remaining):
    """Prefer explicit references, then unique amount and bounded subset matches."""
    left = deposit["amount"] - deposit["applied"]
    if not left:
        return ""
    if deposit["currency"] == UNKNOWN:
        return "Confirm the deposit currency before applying it."
    peers = [inv for inv in invoices if inv["currency"] == deposit["currency"]]
    owners = {inv["customer"] for inv in peers if _name(inv["customer"]) == _name(deposit["payer"])}
    if len(owners) != 1 or not _name(deposit["payer"]):
        return "Confirm the payer against an exact customer name."
    owner = next(iter(owners))
    candidates = [inv for inv in peers if inv["customer"] == owner]
    explicit = [inv for inv in peers if _is_reference(inv["number"], deposit["reference"])]
    if explicit and any(inv["customer"] != owner for inv in explicit):
        return "The invoice reference conflicts with the identified payer. Confirm the remittance."
    pool = [inv for inv in (explicit or candidates) if remaining[_key(inv)] > ZERO]
    if not pool:
        return "There is no remaining invoice balance matching this payer or reference."

    if explicit:
        referenced_balance = sum((remaining[_key(inv)] for inv in pool), ZERO)
        if len(pool) == 1 or left >= referenced_balance:
            for invoice in pool:
                amount = min(left, remaining[_key(invoice)])
                _allocate(deposit, invoice, amount, "explicit invoice reference", remaining)
                left -= amount
            return "The referenced invoice balances are covered. Confirm the remaining deposit." if left else ""

    exact = [inv for inv in pool if remaining[_key(inv)] == left]
    if len(exact) == 1:
        _allocate(deposit, exact[0], left, "unique exact amount", remaining)
        return ""
    if len(exact) > 1:
        return "More than one invoice matches the amount. Confirm the remittance."
    subset, ambiguous = _unique_subset(pool, left, remaining)
    if subset:
        for invoice in subset:
            _allocate(deposit, invoice, remaining[_key(invoice)], "unique bounded invoice combination", remaining)
        return ""
    if ambiguous:
        return "More than one invoice combination matches. Confirm the remittance."
    if len(pool) > SUBSET_POOL_LIMIT:
        return "The eligible invoice population exceeds the automatic combination limit. Confirm the remittance."
    return "No unique reference, amount or bounded invoice combination covers the remainder."


def merge_manual(deposits, choices, invoices, remaining):
    """Apply supplied reviewer-confirmed allocations without exceeding either balance."""
    by_deposit = {deposit["id"]: deposit for deposit in deposits}
    by_invoice = {_key(inv): inv for inv in invoices}
    errors = []
    for choice in choices:
        dep = by_deposit.get(choice.get("deposit_id"))
        currency = dep["currency"] if dep else UNKNOWN
        invoice = by_invoice.get((currency, choice.get("customer"), choice.get("invoice")))
        amount = parse_money(choice.get("amount"))
        references = list(choice.get("evidence", []))
        if dep:
            references.extend(dep["evidence"])
        valid = (
            dep and not dep["detail"] and currency != UNKNOWN and invoice and amount is not None
            and str(choice.get("reviewer") or "").strip() and ZERO < amount <= remaining[_key(invoice)]
            and amount <= dep["amount"] - dep["applied"]
        )
        if not valid:
            errors.append({
                "code": "invalid_manual_cash_allocation",
                "detail": "A manual allocation needs a reviewer, an eligible deposit and invoice, and available balances.",
                "evidence": list(dict.fromkeys(references)),
            })
            continue
        _allocate(dep, invoice, amount, "reviewer-confirmed allocation", remaining, references)
        dep["allocations"][-1]["reviewer"] = str(choice["reviewer"]).strip()
    return errors


def _deposit_currency(row, by_name, currencies):
    entered = str(row.get("currency") or "").strip()
    if entered:
        return currency_code(entered)
    known = by_name.get(_name(row["payer"])) or currencies
    return next(iter(known)) if len(known) == 1 else UNKNOWN


def _read_deposits(path, snap):
    currencies = {currency_code(inv.get("currency")) for inv in snap["invoices"]}
    if not currencies:
        currencies.add(currency_code(snap.get("configured_currency")))
    by_name = defaultdict(set)
    for inv in snap["invoices"]:
        by_name[_name(inv["customer"])].add(currency_code(inv.get("currency")))
    as_of = date.fromisoformat(snap["as_of"])
    errors = []
    deposits = []
    for row, evidence in read_table(path, ("date", "payer", "amount", "reference")):
        when = _date(row["date"])
        payer = str(row["payer"] or "").strip()
        ref = str(row["reference"] or "").strip()
        amount = parse_money(row["amount"])
        currency = _deposit_currency(row, by_name, currencies)
        detail = ""
        if when is None or amount is None or amount <= ZERO:
            detail = "A deposit needs a valid ISO date and a positive amount."
            errors.append({"code": "invalid_deposit_row", "detail": detail, "evidence": [evidence]})
        elif when > as_of:
            detail = "The deposit date is after the ledger's as-of date."
        date_label = when.isoformat() if when else str(row["date"] or "").strip()
        signature = json.dumps([evidence.rpartition(":")[-1], date_label, payer, ref, currency, str(amount)])
        deposits.append({
            "id": "deposit-" + hashlib.sha256(signature.encode("utf-8")).hexdigest()[:20],
            "date": date_label, "payer": payer, "reference": ref, "currency": currency,
            "amount": amount, "applied": ZERO, "unapplied": None, "allocations": [],
            "evidence": [evidence], "detail": detail,
        })
    return deposits, errors


def _source_identity(dep):
    return dep["date"], _name(dep["payer"]), dep["amount"], dep["reference"].casefold(), dep["currency"]


def apply_deposits(path, snap, *, manual=None):
    """Return allocations and open remainders without writing to a ledger."""
    deposits, errors = _read_deposits(path, snap)
    invoices = [
        inv for inv in snap["invoices"]
        if inv["amount_due"] > ZERO and currency_code(inv.get("currency")) != UNKNOWN
    ]
    remaining = {_key(inv): inv["amount_due"] for inv in invoices}
    repetitions = Counter(_source_identity(dep) for dep in deposits if not dep["detail"])
    for dep in deposits:
        if not dep["detail"] and repetitions[_source_identity(dep)] > 1:
            dep["detail"] = "Identical deposit rows require review before allocation."
    if manual:
        errors.extend(merge_manual(deposits, manual, invoices, remaining))

    totals = {}
    open_queue = []
    for dep in deposits:
        if not dep["detail"]:
            dep["detail"] = process_deposit(dep, invoices, remaining)
        amount = dep["amount"]
        if amount is not None and amount > ZERO:
            dep["unapplied"] = amount - dep["applied"]
        if dep["unapplied"] != ZERO:
            item = {field: dep[field] for field in ("date", "payer", "reference", "currency", "evidence", "detail")}
            open_queue.append({"deposit_id": dep["id"], "amount": dep["unapplied"], **item})
        if dep["unapplied"] is None:
            continue
        currency = dep["currency"]
        if currency != UNKNOWN:
            total = totals.setdefault(currency, {"amount": ZERO, "applied": ZERO, "unapplied": ZERO, "evidence": []})
            for field in ("amount", "applied", "unapplied"):
                total[field] += dep[field]
            total["evidence"].extend(row_evidence([dep, *dep["allocations"]]))
    for total in totals.values():
        total["evidence"] = list(dict.fromkeys(total["evidence"]))
    return {
        "deposits": deposits, "totals": totals, "open_queue": open_queue, "errors": errors,
        "ok": not errors, "evidence": row_evidence(deposits) or [f"{path}:1"],
    }


def write_report(path, report):
    """Export allocation and open-queue evidence in a CSV or optional XLSX file."""
    headers = ("deposit_id", "date", "payer", "reference", "currency", "status", "invoice", "amount", "detail", "evidence")

    def rows():
        for deposit in report["deposits"]:
            fields = tuple(deposit[k] for k in ("id", "date", "payer", "reference", "currency"))
            for allocation in deposit["allocations"]:
                yield (*fields, "proposed", allocation["invoice"], allocation["amount"],
                       allocation["rule"], "; ".join(allocation["evidence"]))
            if deposit["unapplied"] or deposit["unapplied"] is None:
                yield (*fields, "open", "", deposit["unapplied"], deposit["detail"],
                       "; ".join(deposit["evidence"]))
        for error in report["errors"]:
            yield ("", "", "", "", "", "error", "", None, error["detail"],
                   "; ".join(error["evidence"]))

    return write_table(path, headers, rows())
