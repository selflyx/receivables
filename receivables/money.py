"""Decimal money, evidence, and safe display helpers."""

import hashlib
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from html import escape

CENTS = Decimal("0.01")
ZERO = Decimal("0.00")
UNKNOWN = "UNKNOWN"
_CURRENCY_CODE = re.compile(r"^[A-Z]{3}$")
_AMOUNT = re.compile(r"^[+\-]?(?:\d[\d.,' ]*|[.,]\d+)$")
_CURRENCY_PREFIX = re.compile(r"^(?:[A-Za-z]{3}\s+|[£€¥₹₩$]+)\s*")
_CURRENCY_SUFFIX = re.compile(r"(?:\s+[A-Za-z]{3}|[£€¥₹₩$]+)$")
_MARKDOWN = re.compile(r"""([\\*_\x60\[\](){}#!|~+=.\-])""")
_LEADING_CONTROL = re.compile(r"^[\s\x00-\x20\x7f\u200b\ufeff]+")


def cents(value: Decimal) -> Decimal:
    """Round a finite amount to cents, independently of workbook float behavior."""
    with localcontext() as context:
        context.prec = max(context.prec, value.adjusted() + 3)
        return value.quantize(CENTS, rounding=ROUND_HALF_UP)


def parse_money(value: object) -> Decimal | None:
    """Parse an export amount with signed, accounting, and localised separators."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    else:
        text = (str(value).strip().replace("\u2212", "-")
                .replace("\u00a0", " ").replace("\u202f", " ").replace("\u2019", "'"))
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1].strip()
        if text.endswith("-"):
            negative = True
            text = text[:-1].rstrip()
        lead = ""
        if text and text[0] in ("-", "+"):
            lead, text = text[0], text[1:].lstrip()
        text = lead + _CURRENCY_SUFFIX.sub("", _CURRENCY_PREFIX.sub("", text)).strip()
        if not _AMOUNT.fullmatch(text):
            return None
        if " " in text or "'" in text:
            if re.search(r"[ '](?!\d{3}(?:[ '.,]|$))", text):
                return None
            text = text.replace(" ", "").replace("'", "")
        if "," in text and "." in text:
            decimal_sep = "." if text.rfind(".") > text.rfind(",") else ","
            thousands = "," if decimal_sep == "." else "."
            whole, fractional = text.rsplit(decimal_sep, 1)
            if not _grouped(whole, thousands) or not fractional.isdigit():
                return None
            text = whole.replace(thousands, "") + "." + fractional
        elif "," in text:
            whole, fractional = text.rsplit(",", 1)
            if "," not in whole and len(fractional) == 2:
                text = whole + "." + fractional
            elif _grouped(text, ","):
                text = text.replace(",", "")
            else:
                return None
        try:
            amount = Decimal(text)
        except InvalidOperation:
            return None
        if negative:
            amount = -abs(amount)
    if not amount.is_finite():
        return None
    try:
        return cents(amount)
    except InvalidOperation:
        return None


def _grouped(value: str, separator: str) -> bool:
    return bool(re.fullmatch(r"[+\-]?\d{1,3}(?:" + re.escape(separator) + r"\d{3})+", value))


def currency_code(value: object, fallback: str | None = None) -> str:
    code = str(value or fallback or "").strip().upper()
    return code if _CURRENCY_CODE.fullmatch(code) else UNKNOWN


def fmt(amount: Decimal | str | int | None) -> str:
    return "" if amount is None else format(Decimal(amount), ",.2f")


def safe_csv_cell(value: object) -> str:
    """Make a spreadsheet cell literal, including leading-whitespace formulas."""
    text = "" if value is None else str(value)
    leading = _LEADING_CONTROL.sub("", text)
    if leading.startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def escape_markdown(value: object) -> str:
    """Keep export text inert in headings, tables, links, and inline HTML."""
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ")
    return _MARKDOWN.sub(r"\\\1", escape(text, quote=True))


def stable_slug(name: str, currency: str = "") -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "customer"
    identity = name.encode("utf-8") + b"\x00" + currency.encode("utf-8")
    suffix = hashlib.sha256(identity).hexdigest()[:16]
    return f"{stem[:52]}-{suffix}"


def row_evidence(rows) -> list[str]:
    """Deduplicate source references without changing their order."""
    return list(dict.fromkeys(ref for row in rows for ref in row.get("evidence", ())))
