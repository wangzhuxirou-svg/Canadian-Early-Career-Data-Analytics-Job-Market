"""Collect one approved JSearch round or export a completed checkpoint offline."""

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config.settings import (
    EARLIER_LEVEL_QUERIES, EARLIER_LOCATIONS, MAX_PAGES, PRIMARY_LOCATION, QUERY_MATRICES, REQUEST_DELAY_SECONDS,
    START_PAGE, located_query, weekly_search_queries,
)
from src.clean import clean_jobs
from src.extract import API_KEY, CollectionRunIncomplete, collect_all_jobs
from src.feature_engineering import engineer_features
from src.history import CollectionHistory
from src.market_export import export_market_bundle
from src.pipeline import _select_analysis_jobs


def export_completed_round(history: CollectionHistory, usage_ref: str) -> Path:
    """Write a release input and review sample beside the private request ledger."""
    checkpoint = history.checkpoint
    # A saved round keeps the matrix version that it searched.
    version = next((name for name, matrix in QUERY_MATRICES.items() if checkpoint["query_keys"] == [
        f"{history.query_key(task)}:{page}" for task in matrix for page in range(START_PAGE, MAX_PAGES + 1)
    ]), None)
    expected = {history.query_key(task): task for task in QUERY_MATRICES.get(version, ())}
    if checkpoint["status"] != "complete" or version is None:
        raise ValueError("Release input requires a completed round of the configured query matrix.")
    queries = []
    for key, task in expected.items():
        spec = checkpoint["query_specs"][key]
        query = checkpoint["queries"][key]
        wordings = [task["query"]]
        if earlier := EARLIER_LEVEL_QUERIES.get(task["search_level"]):
            wordings.append(f'({task["role_query"]}) AND ({earlier})')
        allowed = {located_query(wording, place) for wording in wordings
                   for place in (None, PRIMARY_LOCATION, *EARLIER_LOCATIONS)}
        if spec["query"] not in allowed or query["status"] != "complete":
            raise ValueError("The saved checkpoint does not match the configured query matrix.")
        count = query["record_count"]
        queries.append({
            "role_id": task["role_family"],
            "career_level": task["search_level"],
            "status": "verified_publishable" if count else "checked_no_valid_results",
            "attempts": query["attempt_count"],
            "result_count": count,
        })

    jobs = history.load_run_jobs()
    if len(jobs) != sum(row["result_count"] for row in queries):
        raise ValueError("Stored JSearch responses do not match checkpoint counts.")
    job_ids = {str(job["job_id"]) for job in jobs if job.get("job_id")}
    analysis_rows = []
    if jobs:
        cleaned = clean_jobs(pd.DataFrame(jobs))[0]
        if not cleaned.empty:
            analysis = _select_analysis_jobs(engineer_features(cleaned))
            analysis_rows = json.loads(analysis.to_json(orient="records", date_format="iso"))
    collection_window = (checkpoint["started_at"], checkpoint["completed_at"])
    report = {
        "run_id": checkpoint["run_id"],
        "query_config_version": version,
        "collected_from": collection_window[0],
        "collected_to": collection_window[1],
        "usage_ref": usage_ref,
        "raw_rows": len(jobs),
        "unique_source_jobs": len(job_ids),
        "queries": queries,
    }

    output = history.history_dir / "formal-runs" / checkpoint["run_id"]
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError("This completed round already has an immutable release input.")
    with tempfile.TemporaryDirectory(prefix=".round-", dir=output.parent) as scratch:
        stage = Path(scratch) / "round"
        export_market_bundle(
            analysis_rows, stage / "market",
            dataset_version=f"1.0.{checkpoint['completed_at'].translate(str.maketrans('', '', '-:TZ.'))}",
            query_config_version=version,
            run_status="complete",
            collection_window=collection_window,
        )
        (stage / "market-coverage.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        review_sample = {}
        for role in dict.fromkeys(task["role_family"] for task in expected.values()):
            candidates = sorted(
                (job for job in analysis_rows if job["classified_role_family"] == role),
                key=lambda job: str(job["job_id"]),
            )
            review_sample[role] = [
                {
                    "job_id": str(job["job_id"]),
                    "title": job["job_title"],
                    "career_level_candidate": job["classified_career_level"],
                    "decision": None,
                    "basis": None,
                }
                for job in candidates[:10]
            ]
        (stage / "role-review-sample.json").write_text(
            json.dumps(review_sample, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        stage.rename(output)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--collect", action="store_true", help="Make authorized requests within the ledger budget.")
    mode.add_argument("--from-completed-run", action="store_true", help="Reuse saved responses without network calls.")
    parser.add_argument("--run-id", help="Resume or export this checkpoint from the same ledger.")
    parser.add_argument("--usage-ref", required=True, help="Reference to the source's actual authorized usage scope.")
    args = parser.parse_args()
    if not args.usage_ref.strip():
        parser.error("--usage-ref must identify the approved source-usage record.")
    if args.collect and (not API_KEY or not API_KEY.strip()):
        parser.error("--collect requires JSEARCH_API_KEY from the approved account's secret store.")
    history = CollectionHistory()
    try:
        if args.collect:
            collect_all_jobs(
                weekly_search_queries(datetime.now(timezone.utc).date()), START_PAGE, MAX_PAGES,
                REQUEST_DELAY_SECONDS, history=history, run_id=args.run_id, use_spare_requests=True,
            )
        else:
            if not args.run_id:
                parser.error("--from-completed-run requires --run-id.")
            history.restore_completed_run(args.run_id)
        print(export_completed_round(history, args.usage_ref))
        return 0
    except (CollectionRunIncomplete, ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
