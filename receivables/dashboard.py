"""Build browsable, standalone HTML reports from computed receivables results."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from html import escape
from importlib.resources import files
from pathlib import Path
import re
from string import Template
from urllib.parse import quote

from .state import atomic_write


_BUCKETS = (
    ("current", "Current"),
    ("1-30", "1–30 days"),
    ("31-60", "31–60 days"),
    ("61-90", "61–90 days"),
    ("90+", "Over 90 days"),
    ("unknown", "Unknown"),
)
_CHANGE_NAMES = {
    "NEW": "New",
    "NEWLY_OVERDUE": "Newly overdue",
    "MOVED_BUCKET": "Moved bucket",
    "PARTLY_PAID": "Partly paid",
    "PAID": "Paid",
    "STILL_OPEN": "Still open",
    "DISAPPEARED": "Missing from export",
}
_CHECK_NAMES = {
    "AR_TOTAL_TIES": "AR total ties",
    "NO_DUPLICATES": "No duplicate invoices",
    "DUE_DATES_PRESENT": "Due dates present",
    "CURRENCY_GROUPED": "Currencies kept separate",
    "GL_TIE_OUT": "Ageing ties to the GL",
    "DEPOSITS_APPLIED": "Deposits applied or queued",
}


def _text(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def _first(record, *keys):
    for key in keys:
        value = record.get(key)
        if value is not None:
            return value
    return None


def _value(value) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key}: {_value(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_value(item) for item in value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return "Unavailable" if value is None else str(value)


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def _money(currency, value) -> str:
    amount = _decimal(value)
    if amount is None:
        return "Unavailable"
    label = "Currency unknown" if currency in (None, "", "UNKNOWN") else str(currency)
    return f"{label} {amount:,.2f}"


def _source_label(item) -> str:
    if isinstance(item, dict):
        source = _first(item, "file", "path", "source")
        row = _first(item, "row", "line")
        digest = item.get("sha256")
        label = str(source or "Source")
        if row is not None:
            label += f":{row}"
        if digest:
            label += f" (SHA-256 {digest})"
        return label
    return str(item)


def _evidence(items, label: str | None = None) -> str:
    if isinstance(items, (str, dict, Path)):
        items = [items]
    if not items:
        return ""
    rows = tuple(dict.fromkeys(_source_label(item) for item in items if item))
    if not rows:
        return ""
    links = "".join(f"<li><code>{_text(row)}</code></li>" for row in rows)
    heading = f"{label} · " if label else ""
    return (
        f'<details class="evidence"><summary>{_text(heading)}{len(rows)} source '
        f'{"row" if len(rows) == 1 else "rows"}</summary><ul>{links}</ul></details>'
    )


def _table(caption: str, headers, rows) -> str:
    if not rows:
        return '<p class="empty">No records to show.</p>'
    head = "".join(f'<th role="columnheader" scope="col">{_text(label)}</th>' for label in headers)
    body = "".join(
        '<tr role="row">' + "".join(
            f'<td role="cell"><span class="mobile-label" aria-hidden="true">{_text(label)}</span>'
            f'<div class="cell-value">{cell}</div></td>'
            for label, cell in zip(headers, row)
        ) + "</tr>"
        for row in rows
    )
    return (
        f'<div class="table-wrap" role="region" aria-label="{_text(caption)}" tabindex="0">'
        f'<table role="table"><thead role="rowgroup"><tr role="row">{head}</tr>'
        f'</thead><tbody role="rowgroup">{body}</tbody></table></div>'
    )


def _section(heading: str, body: str) -> str:
    return f'<section class="report-section"><h3 class="section-heading">{_text(heading)}</h3>{body}</section>'


def _paired(pairs, css_class: str = "figures") -> str:
    fields = "".join(
        f'<div><dt>{_text(label)}</dt><dd>{_text(value)}</dd></div>'
        for label, value in pairs
    )
    return f'<dl class="{css_class}">{fields}</dl>' if fields else ""


def _change_chips(counts, *, compact=False) -> str:
    items = "".join(
        f'<li><strong>{_text(counts.get(kind))}</strong>{_text(name)}</li>'
        for kind, name in _CHANGE_NAMES.items() if counts.get(kind)
    )
    variant = " compact" if compact else ""
    return f'<ul class="chip-list{variant}">{items}</ul>' if items else ""


def _changes(change) -> str:
    items = change.get("items", [])
    baseline = change.get("baseline_as_of")
    if change.get("first_run"):
        intro = "First run. All open invoices are new to this report."
    elif change.get("unchanged"):
        intro = "No change since last run."
    elif baseline:
        intro = f"Compared with the run as of {baseline}."
    else:
        intro = "Changes from the previous run."
    content = f'<p class="lead">{_text(intro)}</p>'
    content += _change_chips(change.get("counts", {}))
    if change.get("counts", {}).get("DISAPPEARED"):
        content += '<p class="subtitle">Review missing invoices. The export does not show a payment for them.</p>'
    totals = []
    for currency, by_type in change.get("totals", {}).items():
        for kind, amount in by_type.items():
            related = [
                evidence for item in items
                if item.get("currency") == currency and item.get("type") == kind
                for evidence in item.get("evidence", [])
            ]
            totals.append((
                _text(currency), _text(_CHANGE_NAMES.get(kind, kind)),
                _text(_money(currency, amount)), _evidence(related),
            ))
    rows = []
    for item in items:
        kind = item.get("type", "")
        currency = item.get("currency")
        previous = _first(item, "previous_due", "previous_amount_due", "prior_amount_due")
        current = _first(item, "amount_due", "current_due", "current_amount_due")
        rows.append((
            _text(_CHANGE_NAMES.get(kind, kind)), _text(item.get("customer")),
            _text(item.get("number")), _text(_money(currency, previous)),
            _text(_money(currency, current)), _evidence(item.get("evidence")),
        ))
    if rows:
        details = _table("Invoice changes", ("Change", "Customer", "Invoice", "Previous", "Current", "Evidence"), rows)
        if change.get("unchanged"):
            details = f'<details class="ledger-detail"><summary>View unchanged invoices</summary>{details}</details>'
        content += details
    if totals:
        breakdown = _table("Change totals by currency", ("Currency", "Change", "Amount", "Evidence"), totals)
        content += f'<details class="ledger-detail"><summary>Change totals by currency</summary>{breakdown}</details>'
    return _section("What changed since last week", content)


def _calls(calls) -> str:
    sections = []
    for currency, candidates in calls.items():
        rows = []
        for i, item in enumerate(candidates[:10], 1):
            parts = item.get("score_parts", {})
            detail = ", ".join(f"{key.replace('_', ' ')} {_value(value)}" for key, value in parts.items())
            basis = item.get("score_basis") or {}
            score = _text(item.get("score"))
            if detail:
                score += f'<small class="subline">{_text(detail)}</small>'
            score += _evidence(basis.get("evidence"), "Score benchmarks")
            rows.append((
                str(i), _text(item.get("customer")), _text(_money(currency, item.get("amount_due"))),
                _text(item.get("oldest_days")), score,
                _text(item.get("reason")) + _evidence(item.get("evidence")),
            ))
        if rows:
            sections.append(
                f'<div class="currency-block"><h3>{_text(currency)}</h3>'
                + _table(f"Collection priorities in {currency}",
                         ("Rank", "Customer", "Overdue", "Oldest days", "Score", "Why and evidence"), rows)
                + "</div>"
            )
    body = "".join(sections) or '<p class="empty">No overdue calls to prioritise.</p>'
    return _section("Call first", body)


def _drafts(drafts) -> str:
    content = []
    status = {
        "draft": ("Draft", "neutral"),
        "approved": ("Approved", "approved"),
        "rejected": ("Rejected", "neutral"),
    }
    pending = sum(str(item.get("status", "draft")).lower() == "draft" for item in drafts)
    for item in drafts:
        label, css = status.get(str(item.get("status", "draft")).lower(), status["draft"])
        kind = str(item.get("type", "chase")).replace("_", " ").replace("-", " ").capitalize()
        reviewer = item.get("reviewer")
        note = item.get("note")
        decision = f'<p class="subtitle">Reviewer: {_text(reviewer)}</p>' if reviewer else ""
        if note:
            decision += f'<p class="subtitle">Note: {_text(note)}</p>'
        content.append(
            f'<details class="draft"><summary><strong>{_text(item.get("customer"))}</strong> '
            f'<span class="badge status-{css}">{label}</span> {_text(kind)}'
            f' <span class="subline">{_text(_money(item.get("currency"), item.get("amount")))}'
            f' · ID {_text(item.get("id"))}</span></summary>'
            f'<pre>{_text(item.get("content"))}</pre>{decision}{_evidence(item.get("evidence"))}</details>'
        )
    if content:
        lead = f"{pending} awaiting a decision. Approvals and rejections are recorded locally."
        body = f'<p class="lead">{lead}</p><div class="draft-list">{"".join(content)}</div>'
    else:
        body = '<p class="empty">No chase drafts or late-fee proposals in this run.</p>'
    return _section("Drafts waiting for approval", body)


def _checks(checks) -> str:
    content = []
    for check in checks:
        check_id = str(check.get("id", "Check"))
        ok = check.get("ok") is True
        label = _CHECK_NAMES.get(check_id, check_id)
        classification = "status-pass" if ok else "status-fail"
        severity = "" if ok else " is-failed"
        pairs = [
            (heading, _value(check[key]))
            for key, heading in (("expected", "Expected"), ("actual", "Actual"), ("difference", "Difference"), ("tolerance", "Tolerance"))
            if key in check and check[key] is not None
        ]
        detail = check.get("detail")
        detail_html = f'<p class="subtitle">{_text(_value(detail))}</p>' if detail else ""
        content.append(
            f'<article class="check{severity}"><h3><span class="badge {classification}">'
            f'{"Pass" if ok else "Fail"}</span> {_text(label)}</h3>'
            f'{detail_html}{_paired(pairs, "check-data")}{_evidence(check.get("evidence"))}</article>'
        )
    result = f'<div class="check-list">{"".join(content)}</div>' if content else '<p class="empty">No checks were computed.</p>'
    return _section("Checks", result)


def _bars(currency, buckets) -> str:
    data = [(caption, _decimal(buckets.get(key))) for key, caption in _BUCKETS]
    limit = max((abs(amt) for _, amt in data if amt is not None), default=Decimal(0))
    has_credit = any(amt is not None and amt < 0 for _, amt in data)
    origin = 252 if has_credit else 133
    width = Decimal(113 if has_credit else 205)
    bars = [f'<line class="axis" x1="{origin}" x2="{origin}" y1="1" y2="185"/>']
    for i, (caption, amount) in enumerate(data):
        y = i * 30 + 7
        bars.append(f'<text x="0" y="{y + 13}">{_text(caption)}</text>')
        if amount is not None:
            extent = int(abs(amount) * width / limit) if limit else 0
            left = origin - extent if amount < 0 else origin
            css = "bar bar-credit" if amount < 0 else "bar"
            bars.append(f'<rect class="{css}" x="{left}" y="{y}" width="{extent}" height="17" rx="2"/>')
        bars.append(f'<text x="525" y="{y + 13}" text-anchor="end">{_text(_money(currency, amount))}</text>')
    return (
        f'<svg viewBox="0 0 530 187" role="img" aria-label="Ageing buckets in {_text(currency)}">'
        f'<title>Ageing buckets in {_text(currency)}</title>{"".join(bars)}</svg>'
    )


def _local_href(value, report_dir: Path) -> str | None:
    if not value:
        return None
    try:
        path = Path(value)
        base = report_dir.resolve()
        if not path.is_absolute() and not path.is_file():
            path = base / path
        return quote(path.resolve().relative_to(base).as_posix(), safe="/")
    except (OSError, ValueError):
        return None


def _ageing(ageing, dso, statements, report_dir) -> str:
    cards = []
    tables = []
    for currency, data in ageing.items():
        metrics = dso.get(currency, {})
        figures = [("Open", _money(currency, data.get("open_balance"))),
                   ("Overdue", _money(currency, data.get("overdue_balance")))]
        for key, label in (("dso", "DSO"), ("avg_days_to_pay", "Average days to pay"), ("avg_days_late", "Average days late")):
            value = metrics.get(key)
            figures.append((label, f"{value} days" if value is not None else "Unavailable"))
        if metrics.get("credit_sales") is not None:
            figures.append(("Credit sales", _money(currency, metrics["credit_sales"])))
        note = metrics.get("note")
        note_html = f'<p class="subtitle">{_text(note)}</p>' if note else ""
        bucket_evidence = data.get("bucket_evidence", {})
        per_bucket = "".join(_evidence(bucket_evidence.get(key), caption) for key, caption in _BUCKETS)
        if per_bucket:
            per_bucket = '<details class="ledger-detail"><summary>Evidence by bucket</summary>' + per_bucket + "</details>"
        timing_evidence = (
            _evidence(metrics.get("sales_evidence"), "Credit sales")
            + _evidence(metrics.get("payment_evidence"), "Payment timing")
        )
        cards.append(
            f'<article class="chart-card"><h3>{_text(currency)} ageing</h3>'
            f'{_bars(currency, data.get("buckets", {}))}{_paired(figures)}'
            f'{note_html}{_evidence(data.get("evidence"), "Open balance")}{per_bucket}'
            f'{timing_evidence or _evidence(metrics.get("evidence"), "DSO")}</article>'
        )
        rows = []
        for customer in data.get("customers", []):
            buckets = customer.get("buckets", customer)
            rows.append((
                _text(customer.get("customer")),
                *(_text(_money(currency, buckets.get(bucket))) for bucket, _ in _BUCKETS),
                _text(_money(currency, _first(customer, "total", "amount_due", "balance"))),
                _evidence(customer.get("evidence")),
            ))
        if rows:
            table = _table(f"{currency} ageing by customer",
                           ("Customer", *(caption for _, caption in _BUCKETS), "Open", "Evidence"), rows)
            tables.append(
                f'<details class="ledger-detail"><summary>Ageing by customer · {_text(currency)}</summary>{table}</details>'
            )
    body = f'<div class="chart-grid">{"".join(cards)}</div>' if cards else '<p class="empty">No ageing data to show.</p>'
    body += "".join(tables)
    links = []
    for item in statements:
        href = _local_href(item.get("path"), report_dir)
        if href:
            name = _value(_first(item, "customer", "name"))
            label = f"{name} · {item['currency']}" if item.get("currency") else name
            links.append(f'<li><a href="{_text(href)}">{_text(label)}</a></li>')
    if links:
        body += f'<details class="ledger-detail"><summary>Customer statements</summary><ul class="statement-list">{"".join(links)}</ul></details>'
    return _section("Ageing and DSO", body)


def _cash(cash) -> str:
    rows = []
    for deposit in cash.get("deposits", []):
        currency = deposit.get("currency")
        applied = _first(deposit, "applied", "applied_amount")
        remainder = _first(deposit, "unapplied", "unapplied_amount", "remaining")
        allocations = []
        for item in deposit.get("allocations", []):
            amount = _first(item, "amount", "applied", "applied_amount")
            number = _first(item, "invoice", "number", "invoice_number")
            allocations.append(
                f'<div class="subline">{_text(number)}: {_text(_money(currency, amount))}'
                f'{_evidence(item.get("evidence"))}</div>'
            )
        rows.append((
            _text(_first(deposit, "date", "deposit_date")), _text(deposit.get("payer")),
            _text(deposit.get("reference")), _text(_money(currency, deposit.get("amount"))),
            _text(_money(currency, applied)) + "".join(allocations),
            _text(_money(currency, remainder)),
            _text(deposit.get("detail")) + _evidence(deposit.get("evidence")),
        ))
    body = _table("Deposit application", ("Date", "Payer", "Reference", "Deposit", "Applied", "Unapplied", "Evidence"), rows)
    queue = cash.get("open_queue", [])
    queue_rows = [
        (
            _text(item.get("payer")), _text(item.get("reference")),
            _text(_first(item, "reason", "detail")),
            _text(_money(item.get("currency"), _first(item, "unapplied", "remaining", "amount"))),
            _evidence(item.get("evidence")),
        )
        for item in queue
    ]
    if queue_rows:
        body += "<h3>Open deposit queue</h3>" + _table(
            "Unapplied deposits", ("Payer", "Reference", "Reason", "Unapplied", "Evidence"), queue_rows
        )
    all_totals = []
    for currency, figures in cash.get("totals", {}).items():
        deposits = _first(figures, "amount", "deposited", "deposit_total")
        pairs = [("Deposited", _money(currency, deposits))] if deposits is not None else []
        pairs.extend(
            (label, _money(currency, figures[key])) for key, label in (
                ("applied", "Applied"), ("unapplied", "Unapplied"),
            ) if key in figures
        )
        if pairs:
            all_totals.append(
                f'<div class="currency-block"><h3>{_text(currency)}</h3>'
                f'{_paired(pairs)}{_evidence(figures.get("evidence"))}</div>'
            )
    if all_totals:
        body = '<div class="panel">' + "".join(all_totals) + "</div>" + body
    return _section("Cash applied", body)


def _exceptions(exceptions) -> str:
    rows = []
    for item in exceptions:
        rows.append((
            _text(str(item.get("code", "")).replace("_", " ").capitalize()),
            _text(item.get("customer")), _text(item.get("invoice")), _text(item.get("detail")),
            _evidence(item.get("evidence")),
        ))
    body = _table("Import exceptions", ("Type", "Customer", "Invoice", "Details", "Evidence"), rows)
    return _section("Exceptions", body)


def _workings(client) -> str:
    working = client.get("workings") or {}
    sources = working.get("sources", client.get("sources", []))
    control_totals = _first(working, "control_totals", "currency_totals", "totals")
    rows = _first(working, "rows", "invoice_count", "invoices")
    exceptions = _first(working, "exceptions", "exception_count")
    pairs = []
    if rows is not None:
        pairs.append(("Invoice rows", len(rows) if isinstance(rows, (list, tuple)) else rows))
    if exceptions is not None:
        pairs.append(("Exceptions", len(exceptions) if isinstance(exceptions, (list, tuple)) else exceptions))
    for currency, amount in (control_totals or {}).items():
        pairs.append((f"{currency} control total", _money(currency, amount)))
    if not pairs and not sources:
        return ""
    return (
        '<details class="ledger-detail"><summary>Workings and source exports</summary>'
        f'<div class="panel">{_paired(pairs)}{_evidence(sources)}</div></details>'
    )


def _report_id(value: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
    if not slug or slug != value or len(slug) > 64:
        suffix = sha256(value.encode("utf-8")).hexdigest()[:8]
        slug = f"{slug[:55] or 'report'}-{suffix}"
    return "client-" + slug


def _overview(clients) -> str:
    cards = []
    for client_id, client in clients:
        checks = client.get("checks", [])
        failed = sum(item.get("ok") is False for item in checks)
        change = client.get("changes", {})
        overdue = "".join(
            f'<span class="overdue">{_text(_money(currency, item.get("overdue_balance")))}</span>'
            for currency, item in client.get("ageing", {}).items()
        ) or '<span class="empty">Unavailable</span>'
        overdue_evidence = [
            evidence for item in client.get("ageing", {}).values()
            for evidence in item.get("evidence", [])
        ]
        check_status = (
            f'<span class="badge status-fail">{failed} failed {"check" if failed == 1 else "checks"}</span>'
            if failed else (
                '<span class="badge status-pass">Checks passed</span>' if checks else
                '<span class="badge status-neutral">No checks</span>'
            )
        )
        counts = _change_chips(change.get("counts", {}), compact=True)
        if change.get("unchanged"):
            counts = '<p class="subtitle">No change since last run.</p>'
        elif change.get("first_run"):
            counts = '<p class="subtitle">First run</p>' + counts
        cards.append(
            f'<article class="client-card"><div class="client-meta"><h3>{_text(client.get("name"))}</h3>'
            f'{check_status}</div><div>{overdue}<span class="overdue-label">overdue</span></div>'
            f'{_evidence(overdue_evidence)}{counts}'
            f'<a class="button-link" href="#{client_id}">View weekly report</a></article>'
        )
    content = f'<div class="client-grid">{"".join(cards)}</div>' if cards else '<p class="empty">No client reports are available.</p>'
    return f'<section id="overview" class="overview" data-view><h2>All clients</h2>{content}</section>'


def _client_section(client_id, client, report_dir, standalone=False) -> str:
    link = ('<a href="index.html">All clients</a>' if standalone else
            f'<a href="{client_id}.html">Open standalone report</a>')
    content = (
        f'<div class="client-header"><div><h2>{_text(client.get("name"))}</h2>'
        f'<p class="subtitle">As of {_text(client.get("as_of"))}</p></div>{link}</div>'
    )
    content += _changes(client.get("changes", {}))
    content += _calls(client.get("calls", {}))
    content += _drafts(client.get("drafts", []))
    content += _checks(client.get("checks", []))
    content += _ageing(client.get("ageing", {}), client.get("dso", {}), client.get("statements", []), report_dir)
    if client.get("cash") is not None:
        content += _cash(client["cash"])
    content += _exceptions(client.get("exceptions", []))
    content += _workings(client)
    view = "" if standalone else " data-view"
    return f'<section class="client-report" id="{client_id}"{view}>{content}</section>'


def render_report(report_dir: Path, run: dict) -> Path:
    """Write the weekly overview and portable per-client report pages."""
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    assets = files(__package__) / "templates"
    template = Template((assets / "dashboard.html").read_text(encoding="utf-8"))
    style = (assets / "dashboard.css").read_text(encoding="utf-8")
    script = (assets / "dashboard.js").read_text(encoding="utf-8")
    date = _text(run.get("as_of"))
    badge = '<span class="badge sample-badge">Sample data</span>' if run.get("sample") else ""
    clients = [(_report_id(str(client["id"])), client) for client in run.get("clients", [])]

    def save(path, content, navigation="", use_script=False, context=""):
        document = template.substitute(
            title=f"Receivables · week of {date}",
            style=style,
            badge=badge,
            date=date,
            context=context,
            navigation=navigation,
            content=content,
            script=f"<script>{script}</script>" if use_script else "",
        )
        atomic_write(path, document)

    fragments = [_overview(clients)]
    links = ['<a href="#overview" data-view-link>All clients</a>']
    for client_id, client in clients:
        fragments.append(_client_section(client_id, client, report_dir))
        links.append(f'<a href="#{client_id}" data-view-link>{_text(client.get("name"))}</a>')
        save(report_dir / f"{client_id}.html", _client_section(client_id, client, report_dir, standalone=True))

    index = report_dir / "index.html"
    nav = '<nav class="shell report-nav" aria-label="Client reports">' + "".join(links) + "</nav>"
    save(index, "\n".join(fragments), nav, use_script=True,
         context="<p>Changes, collection priorities, draft decisions and the checks behind them.</p>")
    return index
