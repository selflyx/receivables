"""Load local invoice exports and record how each balance was derived."""

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .money import UNKNOWN, ZERO, currency_code, fmt, parse_money, row_evidence

FIELD_ALIASES = {
    "customer": ("contactname", "contact", "customer", "customerfullname", "customername",
                 "name", "client", "customerref", "billingname"),
    "email": ("emailaddress", "email", "customeremail", "billemail", "contactemail"),
    "number": ("invoicenumber", "invoiceno", "invoicenum", "num", "no", "number",
               "docnumber", "docnum", "reference", "invoice", "transactionnumber"),
    "issue_date": ("invoicedate", "date", "issuedate", "txndate", "transactiondate", "createddate"),
    "due_date": ("duedate", "datedue"),
    "total": ("total", "invoicetotal", "amount", "totalamt", "totalamount", "gross", "invoiceamount"),
    "amount_due": ("amountdue", "invoiceamountdue", "due", "openbalance", "balance",
                   "outstanding", "remaining", "amountoutstanding"),
    "currency": ("currency", "currencycode", "currencyref"),
    "status": ("status", "invoicestatus"),
    "paid_date": ("fullypaidondate", "paiddate", "datepaid", "paymentdate"),
}

JSON_PATHS = {
    "customer": ("Contact.Name", "contact.name", "CustomerRef.name", "customerRef.name",
                 "contactName", "customer", "ContactName"),
    "email": ("Contact.EmailAddress", "contact.emailAddress", "BillEmail.Address",
              "billEmail.address", "EmailAddress", "emailAddress", "email"),
    "number": ("InvoiceNumber", "invoiceNumber", "DocNumber", "docNumber", "Reference", "number"),
    "issue_date": ("DateString", "Date", "date", "TxnDate", "txnDate", "InvoiceDate", "invoiceDate"),
    "due_date": ("DueDateString", "DueDate", "dueDate", "due_date"),
    "total": ("Total", "total", "TotalAmt", "totalAmt"),
    "amount_due": ("AmountDue", "amountDue", "Balance", "balance"),
    "currency": ("CurrencyCode", "currencyCode", "CurrencyRef.value", "currencyRef.value"),
    "status": ("Status", "status"),
    "paid_date": ("FullyPaidOnDate", "fullyPaidOnDate"),
}

_DATE_PATTERNS = (
    "%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y",
    "%d-%b-%Y", "%d-%B-%Y",
)
_NUMERIC_DATE = re.compile(r"^\s*(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})\s*$")
_LEGACY_DATE = re.compile(r"^/Date\((-?\d+)(?:[+\-]\d{4})?\)/$")
_WRAPPERS = ("Invoices", "invoices", "items", "data", "results", "QueryResponse", "Invoice")
_SETTLED = {"paid", "closed", "fullypaid", "fully paid"}


def norm_key(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def clean_text(value: object, limit: int = 200) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value)).strip()
    return re.sub(r"\s+", " ", text)[:limit]


def parse_date(value: object, order: str = "dmy") -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    value = str(value).strip()
    if match := _LEGACY_DATE.fullmatch(value):
        try:
            return (datetime(1970, 1, 1) + timedelta(milliseconds=int(match.group(1)))).date()
        except OverflowError:
            return None
    text = value.split("T", 1)[0].replace(",", "")
    match = _NUMERIC_DATE.fullmatch(text)
    if match:
        a, b, c = map(int, match.groups())
        if len(match.group(1)) == 4:
            year, month, day = a, b, c
        else:
            year = c + 2000 if c < 100 else c
            day, month = (a, b) if order == "dmy" else (b, a)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    for pattern in _DATE_PATTERNS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def detect_date_order(values) -> str | None:
    dmy = mdy = False
    for value in values:
        if not (match := _NUMERIC_DATE.fullmatch(str(value).strip())) or len(match.group(1)) == 4:
            continue
        dmy |= int(match.group(1)) > 12
        mdy |= int(match.group(2)) > 12
    if dmy == mdy:
        return None
    return "dmy" if dmy else "mdy"


def map_columns(columns) -> dict:
    available = [(column, norm_key(column)) for column in columns if column is not None]
    mapping = {}
    used = set()
    for field, aliases in FIELD_ALIASES.items():
        for column, key in available:
            if column not in used and (key in aliases or key == norm_key(field)):
                mapping[field] = column
                used.add(column)
                break
    return mapping


