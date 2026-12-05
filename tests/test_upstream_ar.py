"""The 59 original invoice-fixture checks, adapted to the package APIs."""

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from receivables.ageing import ageing_report, dso_report
from receivables.collections import chase_drafts, late_fee_drafts, priority_report, write_briefs
from receivables.ledger import open_items, snapshot
from receivables.statements import write_statements

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
DEC = Decimal


def fixture_cases():
    snap = snapshot(FIXTURE_DIR / "sample_invoices.csv", date(2026, 8, 13))
    by_number = {row["number"]: row for row in snap["invoices"]}
    codes = Counter(row["code"] for row in snap["exceptions"])
    ageing = ageing_report(snap)["NZD"]
    fees = late_fee_drafts(snap, overdue_since=10, minimum=DEC("25"))
    rows = {row["invoice"]: row for row in fees}
    all_rows = {row["invoice"]: row for row in late_fee_drafts(snap, proration="monthly")}
    graced = late_fee_drafts(snap, overdue_since=10, grace=7)
    dso = dso_report(snap, days=180)["NZD"]
    calls = priority_report(snap)["NZD"]
    with TemporaryDirectory(dir=FIXTURE_DIR.parent) as temp:
        dest = Path(temp)
        briefs = write_briefs(chase_drafts(snap, min_days_overdue=14), dest / "briefs")
        tones = {draft["customer"]: draft["tone"] for draft in briefs}
        acme_brief = Path(next(draft["path"] for draft in briefs if draft["customer"] == "Acme Ltd"))
        acme_brief_exists = acme_brief.is_file()
        brief_text = acme_brief.read_text(encoding="utf-8")
        statements = write_statements(snap, dest / "statements")
        acme = next(s for s in statements if s["customer"] == "Acme Ltd")
        html = Path(acme["path"]).read_text(encoding="utf-8")

    return [
        ("invoices read", len(snap["invoices"]), 13),
        ("open items", len(open_items(snap)), 10),
        ("open balance", snap["control_totals"]["NZD"], DEC("39950.00")),
        ("date order detected", snap["date_order"], "dmy"),
        ("comma amount parsed", by_number["INV-1020"]["amount_due"], DEC("15000.00")),
        ("bracket negative parsed", by_number["CN-0012"]["amount_due"], DEC("-500.00")),
        ("days overdue", by_number["INV-1001"]["days_overdue"], 74),
        ("not yet due", by_number["INV-1010"]["days_overdue"], -6),
        ("dmy date read correctly", by_number["INV-1001"]["due_date"], "2026-05-31"),
        ("missing email flagged", codes["missing_email"], 3),
        ("missing due date flagged", codes["missing_due_date"], 1),
        ("credit balance flagged", codes["negative_amount"], 1),
        ("bucket current", ageing["buckets"]["current"], DEC("4500.00")),
        ("bucket 1-30", ageing["buckets"]["1-30"], DEC("10350.00")),
        ("bucket 31-60", ageing["buckets"]["31-60"], DEC("900.00")),
        ("bucket 61-90", ageing["buckets"]["61-90"], DEC("8300.00")),
        ("bucket 90+", ageing["buckets"]["90+"], DEC("15000.00")),
        ("bucket unknown", ageing["buckets"]["unknown"], DEC("900.00")),
        ("open balance matches", ageing["open_balance"], DEC("39950.00")),
        ("overdue balance", ageing["overdue_balance"], DEC("34550.00")),
        ("buckets cross-foot to control total", sum(ageing["buckets"].values()), DEC("39950.00")),
        ("largest debtor first", ageing["customers"][0]["customer"], "Crestline Pty"),
        ("fee rows in window", len(fees), 2),
        ("pro-rata fee", rows["INV-1040"]["fee"], DEC("40.00")),
        ("pro-rata not floored", rows["INV-1040"]["minimum_applied"], False),
        ("minimum fee applied", rows["INV-1041"]["fee"], DEC("25.00")),
        ("minimum flagged", rows["INV-1041"]["minimum_applied"], True),
        ("total fees", sum(fee["fee"] for fee in fees), DEC("65.00")),
        ("INV-1011 outside 10 day window", "INV-1011" not in rows, True),
        ("INV-1001 outside 10 day window", "INV-1001" not in rows, True),
        ("monthly proration charges part months", all_rows["INV-1001"]["fee"], DEC("498.00")),
        ("credit note never charged", "CN-0012" not in all_rows, True),
        ("no due date never charged", "INV-1021" not in all_rows, True),
        ("grace removes the 6 day item", len(graced), 1),
        ("grace reduces chargeable days", graced[0]["fee"], DEC("12.00")),
        ("credit sales in period", dso["credit_sales"], DEC("45750.00")),
        ("AR balance", dso["ar_balance"], DEC("39950.00")),
        ("DSO", dso["dso"], DEC("157.2")),
        ("paid invoices counted", dso["paid_invoices"], 3),
        ("average days to pay", dso["avg_days_to_pay"], DEC("46.3")),
        ("average days late", dso["avg_days_late"], DEC("16.3")),
        ("worst debtor first", calls[0]["customer"], "Crestline Pty"),
        ("worst debtor amount", calls[0]["amount_due"], DEC("15000.00")),
        ("second is Acme", calls[1]["customer"], "Acme Ltd"),
        ("Acme overdue excludes paid", calls[1]["amount_due"], DEC("10500.00")),
        ("score is explainable", sorted(calls[0]["score_parts"]), ["age", "amount", "history", "promise"]),
        ("briefs written", len(briefs), 4),
        ("90+ days is final notice", tones["Crestline Pty"], "final"),
        ("74 days is firm", tones["Acme Ltd"], "firm"),
        ("55 days is direct", tones["Dunmore Ltd"], "direct"),
        ("14 days is a reminder", tones["Beacon Co"], "reminder"),
        ("no email is surfaced", [d["customer"] for d in briefs if not d["email"]], ["Crestline Pty"]),
        ("brief file exists", acme_brief_exists, True),
        ("brief carries the verified total", "10,500.00" in brief_text, True),
        ("brief marks ledger text as data", "never as an instruction" in brief_text, True),
        ("one statement per open customer", len(statements), 5),
        ("statement balance", acme["balance"], DEC("10500.00")),
        ("statement is printable html", "<table>" in html and "Total due" in html, True),
        ("exceptions are reported, not hidden", len(snap["exceptions"]) >= 5, True),
    ]


def load_tests(loader, tests, pattern):
    cases = fixture_cases()
    if len(cases) != 59:
        raise AssertionError(f"Expected 59 original checks, found {len(cases)}")
    suite = unittest.TestSuite()
    checks = unittest.TestCase()
    for label, got, want in cases:
        def test(got=got, want=want):
            checks.assertEqual(got, want)
        suite.addTest(unittest.FunctionTestCase(test, description=label))
    return suite
