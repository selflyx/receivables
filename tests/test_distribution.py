"""Two-file comparison, the uploadable skill and the browser bundle."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zipfile

from receivables.cli import main

ROOT = Path(__file__).resolve().parents[1]
NORTHWIND = ROOT / "samples" / "clients" / "northwind-supply"
HARBOR = ROOT / "samples" / "clients" / "harbor-dental"
sys.path.insert(0, str(ROOT / "tools"))
import build  # noqa: E402


def run(*arguments):
    output = StringIO()
    with redirect_stdout(output), redirect_stderr(StringIO()):
        status = main([str(value) for value in arguments])
    return status, json.loads(output.getvalue())


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="receivables-compare-test-")
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"

    def test_two_exports_show_week_over_week_changes(self):
        status, result = run("compare", "--previous", NORTHWIND / "2026-11-24.csv",
                             "--current", NORTHWIND / "2026-12-01.csv",
                             "--client", "Northwind Supply", "--out", self.out, "--json")
        client = result["clients"][0]
        self.assertEqual(result["mode"], "compare")
        self.assertEqual(client["name"], "Northwind Supply")
        self.assertEqual(result["as_of"], "2026-12-01")
        counts = client["changes"]["counts"]
        for kind in ("NEW", "NEWLY_OVERDUE", "PARTLY_PAID", "PAID", "DISAPPEARED"):
            self.assertGreater(counts[kind], 0, kind)
        self.assertEqual(status, 1)
        self.assertTrue(Path(result["report"]).is_file())

    def test_current_only_is_a_first_run(self):
        status, result = run("compare", "--current", HARBOR / "2026-12-01.csv", "--out", self.out, "--json")
        changes = result["clients"][0]["changes"]
        self.assertTrue(changes["first_run"])
        self.assertEqual(status, 0)

    def test_companion_files_and_explicit_dates(self):
        status, result = run("compare", "--previous", HARBOR / "2026-11-24.csv",
                             "--current", HARBOR / "2026-12-01.csv",
                             "--deposits", HARBOR / "deposits-2026-12-01.csv",
                             "--gl", HARBOR / "gl-ar-2026-12-01.csv",
                             "--current-date", "2026-12-01", "--previous-date", "2026-11-24",
                             "--out", self.out, "--json")
        ids = {check["id"]: check["ok"] for check in result["clients"][0]["checks"]}
        self.assertTrue(ids["GL_TIE_OUT"])
        self.assertTrue(ids["DEPOSITS_APPLIED"])
        self.assertEqual(status, 0)

    def test_previous_must_be_older(self):
        status, result = run("compare", "--previous", HARBOR / "2026-12-01.csv",
                             "--current", HARBOR / "2026-11-24.csv", "--out", self.out, "--json")
        self.assertEqual(status, 1)
        self.assertIn("before", result["error"])

    def test_missing_file_is_reported(self):
        status, result = run("compare", "--current", HARBOR / "nope.csv", "--out", self.out, "--json")
        self.assertEqual(status, 1)
        self.assertIn("not found", result["error"])


class BundleTests(unittest.TestCase):
    def test_browser_bundle_matches_source(self):
        committed = (ROOT / "docs" / "app" / "receivables.zip").read_bytes()
        self.assertEqual(committed, build.archive_bytes(build.web_entries()),
                         "docs/app/receivables.zip is stale: run python tools/build.py")

    def test_uploaded_skill_runs_on_its_own(self):
        with TemporaryDirectory(prefix="receivables-skill-test-") as tmp:
            archive = Path(tmp) / "skill.zip"
            archive.write_bytes(build.archive_bytes(build.skill_entries()))
            zipfile.ZipFile(archive).extractall(tmp)
            runner = Path(tmp) / "receivables" / "scripts" / "rcv.py"
            self.assertTrue((Path(tmp) / "receivables" / "SKILL.md").is_file())
            completed = subprocess.run(
                [sys.executable, "-I", str(runner), "compare", "--current", str(HARBOR / "2026-12-01.csv"),
                 "--out", str(Path(tmp) / "out"), "--json"],
                cwd=tmp, capture_output=True, text=True, timeout=120)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout)["mode"], "compare")


if __name__ == "__main__":
    unittest.main()
