"""Measure what a location and a second page add to a search. Prints counts only."""

import json

import pandas as pd

from config.settings import PRIMARY_LOCATION, SEARCH_QUERIES, located_query
from src.clean import clean_jobs
from src.extract import add_track_fields, fetch_jobs_page, remaining_provider_requests
from src.feature_engineering import engineer_features
from src.history import CollectionHistory
from src.market_identity import posting_id
from src.pipeline import _select_analysis_jobs

SAMPLE = (("data_analyst", "internship"), ("business_analyst", "entry_level"), ("financial_risk_analyst", "internship"))
VARIANTS = ("Nationwide", PRIMARY_LOCATION, f"{PRIMARY_LOCATION}, page 2")


def _postings(rows: list[dict]) -> set[str]:
    return {posting_id(row["job_id"]) or row["job_id"] for row in rows}


def compare(history: CollectionHistory, fetch_page=fetch_jobs_page, remaining=remaining_provider_requests) -> str:
    known = set()
    history_path = history.history_dir / "market_jobs.jsonl"
    if history_path.is_file():
        with history_path.open(encoding="utf-8") as file:
            known = _postings([{"job_id": json.loads(line)["source_job_id"]} for line in file if line.strip()])
    run_id = history.clock().strftime("comparison-%Y%m%dT%H%M%SZ")
    found = {variant: [] for variant in VARIANTS}
    requests_made, stopped, cursors = 0, None, 0
    tasks = [task for task in SEARCH_QUERIES if (task["role_family"], task["search_level"]) in SAMPLE]
    try:
        for task in tasks:
            cursor = None
            for variant, place, page in zip(VARIANTS, (None, PRIMARY_LOCATION, PRIMARY_LOCATION), (1, 1, 2)):
                if page == 2 and not cursor:
                    continue
                search = {**task, "query": located_query(task["query"], place), "cursor": cursor}
                history.record_comparison_request(run_id, search["query"])
                requests_made += 1
                jobs = fetch_page(search, page)
                cursor = getattr(jobs, "cursor", None)
                cursors += bool(cursor)
                found[variant].extend(add_track_fields(jobs, search, page))
    except Exception as error:
        stopped = type(error).__name__

    lines = ["## JSearch location comparison", "",
             "| Search | Rows | Different postings | Not collected before | Of those, pass the filters | Of those, Toronto GTA |",
             "|---|---|---|---|---|---|"]
    seen = set()
    for variant in VARIANTS:
        rows = found[variant]
        postings = _postings(rows)
        new = postings - known
        passed = gta = 0
        if rows:
            kept = _select_analysis_jobs(engineer_features(clean_jobs(pd.DataFrame(rows))[0]))
            kept = kept.assign(posting=[posting_id(key) or key for key in kept["job_id"]]).drop_duplicates("posting")
            kept = kept[kept["posting"].isin(new)]
            passed, gta = len(kept), int(kept["market_area"].eq("Toronto GTA").sum())
        lines.append(f"| {variant} | {len(rows)} | {len(postings)} | {len(new)} | {passed} | {gta} |")
        if variant != VARIANTS[0]:
            lines.append(f"| ↳ absent from the rows above | | {len(postings - seen)} | {len(new - seen)} | | |")
        seen |= postings
    lines += ["", f"- Requests made: {requests_made}", f"- Responses with a next-page cursor: {cursors}",
              f"- Quota left according to the provider: {remaining() if stopped is None else 'not checked'}"]
    if stopped:
        lines.append(f"- Stopped early: {stopped}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    report = compare(CollectionHistory())
    print(report)
    if "Stopped early" in report:
        raise SystemExit(1)
