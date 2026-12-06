"""Command-line entry points for offline receivables review."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import __version__, ageing, cash_application, changes, checks, collections, dashboard
from . import decisions, ledger, money, state, statements, tieout

POWER = ("aging", "dso", "priority", "briefs", "statement", "latefee", "exceptions")


def _date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError(value)
        return parsed
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from error


def _decimal(value: str) -> Decimal:
    try:
        parsed = Decimal(value)
        if not parsed.is_finite() or parsed < 0:
            raise InvalidOperation
        return parsed
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("expected a finite nonnegative decimal") from error


def _integer(value: str) -> int:
    try:
        parsed = int(value)
        if parsed < 0:
            raise ValueError(value)
        return parsed
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a nonnegative integer") from error


def _default_clients() -> Path:
    return Path(os.environ.get("RECEIVABLES_CLIENTS", "clients"))


def _json_flag(parser):
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="print structured data with decimal amounts as strings")


def _fee_flags(parser, *, weekly: bool = False):
    prefix = "late-fee-" if weekly else ""
    rate_flag = "--" + prefix + "rate"
    parser.add_argument(rate_flag, dest="rate", type=_decimal,
                        default=None if weekly else Decimal("2"),
                        help="enable a confirmed percentage rate" if weekly else "percentage rate")
    parser.add_argument("--" + prefix + "per", dest="per", choices=("month", "year"), default="month")
    parser.add_argument("--" + prefix + "grace", dest="grace", type=_integer, default=0)
    parser.add_argument("--" + prefix + "min", dest="minimum", type=_decimal)
    parser.add_argument("--" + prefix + "max", dest="maximum", type=_decimal)
    parser.add_argument("--" + prefix + "proration", dest="proration", choices=("daily", "monthly"),
                        default="daily")
    parser.add_argument("--" + prefix + "overdue-since", dest="overdue_since", type=_integer)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="receivables", description="Weekly receivables review, offline.")
    parser.add_argument("--version", action="version", version=__version__)
    _json_flag(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    weekly = sub.add_parser("weekly", help="build the weekly review for all clients")
    weekly.add_argument("--clients", required=True, type=Path)
    weekly.add_argument("--out", required=True, type=Path)
    weekly.add_argument("--as-of", type=_date)
    weekly.add_argument("--open", action="store_true", dest="open_report", help="open the local HTML report")
    weekly.add_argument("--xlsx", action="store_true", help="write XLSX companion reports using the optional extra")
    _fee_flags(weekly, weekly=True)
    _json_flag(weekly)
    compare = sub.add_parser("compare", help="compare last week's and this week's export for one company")
    compare.add_argument("--current", required=True, type=Path, help="this week's invoice export")
    compare.add_argument("--previous", type=Path, help="last week's invoice export")
    compare.add_argument("--current-date", type=_date, help="date of the current export (default: from file name, else today)")
    compare.add_argument("--previous-date", type=_date, help="date of the previous export (default: from file name, else 7 days earlier)")
    compare.add_argument("--deposits", type=Path, help="optional deposits file for cash application")
    compare.add_argument("--gl", type=Path, help="optional GL AR balances for the tie-out")
    compare.add_argument("--client", default="Company", help="company name shown in the report")
    compare.add_argument("--currency", help="default currency for rows with no currency")
    compare.add_argument("--out", required=True, type=Path)
    compare.add_argument("--open", action="store_true", dest="open_report", help="open the local HTML report")
    compare.add_argument("--xlsx", action="store_true", help="write XLSX companion reports using the optional extra")
    _fee_flags(compare, weekly=True)
    _json_flag(compare)
    for command in ("status", "verify-log"):
        child = sub.add_parser(command)
        child.add_argument("--clients", type=Path, required=True)
        _json_flag(child)
    for command in ("approve", "reject"):
        child = sub.add_parser(command)
        child.add_argument("--clients", type=Path, default=_default_clients())
        child.add_argument("--client", required=True, help="exact client folder name")
        child.add_argument("--draft", required=True, help="draft ID shown in the review")
        child.add_argument("--by", required=True, dest="reviewer")
        child.add_argument("--note", default="", required=command == "reject")
        _json_flag(child)
    for command in POWER:
        child = sub.add_parser(command, help=f"run {command} for one company")
        child.add_argument("--input", required=True, type=Path, nargs="+")
        child.add_argument("--as-of", type=_date)
        child.add_argument("--date-order", choices=("dmy", "mdy"))
        child.add_argument("--currency", help="default currency for rows with no currency")
        _json_flag(child)
        if command == "dso":
            child.add_argument("--days", type=_integer, default=90)
        if command == "priority":
            child.add_argument("--top", type=_integer, default=10)
            child.add_argument("--promises", type=Path)
        if command in {"briefs", "latefee", "statement", "exceptions"}:
            child.add_argument("--out", type=Path)
        if command == "briefs":
            child.add_argument("--min-days-overdue", type=_integer, default=1)
            child.add_argument("--skip", default="", help="comma-separated customer names")
        if command in {"latefee", "briefs"}:
            child.add_argument("--clients", type=Path, default=_default_clients())
            child.add_argument("--client", help="register these drafts for approval in this client")
        if command == "latefee":
            _fee_flags(child)
        if command == "statement":
            child.add_argument("--customer")
            child.add_argument("--from-name")
    return parser


def _fee_drafts(snapshot: dict, args) -> list[dict]:
    return collections.late_fee_drafts(
        snapshot, rate=args.rate, per=args.per, grace=args.grace, minimum=args.minimum,
        maximum=args.maximum, proration=args.proration, overdue_since=args.overdue_since,
    )


def _default_snapshot_currency(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().upper()
    if len(value) != 3 or not value.isascii() or not value.isalpha():
        raise ValueError("Default currency must be a three-letter code")
    return value


def _failed(controls: list[dict]) -> list[str]:
    return [check["id"] for check in controls if not check["ok"]]


def _failure(check_id: str, message: str, file: Path | None = None) -> dict:
    return {
        "id": check_id, "ok": False, "expected": "Readable input with the expected schema",
        "actual": message, "difference": None, "tolerance": None,
        "evidence": [f"{file}:1"] if file else [], "detail": message,
    }


def _source_token(snapshot: dict) -> list[str]:
    return sorted(source["sha256"] for source in snapshot["sources"])


def _is_sample(root: Path) -> bool:
    marker_folder = root.resolve()
    return marker_folder.parent.name == "samples" and {
        "northwind-supply", "harbor-dental"
    } <= {path.name for path in marker_folder.iterdir() if path.is_dir()}


def _optional_results(client: state.Client, day: date, snapshot: dict):
    outcomes = {}
    errors = []
    for key, stem, check_id, function in (
        ("cash", "deposits", "DEPOSITS_APPLIED", cash_application.apply_deposits),
        ("gl", "gl-ar", "GL_TIE_OUT", tieout.reconcile_gl),
    ):
        path = None
        try:
            path = state.companion(client, stem, day)
            outcomes[key] = function(path, snapshot) if path else None
        except (OSError, ValueError) as error:
            outcomes[key] = None
            errors.append(_failure(check_id, str(error), path))
    return outcomes, errors


def _build_client(client: state.Client, day: date, source: Path, report_day: date,
                  previous: dict | None, args) -> tuple[dict, dict, dict]:
    snapshot = ledger.snapshot([source], report_day, currency=client.currency)
    companion, errors = _optional_results(client, day, snapshot)
    controls = checks.evaluate(snapshot, gl=companion["gl"], cash=companion["cash"]) + errors
    ageing_by_currency = ageing.ageing_report(snapshot)
    changes_report = changes.compare(snapshot, previous)
    promises = collections.load_promises(client.directory / "promises.json")
    drafts = collections.chase_drafts(snapshot)
    if args.rate is not None:
        drafts.extend(_fee_drafts(snapshot, args))
    manual = []
    if previous and previous["as_of"] == snapshot["as_of"] and previous.get("source_hashes") == _source_token(snapshot):
        manual = previous.get("manual_drafts", [])
    draft_index = {draft["id"]: draft for draft in (*drafts, *manual)}
    drafts = decisions.apply_review(client.directory / "decisions.jsonl", list(draft_index.values()))
    exceptions = list(snapshot["exceptions"])
    for item in changes_report["items"]:
        if item["type"] == "DISAPPEARED":
            exceptions.append({"code": "disappeared", "invoice": item["number"], "customer": item["customer"],
                               "detail": item["detail"], "evidence": item["evidence"]})
    for result in companion.values():
        if result:
            exceptions.extend(result.get("errors", []))
    for failure in errors:
        exceptions.append({"code": failure["id"].lower(), "detail": failure["detail"],
                           "evidence": failure["evidence"]})
    record = {
        "id": client.id, "name": client.name, "reviewer": client.reviewer,
        "as_of": snapshot["as_of"], "export_date": day.isoformat(),
        "changes": changes_report, "checks": controls, "ageing": ageing_by_currency,
        "dso": ageing.dso_report(snapshot, days=90),
        "calls": collections.priority_report(snapshot, promises=promises, top=10),
        "drafts": drafts, "exceptions": exceptions,
        "workings": ledger.workings(snapshot), "statements": [], **companion,
    }
    record_state = {
        "as_of": snapshot["as_of"], "export_date": day.isoformat(),
        "last_run_date": date.today().isoformat(),
        "sources": snapshot["sources"], "source_hashes": _source_token(snapshot),
        "invoices": ledger.open_items(snapshot), "drafts": drafts, "manual_drafts": manual,
        "open": {code: group["open_balance"] for code, group in ageing_by_currency.items()},
        "overdue": {code: group["overdue_balance"] for code, group in ageing_by_currency.items()},
        "failed_checks": _failed(controls),
    }
    return record, record_state, snapshot


def _error_client(client: state.Client, day: date, error: ValueError, source=None) -> dict:
    return {
        "id": client.id, "name": client.name, "reviewer": client.reviewer, "as_of": day.isoformat(),
        "changes": {"items": [], "counts": {}, "totals": {}, "unchanged": False, "first_run": False},
        "checks": [_failure("INPUT_READ", str(error), source)], "ageing": {}, "dso": {},
        "calls": {}, "drafts": [], "exceptions": [{"code": "input_read", "detail": str(error),
                                                    "evidence": [f"{source}:1"] if source else []}],
        "workings": {}, "statements": [], "cash": None, "gl": None,
    }


def _write_client_files(directory: Path, client: state.Client, record: dict, snapshot: dict,
                        args) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    record["statements"] = statements.write_statements(snapshot, directory / "statements",
                                                        from_name=client.name)
    collections.write_briefs(record["drafts"], directory / "drafts")
    checks.write_exceptions(directory / "exceptions.csv", record["exceptions"])
    suffix = ".xlsx" if args.xlsx else ".csv"
    if record.get("cash"):
        cash_application.write_report(directory / ("cash-application" + suffix), record["cash"])
    if record.get("gl"):
        tieout.write_report(directory / ("gl-tieout" + suffix), record["gl"])


def _weekly(args) -> tuple[dict, int]:
    root, out = args.clients.resolve(), args.out.resolve()
    if out == root or root in out.parents:
        raise ValueError("Report output must be outside the clients directory")
    if args.xlsx:
        try:
            import openpyxl  # noqa: F401
        except ImportError as error:
            raise ValueError("XLSX reports need the optional xlsx extra") from error

    with state.workspace_lock(root):
        clients = state.clients_in(root)
        if not clients:
            raise ValueError(f"No client folders found under {root}")
        available, discovery_errors = {}, {}
        for client in clients:
            try:
                available[client.id] = state.exports(client)
            except (OSError, ValueError) as error:
                discovery_errors[client.id] = error
        latest = max((day for rows in available.values() for day, _ in rows), default=None)
        report_day = args.as_of or latest
        if report_day is None:
            raise ValueError("No dated invoice exports found")
        report_dir = out / report_day.isoformat()
        run = {"as_of": report_day.isoformat(), "sample": _is_sample(root), "clients": []}
        pending = []
        for client in clients:
            source = None
            try:
                if client.id in discovery_errors:
                    raise discovery_errors[client.id]
                day, source = state.choose_export(available[client.id], report_day)
                previous = state.read_state(root, client)
                if previous and date.fromisoformat(previous["as_of"]) > report_day:
                    raise ValueError("Report date precedes this client's saved state")
                record, saved, snapshot = _build_client(client, day, source, report_day, previous, args)
                folder = report_dir / "clients" / money.stable_slug(client.id)
                _write_client_files(folder, client, record, snapshot, args)
                pending.append((client, saved))
            except (OSError, ValueError) as error:
                record = _error_client(client, report_day, error, source)
            run["clients"].append(record)

        report = dashboard.render_report(report_dir, run)
        for client, saved in pending:
            state.save_state(root, client, saved)
        run["report"] = str(report)
        run["ok"] = all(not _failed(client["checks"]) for client in run["clients"])
    if args.open_report:
        import webbrowser

        webbrowser.open(report.resolve().as_uri())
    return run, int(not run["ok"])


def _file_date(path: Path, given: date | None, fallback: date) -> date:
    if given:
        return given
    match = state.EXPORT_RE.fullmatch(path.name)
    return date.fromisoformat(match.group(1)) if match else fallback


def _compare(args) -> tuple[dict, int]:
    import re
    import shutil
    import tempfile
    from datetime import timedelta

    files = [args.current, args.previous, args.deposits, args.gl]
    for path in filter(None, files):
        if not path.is_file():
            raise ValueError(f"File not found: {path}")
    for path in filter(None, (args.current, args.previous)):
        if path.suffix.lower() not in {".csv", ".json", ".xlsx"}:
            raise ValueError(f"{path.name}: invoice exports must be .csv, .json or .xlsx")
    for path in filter(None, (args.deposits, args.gl)):
        if path.suffix.lower() not in {".csv", ".xlsx"}:
            raise ValueError(f"{path.name}: companion files must be .csv or .xlsx")
    current_day = _file_date(args.current, args.current_date, date.today())
    previous_day = (_file_date(args.previous, args.previous_date, current_day - timedelta(days=7))
                    if args.previous else None)
    if previous_day and previous_day >= current_day:
        raise ValueError("The previous export must be dated before the current export")
    name = args.client.strip() or "Company"
    folder = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "company"
    currency = _default_snapshot_currency(args.currency)

    workspace = Path(tempfile.mkdtemp(prefix="receivables-compare-"))
    try:
        root = workspace / "clients"
        client_dir = root / folder
        client_dir.mkdir(parents=True)
        settings = 'display_name = "' + name.replace("\\", "\\\\").replace('"', '\\"') + '"\n'
        if currency:
            settings += f'currency = "{currency}"\n'
        (client_dir / "client.toml").write_text(settings, encoding="utf-8")
        shutil.copyfile(args.current, client_dir / f"{current_day.isoformat()}{args.current.suffix.lower()}")
        if args.previous:
            shutil.copyfile(args.previous, client_dir / f"{previous_day.isoformat()}{args.previous.suffix.lower()}")
        if args.deposits:
            shutil.copyfile(args.deposits, client_dir / f"deposits-{current_day.isoformat()}{args.deposits.suffix.lower()}")
        if args.gl:
            shutil.copyfile(args.gl, client_dir / f"gl-ar-{current_day.isoformat()}{args.gl.suffix.lower()}")
        run_args = argparse.Namespace(**vars(args))
        run_args.clients = root
        if previous_day:
            run_args.as_of, run_args.open_report = previous_day, False
            _weekly(run_args)
        run_args.as_of, run_args.open_report = current_day, args.open_report
        result, status = _weekly(run_args)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    result["mode"] = "compare"
    return result, status


def _register(root: Path, name: str, snapshot: dict, drafts: list[dict]) -> list[dict]:
    with state.workspace_lock(root):
        client = state.get_client(root, name)
        data = state.read_state(root, client)
        if not data:
            raise ValueError("Run weekly for this client before registering a draft")
        if data["as_of"] != snapshot["as_of"] or data.get("source_hashes") != _source_token(snapshot):
            raise ValueError("Drafts must use the same input and as-of date as the client's latest weekly run")
        draft_index = {draft["id"]: draft for draft in (*data.get("manual_drafts", []), *drafts)}
        data["manual_drafts"] = list(draft_index.values())
        current = {draft["id"]: draft for draft in (*data["drafts"], *drafts)}
        data["drafts"] = decisions.apply_review(client.directory / "decisions.jsonl", list(current.values()))
        state.save_state(root, client, data)
        return decisions.apply_review(client.directory / "decisions.jsonl", drafts)


def _power(args) -> tuple[dict, int]:
    snapshot = ledger.snapshot(args.input, args.as_of or date.today(),
                               currency=_default_snapshot_currency(args.currency), date_order=args.date_order)
    controls = checks.evaluate(snapshot)
    command = args.command
    if command == "aging":
        result = ageing.ageing_report(snapshot)
    elif command == "dso":
        if args.days == 0:
            raise ValueError("DSO needs a lookback of at least one day")
        result = ageing.dso_report(snapshot, days=args.days)
    elif command == "priority":
        promises = collections.load_promises(args.promises) if args.promises else None
        result = collections.priority_report(snapshot, promises=promises, top=args.top)
    elif command in {"briefs", "latefee"}:
        result = (
            collections.chase_drafts(snapshot, min_days_overdue=args.min_days_overdue,
                                     skip=args.skip.split(","))
            if command == "briefs" else _fee_drafts(snapshot, args)
        )
        if args.client:
            result = _register(args.clients.resolve(), args.client, snapshot, result)
        if args.out or command == "briefs":
            collections.write_briefs(result, args.out or Path("briefs"))
    elif command == "statement":
        result = statements.write_statements(snapshot, args.out or Path("statements"),
                                             customer=args.customer, from_name=args.from_name)
    else:
        result = snapshot["exceptions"]
        if args.out:
            checks.write_exceptions(args.out, result)
    return {"command": command, "as_of": snapshot["as_of"], "result": result,
            "checks": controls, "workings": ledger.workings(snapshot)}, int(bool(_failed(controls)))


def _status(args) -> tuple[dict, int]:
    result = []
    for client in state.clients_in(args.clients.resolve()):
        saved = state.read_state(args.clients.resolve(), client)
        result.append({"client": client.id, "name": client.name, "as_of": saved["as_of"] if saved else None,
                       "open": saved["open"] if saved else {}, "overdue": saved["overdue"] if saved else {},
                       "failed_checks": saved["failed_checks"] if saved else []})
    return {"clients": result}, int(any(row["failed_checks"] for row in result))


def _verify(args) -> tuple[dict, int]:
    log_status = [{"client": client.id, **decisions.verify_log(client.directory / "decisions.jsonl")}
                  for client in state.clients_in(args.clients.resolve())]
    return {"clients": log_status}, int(any(not log["ok"] for log in log_status))


def _decision(args) -> tuple[dict, int]:
    root = args.clients.resolve()
    with state.workspace_lock(root):
        client = state.get_client(root, args.client)
        data = state.read_state(root, client)
        if not data:
            raise ValueError("Run weekly for this client before recording a decision")
        record = decisions.record_decision(client.directory / "decisions.jsonl", data["drafts"], args.draft,
                                           args.command, args.reviewer, args.note)
    return {"client": client.id, **record}, 0


def _display(command: str, result: dict) -> None:
    if command in {"weekly", "compare"}:
        print(result["report"])
        for client in result["clients"]:
            failed = _failed(client["checks"])
            print(f"{client['name']}: " + ("failed checks " + ", ".join(failed) if failed else "checks passed"))
    elif command == "status":
        for row in result["clients"]:
            balances = ", ".join(f"{code} {money.fmt(value)} overdue" for code, value in row["overdue"].items())
            suffix = (" · " + ", ".join(row["failed_checks"])) if row["failed_checks"] else ""
            print(f"{row['name']}: {row['as_of'] or 'not run'} · {balances or 'no open balance'}{suffix}")
    elif command == "verify-log":
        for log in result["clients"]:
            print(f"{log['client']}: " + (f"{log['entries']} verified decisions" if log["ok"] else log["error"]))
    elif command in {"approve", "reject"}:
        print(f"{result['client']}: {result['draft_id']} is {result['status']}. Refresh the report with weekly.")
    else:
        print(f"{command.upper()} · {result['as_of']}")
        print(state.as_json(result["result"], indent=2))
        print("\nWORKINGS")
        print(state.as_json(result["workings"], indent=2))
        if failed := _failed(result["checks"]):
            print("Failed checks: " + ", ".join(failed))


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    operations = {"weekly": _weekly, "compare": _compare, "status": _status, "verify-log": _verify,
                  "approve": _decision, "reject": _decision}
    try:
        result, status = operations.get(args.command, _power)(args)
    except (OSError, ValueError, InvalidOperation) as error:
        if getattr(args, "json", False):
            print(state.as_json({"ok": False, "error": str(error)}))
        else:
            print(f"receivables: {error}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(state.as_json(result, indent=2))
    else:
        _display(args.command, result)
    return status
