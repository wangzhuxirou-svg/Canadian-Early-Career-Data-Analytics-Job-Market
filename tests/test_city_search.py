import json
from collections import Counter
from datetime import date, datetime, timezone

import pytest
import requests

from config.settings import SEARCH_QUERIES, weekly_search_queries
from src import extract
from src.compare_locations import compare
from src.formal_collection import export_completed_round
from src.history import CollectionHistory

MONDAY = date(2026, 12, 28)


def history_on(tmp_path, day, **limits):
    return CollectionHistory(tmp_path, clock=lambda: datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc), **limits)


def place(task):
    return next((name for name in ("Toronto",) if task["query"].endswith(f" in {name}")), None)


def page(count, cursor=None, prefix="job"):
    jobs = extract.JobsPage({"job_id": f"{prefix}-{number}", "job_title": "Data Analyst"} for number in range(count))
    jobs.cursor = cursor
    return jobs


def test_locations_rotate_without_changing_the_search_matrix():
    weeks = [weekly_search_queries(date.fromordinal(MONDAY.toordinal() + 7 * week)) for week in range(6)]
    for tasks in weeks:
        counts = Counter(place(task) for task in tasks)
        assert counts == {"Toronto": 16, None: 8}
        assert [(t["role_family"], t["search_level"]) for t in tasks] == [
            (t["role_family"], t["search_level"]) for t in SEARCH_QUERIES]
    for group in zip(*weeks):
        assert Counter(map(place, group)) == {"Toronto": 4, None: 2}
    assert weekly_search_queries(date(2027, 1, 3)) == weekly_search_queries(MONDAY)  # Sunday of the same week


@pytest.mark.parametrize(("day", "used", "provider", "expected"), [
    (date(2027, 2, 1), 24, None, 21),    # three more Mondays: (180 - 24 - 72) / 4
    (date(2026, 12, 28), 120, None, 60),  # the last Monday may use everything that is left
    (date(2026, 12, 28), 120, 45, 25),   # the provider reports less than the ledger
    (date(2026, 12, 28), 180, 100, 0),
    (date(2027, 2, 1), 150, None, 0),
])
def test_unused_quota_is_spread_over_the_month(tmp_path, day, used, provider, expected):
    history = history_on(tmp_path, day)
    for number in range(used):
        history.record_side_request("earlier", str(number))
    assert history.spare_requests(24, provider) == expected


@pytest.mark.parametrize(("day", "per_run", "provider", "expected"), [
    (date(2027, 1, 4), 33, 21, 21),    # 54 before the run; the rest would expire on 6 January
    (date(2027, 1, 4), 24, 30, 30),
    (date(2027, 1, 4), 33, 150, 48),   # the ledger keeps 99 requests for three later Mondays
    (date(2027, 1, 4), 33, None, 12),  # an unreadable quota keeps the usual share
    (date(2027, 1, 11), 33, 167, 27),  # the date has passed
])
def test_quota_that_expires_before_the_next_run_is_used(tmp_path, monkeypatch, day, per_run, provider, expected):
    monkeypatch.setenv("JSEARCH_QUOTA_RESETS_ON", "2027-01-06")
    history = history_on(tmp_path, day)
    for number in range(per_run):
        history.record_side_request("round", str(number))
    assert history.spare_requests(per_run, provider) == expected


def test_spare_requests_add_toronto_then_other_wordings_then_second_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "remaining_provider_requests", lambda: None)
    monkeypatch.setattr(extract, "NEW_ROLE_SHARE", 0)
    tasks = weekly_search_queries(MONDAY)
    local = next(index for index, task in enumerate(tasks) if place(task) == "Toronto"
                 and task["role_family"] == "data_engineer")
    history = history_on(tmp_path, MONDAY, monthly_budget=47, retry_reserve=2)
    calls = []

    def fetch(task, number):
        calls.append((task["query"], number, task.get("cursor")))
        full = task["query"] == tasks[local]["query"] and number == 1
        return page(10, "next") if full else page(1, prefix=f"call{len(calls)}")

    jobs = extract.collect_all_jobs(tasks, 1, 1, 0, history=history, fetch_page=fetch, use_spare_requests=True, run_id="round")

    # 8 searches lack Toronto this week; the only full Toronto page then gets its second page.
    # The six scarce roles use another wording for the 12 searches that already covered Toronto.
    assert len(calls) == 45 and history.request_counts() == (45, 0)
    assert all(query.endswith(" in Toronto") and number == 1 and cursor is None for query, number, cursor in calls[24:32])
    assert not {query for query, _, _ in calls[24:32]} & {task["query"] for task in tasks}
    other = [query for query, number, cursor in calls[32:44] if number == 1 and cursor is None]
    assert len(set(other)) == 12 and not set(other) & {query for query, _, _ in calls[:32]}
    assert "product analytics" in other[0] and '"junior"' in other[0]
    assert calls[44] == (tasks[local]["query"], 2, "next")
    assert len(jobs) == 10 + 23 + 21
    monkeypatch.setattr("src.formal_collection._select_analysis_jobs", lambda frame: frame.iloc[0:0])
    coverage = json.loads((export_completed_round(history, "usage") / "market-coverage.json").read_text(encoding="utf-8"))
    assert len(coverage["queries"]) == 24 and coverage["raw_rows"] == 54
    assert sum(query["attempts"] for query in coverage["queries"]) == 45