def _path_value(record: dict, path: str):
    value = record
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _pick(record: dict, field: str, columns: dict):
    for path in JSON_PATHS[field]:
        value = _path_value(record, path)
        if value not in (None, "") and not isinstance(value, (list, dict)):
            return value
    return record.get(columns.get(field))


def _table_records(rows):
    """Find a report header and attach starting row numbers to nonempty records."""
    columns = None
    for row, values in rows:
        if not any(value not in ("", None) for value in values):
            continue
        if columns is None:
            header = [str(value or "").strip() for value in values]
            mapping = map_columns(header)
            if len(mapping) >= 2 and ("amount_due" in mapping or "total" in mapping):
                columns = header
            continue
        if any(value not in ("", None) for value in values[len(columns):]):
            raise ValueError(f"Row {row} contains data beyond the header. Quote amounts containing commas.")
        yield row, dict(zip(columns, values))
    if columns is None:
        raise ValueError("No invoice header found. Include recognised invoice and balance columns.")


def _csv_rows(text):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    while True:
        row = reader.line_num + 1
        try:
            values = next(reader)
        except StopIteration:
            return
        yield row, values


def _xlsx_rows(data):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("Reading XLSX requires the optional xlsx extra.") from exc
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        if workbook.active is None:
            raise ValueError("The XLSX file has no active sheet.")
        yield from enumerate(workbook.active.iter_rows(values_only=True), 1)
    finally:
        workbook.close()


def _reject_json_constant(value: str):
    raise ValueError(f"Non-finite JSON number: {value}")


def _json_rows(text):
    payload = json.loads(text, parse_float=Decimal, parse_constant=_reject_json_constant)
    while isinstance(payload, dict):
        wrapper = next((key for key in _WRAPPERS if isinstance(payload.get(key), (list, dict))), None)
        if wrapper is None:
            break
        payload = payload[wrapper]
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        raise ValueError("Invoice JSON must contain invoice objects.")
    for position, value in enumerate(payload, 1):
        if not isinstance(value, dict):
            raise ValueError(f"Invoice JSON record {position} is not an object.")
        yield position, value


def load_records(path: Path, data: bytes | None = None) -> list:
    """Read original row locations (physical rows for CSV/XLSX, record order for JSON)."""
    data = path.read_bytes() if data is None else data
    if path.suffix.lower() == ".xlsx":
        return list(_table_records(_xlsx_rows(data)))
    text = data.decode("utf-8-sig")
    if path.suffix.lower() == ".json" or text.lstrip().startswith(("[", "{")):
        return list(_json_rows(text))
    return list(_table_records(_csv_rows(text)))


def _exception(code, detail, invoice, customer, evidence):
    return {"code": code, "invoice": invoice, "customer": customer,
            "detail": detail, "evidence": list(evidence)}


def normalize(records, as_of: date, source: str, *, currency=None, date_order=None):
    exceptions = []
    invoices = []
    maps = [map_columns(record) for _, record in records]
    order = date_order or detect_date_order(
        _pick(record, field, mapping)
        for (_, record), mapping in zip(records, maps)
        for field in ("issue_date", "due_date", "paid_date")
    ) or "dmy"
    for (row, record), mapping in zip(records, maps):
        def pick(field):
            return _pick(record, field, mapping)

        raw_number = clean_text(pick("number"), 120)
        customer = clean_text(pick("customer"), 200)
        evidence = [f"{source}:{row}"]
        if not raw_number and (customer.lower() == "total" or customer.lower().startswith(("total ", "subtotal "))):
            # Report subtotal rows are not invoice records.
            continue
        number = raw_number or f"row-{row}"
        email = clean_text(pick("email"), 254)
        issue = parse_date(pick("issue_date"), order)
        due = parse_date(pick("due_date"), order)
        paid = parse_date(pick("paid_date"), order)
        total = parse_money(pick("total"))
        raw_due = pick("amount_due")
        amount_due = parse_money(raw_due)
        status = clean_text(pick("status"), 40)
        code = currency_code(pick("currency"), currency)

        def flag(exception_id, text):
            exceptions.append(_exception(exception_id, text, number, customer, evidence))

        if not raw_number:
            flag("missing_invoice_number", "No invoice number. This row is identified by its source position.")
        if not customer:
            flag("missing_customer", "No customer name on the export row.")
            customer = "(unnamed)"
        if not email:
            flag("missing_email", "No email address. Use a call or confirm the address before drafting.")
        if due is None:
            flag("missing_due_date", "No readable due date. Kept in unknown ageing and excluded from late fees.")
        if issue is None:
            flag("missing_issue_date", "No readable issue date. Excluded from DSO credit sales.")
        if code == UNKNOWN:
            flag("missing_currency", "Currency is missing or invalid. Kept as evidence, outside monetary totals.")
        if amount_due is None and (raw_due is None or str(raw_due).strip() == ""):
            settled = status.casefold() in _SETTLED or paid is not None
            if settled or total is not None:
                amount_due = ZERO if settled else total
                basis = "paid evidence set the balance to zero" if settled else "used the invoice total"
                flag("assumed_amount_due", f"No exported amount due. {basis.capitalize()}.")
        if amount_due is None:
            flag("unreadable_amount", "Amount due was unreadable. Excluded from all totals.")
            continue
        if amount_due < ZERO:
            flag("negative_amount", f"Credit balance of {fmt(amount_due)}.")
        if due and issue and due < issue:
            flag("due_before_issue", "The due date is earlier than the issue date.")
        invoices.append({
            "number": number,
            "customer": customer,
            "email": email,
            "issue_date": issue.isoformat() if issue else None,
            "due_date": due.isoformat() if due else None,
            "currency": code,
            "total": total,
            "amount_due": amount_due,
            "status": status,
            "paid_date": paid.isoformat() if paid else None,
            "days_overdue": (as_of - due).days if due else None,
            "evidence": evidence,
            "number_from_source": bool(raw_number),
        })
    if not invoices and not exceptions:
        exceptions.append(_exception("no_rows", "No invoice rows in the export.", "", "", [f"{source}:1"]))
    return invoices, exceptions, order


