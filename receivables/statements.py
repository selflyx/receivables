"""Print-friendly, local customer statements."""

from collections import defaultdict
from html import escape
from pathlib import Path

from .ageing import BUCKETS, bucket_of
from .ledger import open_items
from .money import UNKNOWN, ZERO, fmt, row_evidence, stable_slug

_STYLE = """
body{font-family:system-ui,sans-serif;color:#1c1b19;background:#fbf8f3;margin:2rem auto;
max-width:68rem;padding:0 1.25rem;line-height:1.5}h1{font-family:Georgia,serif}
table{width:100%;border-collapse:collapse;margin:1rem 0}th,td{padding:.5rem;text-align:left;
border-bottom:1px solid #ddd6cb;overflow-wrap:anywhere}.num{text-align:right;font-variant-numeric:tabular-nums}
.meta{color:#5f5b54}.table-scroll{overflow:auto}.total{font-weight:bold}.overdue{color:#3d3ba8}
@media print{body{margin:0;max-width:none;padding:0;background:white}}
"""


def _html(value) -> str:
    return escape(str(value)) if value is not None else ""


def _statement(snap: dict, customer: str, currency: str, invoices: list[dict], from_name: str | None):
    balance = ZERO
    rows = []
    buckets = dict.fromkeys(BUCKETS, ZERO)
    for row in invoices:
        amount = row["amount_due"]
        balance += amount
        buckets[bucket_of(row["days_overdue"])] += amount
        refs = ", ".join(_html(ref) for ref in row["evidence"])
        flag = " overdue" if (row["days_overdue"] or 0) > 0 else ""
        rows.append(f"<tr><td>{_html(row['number'])}</td><td>{_html(row['issue_date'])}</td>"
                    f"<td>{_html(row['due_date'])}</td><td class='num{flag}'>{fmt(amount)}</td>"
                    f"<td class='num'>{fmt(balance)}</td><td>{refs}</td></tr>")
    summary = " · ".join(f"{bucket}: {fmt(amount)}" for bucket, amount in buckets.items() if amount)
    source = ", ".join(_html(item["file"]) for item in snap["sources"])
    business = f"<br>{_html(from_name)}" if from_name else ""
    body = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Statement of account | {_html(customer)}</title><style>{_STYLE}</style></head><body>"
        f"<h1>Statement of account</h1><p class='meta'>Draft for review<br>{_html(customer)}{business}"
        f"<br>As at {_html(snap['as_of'])} · {_html(currency)}</p>"
        "<div class='table-scroll'><table><thead><tr><th>Invoice</th><th>Issued</th>"
        "<th>Due</th><th class='num'>Amount</th><th class='num'>Balance</th><th>Evidence</th></tr></thead><tbody>"
        f"{''.join(rows)}<tr class='total'><td colspan='3'>Total due</td><td class='num'>{fmt(balance)}</td>"
        "<td></td><td></td></tr></tbody></table></div>"
        f"<p><strong>Ageing</strong><br>{summary or 'No open balance'}</p>"
        f"<p class='meta'>WORKINGS · {len(invoices)} source invoice rows · {_html(currency)}"
        f" {fmt(balance)} · Sources: {source}</p></body></html>"
    )
    return body, balance


def write_statements(snap: dict, out_dir: str | Path, customer: str | None = None, *,
                     from_name: str | None = None) -> list[dict]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    for row in open_items(snap):
        if row["currency"] != UNKNOWN and (customer is None or row["customer"].casefold() == customer.casefold()):
            groups[(row["customer"], row["currency"])].append(row)
    statements = []
    for (name, currency), invoices in sorted(groups.items()):
        invoices.sort(key=lambda row: (row["due_date"] or row["issue_date"] or "", row["number"]))
        html, balance = _statement(snap, name, currency, invoices, from_name)
        path = directory / f"{stable_slug(name, currency)}.html"
        path.write_text(html, encoding="utf-8")
        statements.append({"customer": name, "currency": currency, "path": str(path),
                           "balance": balance, "invoices": len(invoices), "evidence": row_evidence(invoices)})
    return statements
