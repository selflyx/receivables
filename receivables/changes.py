"""Compare invoice evidence from two snapshots."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from .ageing import bucket_of
from .ledger import invoice_key as ledger_key

CHANGE_TYPES = (
    "NEW", "NEWLY_OVERDUE", "MOVED_BUCKET", "PARTLY_PAID", "PAID",
    "STILL_OPEN", "DISAPPEARED",
)
PAID_STATUSES = {"paid", "fullypaid", "fully paid", "payment received"}
VOID_STATUSES = {"void", "voided", "deleted", "written off", "bad debt"}


def invoice_key(invoice: dict) -> tuple[str, str, str]:
    return (*ledger_key(invoice), invoice["currency"])


def _amount(invoice: dict) -> Decimal:
    return Decimal(invoice["amount_due"])


def _days(invoice: dict, as_of: str) -> int | None:
    due = invoice.get("due_date")
    return (date.fromisoformat(as_of) - date.fromisoformat(due)).days if due else None


def _payment_evidence(invoice: dict | None, as_of: str) -> bool:
    if not invoice or _amount(invoice) != 0:
        return False
    status = invoice.get("status", "").casefold().strip()
    paid_date = invoice.get("paid_date")
    return status not in VOID_STATUSES and (
        paid_date <= as_of if paid_date else status in PAID_STATUSES
    )


def _classify(previous: dict, current: dict, previous_as_of: str, as_of: str) -> str:
    old, new = _amount(previous), _amount(current)
    if 0 < new < old:
        return "PARTLY_PAID"
    old_days, new_days = _days(previous, previous_as_of), _days(current, as_of)
    if old_days is not None and old_days <= 0 and new_days is not None and new_days > 0 and new > 0:
        return "NEWLY_OVERDUE"
    if bucket_of(old_days) != bucket_of(new_days):
        return "MOVED_BUCKET"
    return "STILL_OPEN"


def compare(snapshot: dict, previous: dict | None) -> dict:
    as_of = snapshot["as_of"]
    prior_day = previous["as_of"] if previous else None
    prior_rows = {invoice_key(row): row for row in previous["invoices"]} if previous else {}
    rows = {invoice_key(row): row for row in snapshot["invoices"]}
    current_open = {key for key, row in rows.items() if _amount(row) != 0}
    counts = Counter({kind: 0 for kind in CHANGE_TYPES})
    totals = defaultdict(lambda: dict.fromkeys(CHANGE_TYPES, Decimal("0.00")))
    items = []
    changed = not previous

    for key in sorted(set(prior_rows) | current_open):
        previous_invoice = prior_rows.get(key)
        current_invoice = rows.get(key)
        old_amount = _amount(previous_invoice) if previous_invoice else Decimal("0.00")
        current_amount = _amount(current_invoice) if current_invoice else Decimal("0.00")
        if previous_invoice is None:
            classification = "NEW"
        elif key not in current_open:
            classification = "PAID" if old_amount > 0 and _payment_evidence(current_invoice, as_of) else "DISAPPEARED"
        else:
            classification = _classify(previous_invoice, current_invoice, prior_day, as_of)
        old_due_date = (previous_invoice or {}).get("due_date")
        due_date = (current_invoice or {}).get("due_date")
        note = ""
        if classification == "DISAPPEARED":
            note = "Review. The current export has no confirmed payment for this previously open item."
        elif classification == "PARTLY_PAID":
            note = "The positive balance decreased. Check the source if the payment or credit needs confirmation."
        elif classification == "STILL_OPEN" and (old_amount != current_amount or old_due_date != due_date):
            note = "The item is still open. Its balance or due date changed."
        changed = changed or classification != "STILL_OPEN" or old_amount != current_amount or old_due_date != due_date
        evidence = list(dict.fromkeys([
            *(previous_invoice or {}).get("evidence", []),
            *(current_invoice or {}).get("evidence", []),
        ]))
        counts[classification] += 1
        if key[2] != "UNKNOWN":
            totals[key[2]][classification] += old_amount if key not in current_open else current_amount
        items.append({
            "type": classification, "customer": key[0],
            "number": (current_invoice or previous_invoice)["number"],
            "currency": key[2], "previous_due": old_amount,
            "amount_due": current_amount if current_invoice is not None else None,
            "due_date": due_date, "previous_due_date": old_due_date,
            "evidence": evidence, "detail": note,
        })

    return {
        "first_run": previous is None, "unchanged": not changed,
        "baseline_as_of": prior_day, "items": items,
        "counts": dict(counts), "totals": dict(totals),
    }
