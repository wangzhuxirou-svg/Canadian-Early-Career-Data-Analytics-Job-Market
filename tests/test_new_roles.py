import json
from datetime import date, datetime, timedelta, timezone

import pytest

from config.settings import CORE_ROLE_FAMILIES, NEW_ROLE_KEYWORDS, NEW_ROLE_QUERIES, SEARCH_QUERIES, weekly_search_queries
from src import extract, new_roles
from src.export_bundle import CONTRACTS_DIR
from src.history import CollectionHistory

MONDAY = date(2027, 2, 1)


def history_on(folder, day=MONDAY, run="round"):
    history = CollectionHistory(folder, clock=lambda: datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc))
    history.run_id = run
    return history


@pytest.mark.parametrize(("title", "role"), [
    ("Software Developer Co-op (Winter 2027)", "software_developer"),
    ("Full Stack Developer Intern", "software_developer"),
    ("Junior Front-End Developer", "web_developer"),
    ("Web Developer Intern", "web_developer"),
    ("Actuarial Analyst - Co-Op", "actuarial_analyst"),
    ("Statistical Programmer, New Grad", "statistical_analyst"),
    ("Cyber Security Co-Op / Intern (Winter 2027)", "cybersecurity_analyst"),
    ("Security Operations Analyst Intern", "cybersecurity_analyst"),
    ("IT Help Desk Student", "it_support"),
    ("Software Engineer (Data) (Co-op / Intern)", None),  # Already a published data engineer.
    ("Data Scientist Intern", None),
    ("Business Development Intern", None),
])
def test_new_roles_do_not_take_titles_from_published_roles(title, role):
    assert new_roles.classify_new_role(title) == role


def test_new_roles_match_the_contract_but_are_not_released():
    enum = json.loads((CONTRACTS_DIR / "schemas/common.schema.json").read_text(encoding="utf-8"))["$defs"]["roleId"]["enum"]
    assert set(enum) == CORE_ROLE_FAMILIES | set(NEW_ROLE_QUERIES)
    assert set(NEW_ROLE_KEYWORDS) == set(NEW_ROLE_QUERIES)
    assert not CORE_ROLE_FAMILIES & set(NEW_ROLE_QUERIES)
    assert len(SEARCH_QUERIES) == 24


def test_searches_rotate_and_alternate_between_toronto_and_canada(tmp_path):
    calls = []

    def fetch(task, _):
        calls.append(task["query"])
        return []

    for week in range(4):
        history = history_on(tmp_path, date.fromordinal(MONDAY.toordinal() + 7 * week), f"round{week}")
        assert new_roles.collect(history, 9, fetch, extract.add_track_fields) == (9, True)
        assert new_roles.collect(history, 0, fetch, extract.add_track_fields) == (0, True)
    assert len(set(calls)) == 36
    assert all(query.endswith(" in Toronto") for query in calls[:18])
    assert not any(query.endswith(" in Toronto") for query in calls[18:])


def test_round_keeps_new_roles_out_of_its_result_and_inside_the_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "remaining_provider_requests", lambda: None)
    history = history_on(tmp_path)

    def fetch(task, _):
        new = task["role_family"] in NEW_ROLE_QUERIES
        return [{
            "job_id": f"{task['role_family']}-{task['search_level']}", "employer_name": "Employer",
            "job_title": "Software Developer Intern" if new else "Data Analyst Intern", "job_country": "CA",
            "job_state": "Ontario", "job_city": "Toronto", "job_employment_type": "Internship",
            "job_posted_at_datetime_utc": (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(), "job_description": "Write software. " * 50,
        }]

    jobs = extract.collect_all_jobs(weekly_search_queries(MONDAY), 1, 1, 0, history=history, fetch_page=fetch,
                                    use_spare_requests=True, run_id="round")

    # Four Mondays share 180 requests: 24 searches and 21 extras, of which 10 are for new roles.
    assert history.request_counts() == (45, 0)
    assert not {job["role_family"] for job in jobs} & set(NEW_ROLE_QUERIES)
    assert len((tmp_path / "new_roles/jobs.jsonl").read_text(encoding="utf-8").splitlines()) == 10
    # The ten rows are one posting; the count joins them.
    assert "- software_developer: 1" in new_roles.summary(history)


def test_failed_search_stops_the_extras_but_keeps_stored_rows(tmp_path):
    def fetch(task, _):
        if task["role_family"] == "actuarial_analyst":
            raise TimeoutError
        return [{"job_id": task["role_family"], "job_title": "Web Developer"}]

    history = history_on(tmp_path)
    assert new_roles.collect(history, 9, fetch, extract.add_track_fields) == (3, False)
    assert len((tmp_path / "new_roles/jobs.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    # Resuming the same round repeats only what is missing.
    assert new_roles.collect(history, 99, lambda *_: [], extract.add_track_fields) == (16, True)


def test_summary_without_stored_rows(tmp_path):
    assert "- it_support: 0" in new_roles.summary(history_on(tmp_path))