def invoice_key(invoice: dict) -> tuple[str, str]:
    if not invoice.get("number_from_source", True):
        return invoice["customer"], "|".join(invoice["evidence"])
    return invoice["customer"], invoice["number"]


def snapshot(paths, as_of: date, *, currency=None, date_order=None) -> dict:
    """Read and fingerprint each export once; keep the first customer/invoice row."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    if date_order not in (None, "dmy", "mdy"):
        raise ValueError("Date order must be dmy or mdy.")
    if currency and currency_code(currency) == UNKNOWN:
        raise ValueError("Configured currency must be a three-letter code.")
    invoices, exceptions, sources, orders = [], [], [], []
    controls = defaultdict(lambda: ZERO)
    seen = {}
    for item in paths:
        path = Path(item)
        source = str(path)
        try:
            raw = path.read_bytes()
            records = load_records(path, raw)
        except (ValueError, OSError, UnicodeError, csv.Error) as exc:
            raise ValueError(f"{source}: {exc}") from exc
        except Exception as exc:
            if path.suffix.lower() == ".xlsx":
                raise ValueError(f"{source}: could not read XLSX ({exc})") from exc
            raise
        sources.append({"file": source, "sha256": hashlib.sha256(raw).hexdigest()})
        rows, flags, order = normalize(records, as_of, source, currency=currency, date_order=date_order)
        orders.append(order)
        exceptions.extend(flags)
        for invoice in rows:
            key = invoice_key(invoice)
            original = seen.get(key)
            if original is not None:
                exceptions.append(_exception(
                    "duplicate_row", "Repeated customer and invoice number. Kept the first row.",
                    invoice["number"], invoice["customer"], original["evidence"] + invoice["evidence"],
                ))
                continue
            if invoice["currency"] != UNKNOWN:
                controls[invoice["currency"]] += invoice["amount_due"]
            seen[key] = invoice
            invoices.append(invoice)
    if not sources:
        raise ValueError("Provide at least one invoice export.")
    return {
        "as_of": as_of.isoformat(),
        "configured_currency": currency_code(currency) if currency else None,
        "date_order": orders[0] if len(set(orders)) == 1 else "mixed",
        "sources": sources, "invoices": invoices, "exceptions": exceptions,
        "control_totals": dict(sorted(controls.items())),
    }


def open_items(snap: dict) -> list[dict]:
    return [row for row in snap["invoices"] if row["amount_due"] != ZERO]


def workings(snap: dict) -> dict:
    rows = open_items(snap)
    return {
        "as_of": snap["as_of"], "sources": snap["sources"],
        "date_order": snap["date_order"], "invoice_count": len(snap["invoices"]),
        "open_items": len(rows), "control_totals": snap["control_totals"],
        "exceptions": len(snap["exceptions"]), "evidence": row_evidence(rows),
        "unassigned_currency_evidence": row_evidence(row for row in rows if row["currency"] == UNKNOWN),
    }
