"""Command-line entry points for local scheduled checks and status reports."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.opportunities.runner import (
    AccountCollectorUnavailable,
    DEFAULT_SLOTS,
    LOCAL_TIMEZONE,
    coverage_report,
    dry_run,
    load_enabled_organizers,
    next_schedule_slots,
    claim_current_slot,
)
from src.opportunities.state import OpportunityState
from src.opportunities.api_collect import (
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MAX_POSTS,
    run_api_collection,
)


def _selected_accounts(organizer_ids: list[str] | None, limit: int | None):
    accounts = load_enabled_organizers()
    if organizer_ids:
        by_id = {account["organizer_id"]: account for account in accounts}
        unknown = sorted(set(organizer_ids) - set(by_id))
        if unknown:
            raise ValueError(f"Unknown or disabled organizer IDs: {', '.join(unknown)}.")
        accounts = [by_id[organizer_id] for organizer_id in organizer_ids]
    if limit is not None:
        if limit < 1:
            raise ValueError("--limit must be positive.")
        accounts = accounts[:limit]
    return accounts


def _run(arguments) -> int:
    accounts = _selected_accounts(arguments.accounts, arguments.limit)
    if arguments.post_id and (not arguments.accounts or len(accounts) != 1 or arguments.scheduled or arguments.dry_run):
        raise ValueError("--post-id requires a live manual run for one explicitly selected account.")
    if arguments.scheduled and (arguments.accounts or arguments.limit):
        raise ValueError("--scheduled checks all enabled accounts; use a manual run for a subset.")
    if arguments.offline and not arguments.dry_run:
        raise ValueError("--offline currently requires --dry-run.")
    if arguments.dry_run:
        result = dry_run(accounts, since=arguments.since)
    else:
        if arguments.since:
            raise ValueError("Live --since is not supported; use --lookback-days.")
        state = OpportunityState(arguments.state_db)
        slot = (
            claim_current_slot(state, slots=arguments.times, retry_failed=arguments.retry_failed_slot)
            if arguments.scheduled else None
        )
        if arguments.scheduled and slot is None:
            print(json.dumps({"status": "skipped", "reason": "The latest due slot is already claimed."}))
            return 0
        prior_checks = state.slot_account_checks(slot[0]) if slot else []
        previously_complete = {
            check["organizer_id"] for check in prior_checks
            if check["status"] == "success" and check["coverage_status"] == "complete"
        }
        remaining_accounts = [
            account for account in accounts if account["organizer_id"] not in previously_complete
        ]
        try:
            result = run_api_collection(
                accounts=remaining_accounts,
                state=state,
                lookback_days=arguments.lookback_days,
                max_posts=arguments.max_posts_per_account,
                **({"post_id": arguments.post_id} if arguments.post_id else {}),
            )
        except BaseException as error:
            if slot:
                state.finish_schedule_slot(slot[0], "failed", error=str(error))
            raise
        if slot:
            completed_accounts = previously_complete | {
                check["organizer_id"] for check in result["results"]
                if check["status"] == "success" and check.get("coverage_status") == "complete"
            }
            result.update(
                prior_checks=prior_checks,
                completed_accounts=len(completed_accounts),
                expected_accounts=len(accounts),
            )
            if result["status"] == "complete" and len(completed_accounts) != len(accounts):
                result["status"] = "partial"
            state.finish_schedule_slot(slot[0], result["status"], result.get("run_id"), result.get("error"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"complete": 0, "dry_run": 0, "partial": 1, "failed": 2}.get(result["status"], 2)


def _schedule(arguments) -> int:
    slots = next_schedule_slots(
        now=datetime.now(ZoneInfo(LOCAL_TIMEZONE)),
        slots=arguments.times,
        count=arguments.count,
    )
    print(f"Target timezone: {LOCAL_TIMEZONE}")
    print("Configured times: " + ", ".join(arguments.times))
    print("These are poll targets, not a guarantee of successful checks.")
    for slot in slots:
        print(slot.isoformat())
    return 0


def _report(arguments) -> int:
    state = OpportunityState(arguments.state_db)
    report = coverage_report(state)
    if arguments.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(
        "Club data status — {} — {}".format(
            report["generated_at"], report["timezone"]
        )
    )
    print(
        "Successful account checks in last 24h: {}/{}".format(
            report["successful_account_checks_last_24h"],
            report["daily_account_target"],
        )
    )
    if report["lock"]:
        print(
            "Run lock held by {} since {}".format(
                report["lock"]["run_id"], report["lock"]["acquired_at"]
            )
        )
    for account in report["accounts"]:
        age = (
            "never"
            if account["age_hours_since_success"] is None
            else f"{account['age_hours_since_success']:.1f}h"
        )
        stale = "STALE" if account["stale"] else "fresh"
        print(
            "{} ({}) — {} — last success {} — {}".format(
                account["organizer_id"],
                account["username"],
                account["check_status"],
                age,
                stale,
            )
        )
    if arguments.recent_runs:
        print("\nRecent runs:")
        for run in report["runs"][:arguments.recent_runs]:
            print(
                "{} {} {} {}".format(
                    run["run_id"], run["mode"], run["status"], run["started_at"]
                )
            )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Local club opportunity scheduler tools.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Plan or execute account checks.")
    run_parser.add_argument("--dry-run", action="store_true")
    run_parser.add_argument("--offline", action="store_true")
    run_parser.add_argument("--accounts", nargs="+")
    run_parser.add_argument("--post-id", help="Inspect one Instagram shortcode in the selected account's API page.")
    run_parser.add_argument("--limit", type=int)
    run_parser.add_argument("--since", help="Optional ISO date/time boundary.")
    run_parser.add_argument("--scheduled", action="store_true", help="Run at most once for the latest due Toronto slot.")
    run_parser.add_argument("--retry-failed-slot", action="store_true", help="Resume the latest due slot after an incomplete run.")
    run_parser.add_argument("--times", nargs="+", default=list(DEFAULT_SLOTS))
    run_parser.add_argument(
        "--state-db", type=Path,
        help="Local SQLite state path; defaults to data/opportunities/state.sqlite3.",
    )
    run_parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    run_parser.add_argument(
        "--max-posts-per-account", type=int, default=DEFAULT_MAX_POSTS
    )

    schedule_parser = subparsers.add_parser(
        "schedule", help="Show upcoming local poll targets."
    )
    schedule_parser.add_argument(
        "--times", nargs="+", default=list(DEFAULT_SLOTS)
    )
    schedule_parser.add_argument("--count", type=int, default=8)

    report_parser = subparsers.add_parser("report", help="Report saved check coverage.")
    report_parser.add_argument("--state-db", type=Path)
    report_parser.add_argument("--json", action="store_true")
    report_parser.add_argument("--recent-runs", type=int, default=5)

    unlock_parser = subparsers.add_parser(
        "recover-lock",
        help="Manually release an interrupted run lock by its exact run ID.",
    )
    unlock_parser.add_argument("--run-id", required=True)
    unlock_parser.add_argument("--state-db", type=Path)

    interrupted_parser = subparsers.add_parser(
        "recover-interrupted",
        help="Close a killed run. Use only while no other process can use this state.",
    )
    interrupted_parser.add_argument("--state-db", type=Path)

    arguments = parser.parse_args()
    try:
        if arguments.command == "run":
            exit_code = _run(arguments)
        elif arguments.command == "schedule":
            exit_code = _schedule(arguments)
        elif arguments.command == "report":
            exit_code = _report(arguments)
        elif arguments.command == "recover-interrupted":
            run_id = OpportunityState(arguments.state_db).recover_interrupted_run()
            print(f"Recovered interrupted run {run_id}." if run_id else "No interrupted run to recover.")
            exit_code = 0
        else:
            state = OpportunityState(arguments.state_db)
            state.recover_abandoned_lock(arguments.run_id)
            print(f"Recovered interrupted run lock for {arguments.run_id}.")
            exit_code = 0
    except AccountCollectorUnavailable as error:
        parser.exit(2, f"{error}\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))
        return
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
