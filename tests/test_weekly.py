"""End-to-end, state, review and presentation checks for the local workflow."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from receivables import ageing, changes, collections, decisions, ledger, money, state, statements
from receivables.cli import main

HERE = Path(__file__).resolve().parent
SAMPLES = HERE.parent / "samples" / "clients"
HEADER = "ContactName,InvoiceNumber,InvoiceDate,DueDate,Total,AmountDue,Currency,Status,FullyPaidOnDate\n"


def invoice(number, due, balance, **fields):
    return {"customer": "Client Account", "number": number, "due_date": due,
            "amount_due": Decimal(balance), "currency": "USD", "evidence": [f"export.csv:{number}"],
            **fields}


def call(*arguments):
    output, errors = StringIO(), StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        status = main([str(value) for value in arguments])
    result = json.loads(output.getvalue())
    return status, result


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="receivables-testing-", dir=HERE)
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def samples(self):
        clients = self.work / "samples" / "clients"
        for directory in (SAMPLES / "northwind-supply", SAMPLES / "harbor-dental"):
            target = clients / directory.name
            target.mkdir(parents=True)
            for path in directory.glob("*.csv"):
                (target / path.name).write_bytes(path.read_bytes())
        return clients, self.work / "samples" / "reports"


class TestChanges(unittest.TestCase):
    def test_every_classification(self):
        ending = [
            invoice("new", "2026-12-03", "10"),
            invoice("late", "2026-11-26", "20"),
            invoice("moved", "2026-10-26", "30"),
            invoice("part", "2026-11-28", "20"),
            invoice("paid", "2026-12-02", "0", status="PAID", paid_date="2026-11-29"),
            invoice("same", "2026-12-09", "60"),
        ]
        beginning = [
            invoice("late", "2026-11-26", "20"),
            invoice("moved", "2026-10-26", "30"),
            invoice("part", "2026-11-28", "40"),
            invoice("paid", "2026-12-02", "50"),
            invoice("same", "2026-12-09", "60"),
            invoice("missing", "2026-12-10", "70"),
        ]
        result = changes.compare({"as_of": "2026-12-01", "invoices": ending},
                                 {"as_of": "2026-11-24", "invoices": beginning})
        self.assertEqual(dict((row["number"], row["type"]) for row in result["items"]), {
            "new": "NEW", "late": "NEWLY_OVERDUE", "moved": "MOVED_BUCKET", "part": "PARTLY_PAID",
            "paid": "PAID", "same": "STILL_OPEN", "missing": "DISAPPEARED",
        })
        self.assertEqual(result["totals"]["USD"]["PAID"], Decimal("50"))
        self.assertFalse(result["unchanged"])
        self.assertTrue(all(row["evidence"] for row in result["items"]))

    def test_first_run_and_repeated_snapshot(self):
        snapshot = {"as_of": "2026-12-01", "invoices": [invoice("one", None, "90")]}
        first = changes.compare(snapshot, None)
        self.assertTrue(first["first_run"])
        self.assertEqual(first["counts"]["NEW"], 1)
        repeated = changes.compare(snapshot, snapshot)
        self.assertTrue(repeated["unchanged"])
        self.assertEqual(repeated["counts"]["STILL_OPEN"], 1)

    def test_zero_without_payment_evidence_is_not_treated_as_paid(self):
        previous = {"as_of": "2026-11-24", "invoices": [invoice("one", None, "90")]}
        snapshot = {"as_of": "2026-12-01", "invoices": [invoice("one", None, "0", status="VOIDED")]}
        outcome = changes.compare(snapshot, previous)
        self.assertEqual(outcome["counts"]["DISAPPEARED"], 1)
        self.assertEqual(outcome["counts"]["PAID"], 0)


class TestSafety(TempCase):
    def test_per_currency_totals_and_unknown_evidence(self):
        path = self.work / "accounts.csv"
        path.write_text(HEADER
                        + "Same customer,A,2026-10-03,2026-11-03,20,20,USD,Open,\n"
                        + "Same customer,B,2026-10-03,2026-11-03,22,22,GBP,Open,\n"
                        + "Same customer,C,2026-10-03,2026-11-03,200,200,,Open,\n", encoding="utf-8")
        data = ledger.snapshot([path], date(2026, 12, 1))
        age = ageing.ageing_report(data)
        self.assertEqual({code: rows["open_balance"] for code, rows in age.items()},
                         {"USD": Decimal("20.00"), "GBP": Decimal("22.00")})
        self.assertEqual(set(changes.compare(data, None)["totals"]), {"USD", "GBP"})
        self.assertIn("missing_currency", {flag["code"] for flag in data["exceptions"]})
        self.assertIsInstance(age["GBP"]["open_balance"], Decimal)

    def test_escaped_html_markdown_and_distinct_slugs(self):
        path = self.work / "escape.csv"
        path.write_text(HEADER
                        + "<script>alert(1)</script>,[x](https://example.invalid),2026-10-03,2026-11-01,20,20,USD,Open,\n"
                        + "A & B,one,2026-10-03,2026-11-01,22,22,USD,Open,\n"
                        + "A + B,two,2026-10-03,2026-11-01,23,23,USD,Open,\n", encoding="utf-8")
        data = ledger.snapshot([path], date(2026, 12, 1))
        outputs = statements.write_statements(data, self.work / "statements")
        self.assertEqual(len({entry["path"] for entry in outputs}), 3)
        malicious = next(item for item in outputs if item["customer"].startswith("<script"))
        html = Path(malicious["path"]).read_text(encoding="utf-8")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        drafts = collections.chase_drafts(data)
        content = next(draft["content"] for draft in drafts if draft["customer"].startswith("<script"))
        self.assertNotIn("<script>", content)
        self.assertNotIn("[x](https://", content)
        self.assertNotEqual(money.stable_slug("A & B"), money.stable_slug("A + B"))

    def test_formula_prefixes(self):
        for raw in ("=1+1", "+1", "-12", "@SUM(A1)", "  =1", "\t=1"):
            with self.subTest(raw=raw):
                self.assertEqual(money.safe_csv_cell(raw), "'" + raw)
        self.assertEqual(money.safe_csv_cell("invoice-1"), "invoice-1")

    def test_python_310_client_toml_subset(self):
        location = self.work / "client"
        location.mkdir()
        (location / "client.toml").write_text(
            '[client]\ndisplay_name = "Trade Ltd" # evidence context\ncurrency = \'gbp\'\nreviewer = "Jane"\n',
            encoding="utf-8",
        )
        with patch.object(state, "tomllib", None):
            client = state.client_at(location)
        self.assertEqual((client.name, client.currency, client.reviewer), ("Trade Ltd", "GBP", "Jane"))


class TestDecisions(TempCase):
    def test_chain_tamper_and_no_automatic_send(self):
        path = self.work / "decisions.jsonl"
        drafts = [{"id": "one", "status": "draft"}, {"id": "two", "status": "draft"},
                  {"id": "three", "status": "sent"}]
        self.assertEqual([d["status"] for d in decisions.apply_review(path, drafts)], ["draft"] * 3)
        decisions.record_decision(path, drafts, "one", "approve", "Jane")
        decisions.record_decision(path, drafts, "two", "reject", "Jane", "Disputed")
        self.assertEqual([d["status"] for d in decisions.apply_review(path, drafts)],
                         ["approved", "rejected", "draft"])
        self.assertTrue(decisions.verify_log(path)["ok"])
        with self.assertRaises(ValueError):
            decisions.record_decision(path, drafts, "one", "reject", "Jane", "Duplicate")
        original = path.read_text(encoding="utf-8")
        path.write_text(original.replace("Disputed", "Cleared"), encoding="utf-8")
        self.assertFalse(decisions.verify_log(path)["ok"])
        with self.assertRaises(ValueError):
            decisions.apply_review(path, drafts)

    def test_reviewer_notes_and_registered_ids(self):
        with self.assertRaises(ValueError):
            decisions.record_decision(self.work / "decisions.jsonl", [{"id": "known"}],
                                      "unknown", "approve", "Jane")
        with self.assertRaises(ValueError):
            decisions.record_decision(self.work / "decisions.jsonl", [{"id": "known"}],
                                      "known", "reject", "Jane", "")
        with self.assertRaises(ValueError):
            decisions.record_decision(self.work / "decisions.jsonl", [{"id": "known"}],
                                      "known", "approve", "")


class TestWeekly(TempCase):
    def test_multi_client_sample_and_repeat(self):
        clients, out = self.samples()
        args = ("weekly", "--clients", clients, "--out", out, "--json")
        old_code, old = call(*args, "--as-of", "2026-11-24")
        self.assertEqual(old_code, 0)
        self.assertTrue(all(client["changes"]["first_run"] for client in old["clients"]))
        code, result = call(*args)
        self.assertEqual(code, 1)
        self.assertTrue(result["sample"])
        harbor, northwind = result["clients"]
        self.assertEqual([harbor["id"], northwind["id"]], ["harbor-dental", "northwind-supply"])
        self.assertEqual(sum(client["changes"]["counts"]["NEWLY_OVERDUE"]
                             for client in result["clients"]), 2)
        self.assertEqual({k for k, v in northwind["changes"]["counts"].items() if v},
                         set(changes.CHANGE_TYPES))
        self.assertTrue(harbor["gl"]["ok"])
        self.assertEqual(harbor["cash"]["totals"]["USD"]["applied"], "1500.00")
        self.assertEqual(len(harbor["cash"]["open_queue"]), 1)
        self.assertIsNone(northwind["cash"])
        self.assertEqual([c["id"] for c in northwind["checks"] if not c["ok"]],
                         ["NO_DUPLICATES", "DUE_DATES_PRESENT"])
        html = Path(result["report"]).read_text(encoding="utf-8")
        self.assertIn("Harbor Dental", html)
        self.assertIn("Northwind Supply", html)
        self.assertIn("Sample data", html)
        self.assertIn("<svg", html)
        self.assertNotIn("https://", html)
        self.assertEqual(len(list(Path(result["report"]).parent.glob("client-*.html"))), 2)
        self.assertEqual(len(list((clients / "state").glob("*.json"))), 2)
        code, repeat = call(*args)
        self.assertEqual(code, 1)
        self.assertTrue(all(row["changes"]["unchanged"] for row in repeat["clients"]))
        self.assertIn("No change since last run", Path(repeat["report"]).read_text(encoding="utf-8"))

    def test_cli_review_refresh_and_failed_log(self):
        clients, out = self.samples()
        args = ("weekly", "--clients", clients, "--out", out, "--json")
        _, run = call(*args)
        case = run["clients"][0]
        draft_id = case["drafts"][0]["id"]
        code, action = call("approve", "--clients", clients, "--client", case["id"], "--draft",
                            draft_id, "--by", "Jane", "--json")
        self.assertEqual((code, action["status"], action["reviewer"]), (0, "approved", "Jane"))
        _, refreshed = call(*args)
        self.assertEqual(next(d["status"] for d in refreshed["clients"][0]["drafts"]
                              if d["id"] == draft_id), "approved")
        code, summary = call("verify-log", "--clients", clients, "--json")
        self.assertEqual(code, 0)
        self.assertTrue(all(client["ok"] for client in summary["clients"]))
        path = clients / case["id"] / "decisions.jsonl"
        path.write_text(path.read_text(encoding="utf-8").replace("Jane", "Mallory"), encoding="utf-8")
        code, summary = call("verify-log", "--clients", clients, "--json")
        self.assertEqual(code, 1)
        self.assertFalse(summary["clients"][0]["ok"])

    def test_clean_cli_repeats_and_power_commands(self):
        clusters = self.work / "clients"
        company = clusters / "example"
        company.mkdir(parents=True)
        path = company / "2026-12-01.csv"
        path.write_text(HEADER + "Example,E-1,2026-10-04,2026-11-04,100,100,USD,Open,\n",
                        encoding="utf-8")
        for _ in range(2):
            status, _ = call("--json", "weekly", "--clients", clusters, "--out", self.work / "reports")
            self.assertEqual(status, 0)
        status, output = call("status", "--clients", clusters, "--json")
        self.assertEqual(output["clients"][0]["overdue"], {"USD": "100.00"})
        self.assertEqual(status, 0)
        for name in ("aging", "dso", "priority", "latefee", "exceptions", "briefs", "statement"):
            with self.subTest(command=name):
                args = ["--input", path, "--as-of", "2026-12-01", "--json"]
                if name in {"briefs", "statement"}:
                    args += ["--out", self.work / name]
                code, result = call(name, *args)
                self.assertEqual(code, 0)
                self.assertEqual(result["command"], name)
                self.assertIn("workings", result)
        code, _ = call("aging", "--input", self.work / "missing.csv", "--json")
        self.assertEqual(code, 1)

    def test_standalone_late_fee_can_be_registered_and_reviewed(self):
        clients, out = self.samples()
        args = ("weekly", "--clients", clients, "--out", out, "--json")
        call(*args)
        identifier = "harbor-dental"
        status, proposed = call("latefee", "--input", clients / identifier / "2026-12-01.csv",
                               "--as-of", "2026-12-01", "--rate", "2.5", "--clients", clients,
                               "--client", identifier, "--json")
        self.assertEqual(status, 0)
        draft = proposed["result"][0]
        self.assertEqual(draft["status"], "draft")
        code, result = call("reject", "--clients", clients, "--client", identifier,
                            "--draft", draft["id"], "--by", "Jane", "--note", "Review terms", "--json")
        self.assertEqual((code, result["status"]), (0, "rejected"))
        _, next_report = call(*args)
        saved = next(x for x in next_report["clients"][0]["drafts"] if x["id"] == draft["id"])
        self.assertEqual(saved["status"], "rejected")
