import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from receivables import cash_application, checks, tieout


TEST_DIR = Path(__file__).resolve().parent


def invoice(number, amount, *, customer="Studio", currency="USD", row=2, due_date="2026-11-16"):
    return {
        "number": number, "customer": customer, "amount_due": Decimal(amount),
        "currency": currency, "evidence": [f"ledger.csv:{row}"], "due_date": due_date,
    }


def snapshot(*invoices, exceptions=None, control=None):
    totals = {}
    for inv in invoices:
        key = inv["currency"]
        totals[key] = totals.get(key, Decimal("0.00")) + inv["amount_due"]
    return {
        "invoices": list(invoices), "exceptions": exceptions or [],
        "control_totals": totals if control is None else control,
        "as_of": "2026-12-01", "sources": [{"file": "ledger.csv"}],
    }


class ControlsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".controls-", dir=TEST_DIR)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def create(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8", newline="")
        return path

    def test_gl_tie_matches_with_decimal_tolerance(self):
        ledger = snapshot(invoice("INV-1", "100.10"), invoice("CR-2", "-23.04", row=3))
        gl = self.create("gl.csv", "account,balance\n1100,77.07\n")
        report = tieout.reconcile_gl(gl, ledger)
        usd = report["by_currency"]["USD"]
        self.assertTrue(report["ok"])
        self.assertEqual(usd["actual"], Decimal("77.06"))
        self.assertEqual(usd["difference"], Decimal("-0.01"))
        self.assertEqual(usd["evidence"], ["ledger.csv:2", "ledger.csv:3", f"{gl}:2"])
        control = next(row for row in checks.evaluate(ledger, gl=report) if row["id"] == "GL_TIE_OUT")
        self.assertTrue(control["ok"])

    def test_gl_tie_fails_for_offsetting_differences_and_missing_currencies(self):
        ledger = snapshot(invoice("INV-1", "100.25"), invoice("INV-2", "99.75", currency="GBP", row=3))
        gl = self.create("gl.csv", "account,balance,currency\n1100,100.00,USD\n1200,100.00,GBP\n")
        report = tieout.reconcile_gl(gl, ledger)
        self.assertFalse(report["ok"])
        self.assertEqual(report["by_currency"]["USD"]["difference"], Decimal("0.25"))
        self.assertEqual(report["by_currency"]["GBP"]["difference"], Decimal("-0.25"))
        gl = self.create("gl.csv", "account,balance\n1100,200.00\n")
        report = tieout.reconcile_gl(gl, ledger)
        self.assertFalse(report["ok"])
        self.assertEqual(report["errors"][0]["evidence"], [f"{gl}:2"])
        self.assertIsNone(report["by_currency"]["USD"]["expected"])

    def test_supplied_gl_credits_are_never_ignored(self):
        ledger = snapshot(invoice("INV-1", "100.00"), invoice("CR-2", "-40.00", row=3))
        gl = self.create("gl.csv", "account,balance\n1100,100.00\n")
        self.assertFalse(tieout.reconcile_gl(gl, ledger)["ok"])

    def test_empty_ledger_with_configured_currency_ties_at_zero(self):
        ledger = snapshot()
        ledger["configured_currency"] = "USD"
        gl = self.create("gl.csv", "account,balance\n1100,0.00\n")
        self.assertTrue(tieout.reconcile_gl(gl, ledger)["ok"])

    def test_currency_checks_detect_dropped_and_unidentified_records(self):
        ledger = snapshot(
            invoice("INV-1", "12.00"),
            invoice("INV-2", "10.00", currency="GBP", row=3, due_date=None),
            invoice("INV-3", "5.00", currency="UNKNOWN", row=4),
            exceptions=[{"code": "duplicate_row", "evidence": ["ledger.csv:6"]}],
            control={"USD": Decimal("12.00"), "GBP": Decimal("9.00")},
        )
        results = {row["id"]: row for row in checks.evaluate(ledger)}
        self.assertFalse(results["AR_TOTAL_TIES"]["ok"])
        self.assertEqual(results["AR_TOTAL_TIES"]["difference"], {"GBP": Decimal("1.00"), "USD": Decimal("0.00")})
        self.assertEqual(results["NO_DUPLICATES"]["evidence"], ["ledger.csv:6"])
        self.assertEqual(results["DUE_DATES_PRESENT"]["evidence"], ["ledger.csv:3"])
        self.assertFalse(results["CURRENCY_GROUPED"]["ok"])
        self.assertEqual(results["CURRENCY_GROUPED"]["evidence"], ["ledger.csv:4"])

    def test_split_partial_and_unapplied_deposits(self):
        ledger = snapshot(
            invoice("INV-1", "40"), invoice("INV-2", "75", row=3), invoice("INV-3", "23", row=4),
        )
        path = self.create(
            "deposits.csv",
            "date,payer,amount,reference\n"
            "2026-11-28,Studio,115,settlement without invoice references\n"
            "2026-11-29,Studio,8,paid toward INV-3\n"
            "2026-11-30,Unknown payer,13,bank trace\n",
        )
        result = cash_application.apply_deposits(path, ledger)
        split, partial, open_deposit = result["deposits"]
        self.assertEqual([(item["invoice"], item["amount"]) for item in split["allocations"]], [
            ("INV-1", Decimal("40.00")), ("INV-2", Decimal("75.00")),
        ])
        self.assertEqual(partial["allocations"][0]["amount"], Decimal("8.00"))
        self.assertEqual(partial["allocations"][0]["evidence"], [f"{path}:3", "ledger.csv:4"])
        self.assertEqual(open_deposit["unapplied"], Decimal("13.00"))
        self.assertEqual(result["totals"]["USD"]["applied"], Decimal("123.00"))
        self.assertEqual(result["open_queue"][0]["deposit_id"], open_deposit["id"])
        cash_check = next(row for row in checks.evaluate(ledger, cash=result) if row["id"] == "DEPOSITS_APPLIED")
        self.assertTrue(cash_check["ok"])
        result["open_queue"].clear()
        self.assertFalse(checks.evaluate(ledger, cash=result)[-1]["ok"])

    def test_ambiguous_subsets_and_currency_do_not_apply(self):
        ledger = snapshot(
            invoice("INV-A", "20"), invoice("INV-B", "30", row=3),
            invoice("INV-C", "15", row=4), invoice("INV-D", "35", row=5),
            invoice("INV-E", "50", row=6, currency="GBP"),
        )
        path = self.create(
            "deposits.csv",
            "date,payer,amount,reference,currency\n"
            "2026-11-28,Studio,50,bank,USD\n"
            "2026-11-29,Studio,50,bank,\n",
        )
        result = cash_application.apply_deposits(path, ledger)
        self.assertEqual([item["allocations"] for item in result["deposits"]], [[], []])
        self.assertEqual([item["currency"] for item in result["open_queue"]], ["USD", "UNKNOWN"])
        self.assertNotIn("UNKNOWN", result["totals"])
        self.assertTrue(checks.evaluate(ledger, cash=result)[-1]["ok"])

    def test_confirmed_partial_application_is_bounded(self):
        ledger = snapshot(invoice("INV-1", "40.00"))
        path = self.create("deposits.csv", "date,payer,amount,reference\n2026-11-28,Unknown,19,bank\n")
        original = cash_application.apply_deposits(path, ledger)
        identifier = original["deposits"][0]["id"]
        manual = {
            "deposit_id": identifier, "customer": "Studio", "invoice": "INV-1",
            "amount": "20", "reviewer": "Controller",
        }
        self.assertFalse(cash_application.apply_deposits(path, ledger, manual=[manual])["ok"])
        manual["amount"] = "18"
        result = cash_application.apply_deposits(path, ledger, manual=[manual])
        self.assertEqual(result["deposits"][0]["applied"], Decimal("18.00"))
        self.assertEqual(result["open_queue"][0]["amount"], Decimal("1.00"))
        self.assertTrue(checks.evaluate(ledger, cash=result)[-1]["ok"])

    def test_formula_safe_exception_csv_with_source_unchanged(self):
        destination = self.root / "exceptions.csv"
        items = [{
            "code": "duplicate", "invoice": "+12345", "customer": "=1+1",
            "detail": "-123", "evidence": ["@file.csv:2"],
        }]
        checks.write_exceptions(destination, items)
        with destination.open(encoding="utf-8", newline="") as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row["invoice"], "'+12345")
        self.assertEqual(row["customer"], "'=1+1")
        self.assertEqual(row["detail"], "'-123")
        self.assertEqual(row["evidence"], "'@file.csv:2")
        self.assertEqual(items[0]["customer"], "=1+1")

    def test_unreadable_deposit_remains_visible_and_fails_control(self):
        ledger = snapshot(invoice("INV-1", "10.00"))
        path = self.create("deposits.csv", "date,payer,amount,reference\n2026-11-28,Studio,N/A,bank\n")
        report = cash_application.apply_deposits(path, ledger)
        self.assertIsNone(report["open_queue"][0]["amount"])
        self.assertEqual(report["errors"][0]["evidence"], [f"{path}:2"])
        self.assertFalse(checks.evaluate(ledger, cash=report)[-1]["ok"])

    def test_evidence_uses_physical_starting_line(self):
        source = self.create(
            "deposits.csv",
            'date,payer,amount,reference\n2026-11-30,"Long\nSupplier",10,first\n'
            '2026-12-01,Studio,5,second\n',
        )
        result = cash_application.apply_deposits(source, snapshot(invoice("INV-1", "50")))
        self.assertEqual([item["evidence"] for item in result["deposits"]], [[f"{source}:2"], [f"{source}:4"]])


if __name__ == "__main__":
    unittest.main()
