import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from config.settings import CAREER_LEVEL_QUERIES, EARLIER_LEVEL_QUERIES, MAX_PAGES, QUERY_MATRICES, SEARCH_QUERIES, START_PAGE
from src import formal_collection
from src.extract import collect_all_jobs
from src.formal_collection import export_completed_round
from src.history import CollectionHistory


def test_missing_credential_fails_before_opening_collection_history(monkeypatch, capsys):
    monkeypatch.setattr(formal_collection, "API_KEY", "")
    monkeypatch.setattr(
        "sys.argv", ["formal_collection", "--collect", "--usage-ref", "fixture"],
    )
    monkeypatch.setattr(
        formal_collection, "CollectionHistory", lambda: pytest.fail("collection history was opened"),
    )
    with pytest.raises(SystemExit) as rejected:
        formal_collection.main()
    assert rejected.value.code == 2
    assert "requires JSEARCH_API_KEY" in capsys.readouterr().err


def test_formal_collection_exports_coverage_and_deduplicated_sample(tmp_path):
    history = CollectionHistory(tmp_path)
    posted = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    job = {
        "job_id": "fixture-id",
        "job_title": "Data Analyst Intern",
        "job_employment_type": "Internship",
        "job_description": "Python and SQL internship. " * 10,
        "job_location": "Toronto, ON, Canada",
        "job_city": "Toronto",
        "job_state": "ON",
        "job_country": "CA",
        "job_posted_at_datetime_utc": posted,
    }
    failed_once = False

    def fetch(task, _page):
        nonlocal failed_once
        if task["role_family"] != "data_analyst":
            return []
        if not failed_once:
            failed_once = True
            raise requests.Timeout("fixture")
        return [job]

    collect_all_jobs(
        SEARCH_QUERIES, START_PAGE, MAX_PAGES, 0, history=history, fetch_page=fetch,
        sleep=lambda _: None, run_id="fixture-run",
    )
    restored = CollectionHistory(tmp_path)
    restored.restore_completed_run("fixture-run")
    output = export_completed_round(restored, "fixture-usage")
    coverage = json.loads((output / "market-coverage.json").read_text(encoding="utf-8"))
    manifest = json.loads((output / "market" / "manifest.json").read_text(encoding="utf-8"))
    samples = json.loads((output / "role-review-sample.json").read_text(encoding="utf-8"))
    assert (len(coverage["queries"]), coverage["raw_rows"], coverage["unique_source_jobs"]) == (33, 3, 1)
    assert sum(query["attempts"] for query in coverage["queries"]) == 34
    assert sum(query["result_count"] == 0 for query in coverage["queries"]) == 30
    assert coverage["collected_from"] == manifest["collected_from"]
    assert coverage["collected_to"] == manifest["collected_to"]
    assert manifest["run_status"] == "complete"
    assert manifest["sample_count"] == 1
    assert samples["data_analyst"][0]["decision"] is None
    with pytest.raises(FileExistsError):
        export_completed_round(restored, "fixture-usage")


def test_a_round_saved_with_the_earlier_wording_can_still_be_exported(tmp_path):
    history = CollectionHistory(tmp_path)
    earlier = [
        {**task, "query": f'({task["role_query"]}) AND '
                          f'({EARLIER_LEVEL_QUERIES.get(task["search_level"], CAREER_LEVEL_QUERIES[task["search_level"]])})'}
        for task in QUERY_MATRICES["jsearch-role-career-matrix-v1"]
    ]
    collect_all_jobs(earlier, START_PAGE, MAX_PAGES, 0, history=history, fetch_page=lambda *_: [],
                     sleep=lambda _: None, run_id="earlier-run")
    coverage = json.loads((export_completed_round(history, "fixture-usage") / "market-coverage.json").read_text(encoding="utf-8"))
    assert (coverage["query_config_version"], len(coverage["queries"])) == ("jsearch-role-career-matrix-v1", 24)
