"""Currency-separated ageing, DSO, and payment history."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .ledger import open_items
from .money import UNKNOWN, ZERO, row_evidence

BUCKETS = ("current", "1-30", "31-60", "61-90", "90+", "unknown")
_ONE_DECIMAL = Decimal("0.1")


def bucket_of(days: int | None) -> str:
    if days is None:
        return "unknown"
    if days <= 0:
        return "current"
    if days <= 30:
        return "1-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


def average(days: list[int]) -> Decimal | None:
    return (Decimal(sum(days)) / len(days)).quantize(_ONE_DECIMAL) if days else None


def by_currency(rows) -> dict:
    groups = defaultdict(list)
    for row in rows:
        if row["currency"] != UNKNOWN:
            groups[row["currency"]].append(row)
    return dict(sorted(groups.items()))


def ageing_report(snap: dict) -> dict:
    report = {}
    for currency, rows in by_currency(open_items(snap)).items():
        totals = dict.fromkeys(BUCKETS, ZERO)
        customers = {}
        for row in rows:
            customer = customers.setdefault(row["customer"], {
                "customer": row["customer"], **dict.fromkeys(BUCKETS, ZERO),
                "total": ZERO, "oldest_days": 0, "evidence": [],
            })
            bucket = bucket_of(row["days_overdue"])
            amount = row["amount_due"]
            totals[bucket] += amount
            customer[bucket] += amount
            customer["total"] += amount
            customer["oldest_days"] = max(customer["oldest_days"], row["days_overdue"] or 0)
            customer["evidence"].extend(row["evidence"])
        report[currency] = {
            "as_of": snap["as_of"], "currency": currency, "buckets": totals,
            "open_balance": sum(totals.values(), ZERO),
            "overdue_balance": sum((totals[b] for b in BUCKETS[1:5]), ZERO),
            "customers": sorted(customers.values(), key=lambda c: (-c["total"], c["customer"])),
            "evidence": row_evidence(rows),
            "bucket_evidence": {
                bucket: row_evidence(row for row in rows if bucket_of(row["days_overdue"]) == bucket)
                for bucket in BUCKETS
            },
        }
    return report


def behaviour(snap: dict) -> dict:
    """Mean days late and the associated paid invoice rows, by currency/customer."""
    as_of = snap["as_of"]
    history = defaultdict(list)
    for row in snap["invoices"]:
        if row["paid_date"] and row["due_date"] and row["paid_date"] <= as_of:
            history[(row["currency"], row["customer"])].append(row)
    return {
        key: {
            "avg_days_late": average([
                (date.fromisoformat(row["paid_date"]) - date.fromisoformat(row["due_date"])).days
                for row in rows
            ]),
            "evidence": row_evidence(rows),
        }
        for key, rows in history.items()
    }


def dso_report(snap: dict, days: int = 90) -> dict:
    if days < 1:
        raise ValueError("DSO lookback must be at least one day.")
    as_of = snap["as_of"]
    cutoff = (date.fromisoformat(as_of) - timedelta(days=days)).isoformat()
    result = {}
    for currency, rows in by_currency(snap["invoices"]).items():
        sales_rows = [
            row for row in rows
            if row["total"] is not None and row["issue_date"] and cutoff <= row["issue_date"] <= as_of
        ]
        paid_rows = [
            row for row in rows
            if row["paid_date"] and row["paid_date"] <= as_of and row["issue_date"] and row["due_date"]
        ]
        credit_sales = sum((row["total"] for row in sales_rows), ZERO)
        balance = sum((row["amount_due"] for row in rows), ZERO)
        to_pay, late = [], []
        for row in paid_rows:
            paid = date.fromisoformat(row["paid_date"])
            to_pay.append((paid - date.fromisoformat(row["issue_date"])).days)
            late.append((paid - date.fromisoformat(row["due_date"])).days)
        result[currency] = {
            "as_of": as_of, "currency": currency, "period_days": days,
            "credit_sales": credit_sales, "ar_balance": balance,
            "dso": (balance / credit_sales * days).quantize(_ONE_DECIMAL) if credit_sales > ZERO else None,
            "paid_invoices": len(paid_rows),
            "avg_days_to_pay": average(to_pay), "avg_days_late": average(late),
            "evidence": row_evidence(rows), "sales_evidence": row_evidence(sales_rows),
            "payment_evidence": row_evidence(paid_rows),
            "note": "Credit sales and payment behaviour reflect the exported rows only. "
                    "An open-invoice-only export may omit settled invoices.",
        }
    return result