def test_rounds_that_searched_other_cities_can_still_be_exported(tmp_path, monkeypatch):
    tasks = [{**task, "query": f"{task['query']} in Montreal"} for task in SEARCH_QUERIES]
    history = history_on(tmp_path, MONDAY)
    extract.collect_all_jobs(tasks, 1, 1, 0, history=history, fetch_page=lambda *_: page(0), run_id="earlier")
    assert (export_completed_round(history, "usage") / "market-coverage.json").is_file()


def test_failed_extra_search_keeps_the_completed_round(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "remaining_provider_requests", lambda: None)
    calls = []

    def fetch(task, _number):
        calls.append(task)
        if len(calls) > 24:
            raise requests.Timeout("fixture")
        return page(1, prefix=str(len(calls)))

    history = history_on(tmp_path, MONDAY)
    jobs = extract.collect_all_jobs(weekly_search_queries(MONDAY), 1, 1, 0, history=history, fetch_page=fetch,
                                    use_spare_requests=True)
    assert len(calls) == 25 and len(jobs) == 24
    assert history.checkpoint["status"] == "complete"
    assert all(state["status"] == "complete" for state in history.checkpoint["queries"].values())


def test_resumed_round_keeps_its_original_locations(tmp_path):
    history = history_on(tmp_path, MONDAY)
    original = weekly_search_queries(MONDAY)

    def fail_last(task, _number):
        if task["query"] == original[-1]["query"]:
            raise requests.HTTPError("fixture")
        return page(0)

    with pytest.raises(extract.CollectionRunIncomplete):
        extract.collect_all_jobs(original, 1, 1, 0, history=history, fetch_page=fail_last)
    asked = []
    extract.collect_all_jobs(weekly_search_queries(date(2027, 1, 4)), 1, 1, 0, history=history_on(tmp_path, MONDAY),
                             fetch_page=lambda task, _: asked.append(task["query"]) or page(0))
    assert asked == [original[-1]["query"]]


def response(monkeypatch, payload, status=200):
    captured = {}
    reply = requests.Response()
    reply.status_code = status
    monkeypatch.setattr(reply, "json", lambda: payload)
    monkeypatch.setattr(extract, "API_KEY", "fixture")
    monkeypatch.setattr(extract.requests, "get", lambda url, **kwargs: captured.update(kwargs, url=url) or reply)
    return captured


def test_later_pages_send_the_cursor_and_never_a_page_number(monkeypatch):
    task = weekly_search_queries(MONDAY)[0]
    captured = response(monkeypatch, {"status": "OK", "data": {"jobs": [{"job_id": "a"}], "cursor": "second"}})
    first = extract.fetch_jobs_page(task, 1)
    assert first.cursor == "second"
    assert not {"page", "number_pages", "cursor"} & set(captured["params"])
    extract.fetch_jobs_page({**task, "cursor": first.cursor}, 2)
    assert captured["params"]["cursor"] == "second"
    captured.clear()
    assert extract.fetch_jobs_page(task, 2) == [] and not captured


def test_provider_quota_is_optional(monkeypatch):
    response(monkeypatch, {"data": {"quotas": [{"limit": 200, "used": 60, "remaining": 140}]}})
    assert extract.remaining_provider_requests() == 140
    response(monkeypatch, {"data": {}})
    assert extract.remaining_provider_requests() is None
    response(monkeypatch, {}, status=404)
    assert extract.remaining_provider_requests() is None


def test_comparison_uses_at_most_nine_requests_and_prints_counts_only(tmp_path):
    history = history_on(tmp_path, MONDAY)
    calls = []

    def fetch(task, number):
        calls.append(number)
        posted = {"job_country": "CA", "job_city": "Toronto", "job_state": "Ontario", "employer_name": "Private Employer",
                  "job_title": "Data Analyst Intern", "job_description": "Python internship " * 30,
                  "job_posted_at_datetime_utc": datetime.now(timezone.utc).isoformat()}
        jobs = extract.JobsPage([{**posted, "job_id": f"new-{len(calls)}"}])
        jobs.cursor = "next"
        return jobs

    report = compare(history, fetch, lambda: 100)
    assert len(calls) == 9 and history.request_counts() == (9, 0)
    assert "| Toronto | 3 | 3 | 3 | 3 | 3 |" in report
    assert "Private Employer" not in report and "Data Analyst Intern" not in report
    assert not history.active_path.exists()


def test_comparison_reports_an_early_stop(tmp_path):
    def fail(_task, _number):
        raise requests.HTTPError("fixture")
    report = compare(history_on(tmp_path, MONDAY), fail, lambda: 100)
    assert "Requests made: 1" in report and "Stopped early: HTTPError" in report
