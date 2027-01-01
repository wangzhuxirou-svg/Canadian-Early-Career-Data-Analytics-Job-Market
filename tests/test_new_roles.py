import json
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from config.settings import (
    CORE_ROLE_FAMILIES, NEW_ROLE_KEYWORDS, QUERY_CONFIG_VERSION, QUERY_MATRICES, RETIRED_ROLE_QUERIES, ROLE_QUERIES,
    SEARCH_QUERIES,
)
from src.export_bundle import CONTRACTS_DIR
from src.feature_engineering import classify_role_title
from src.new_roles import stored_jobs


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
    ("Software Engineer (Data) (Co-op / Intern)", "data_engineer"),
    ("Data Scientist Intern", "data_scientist"),
    ("Business Development Intern", "outside_scope"),
])
def test_later_roles_do_not_take_titles_from_earlier_roles(title, role):
    assert classify_role_title(title) == role


@pytest.mark.parametrize(("title", "role"), [
    ("Software Intern", "software_developer"),
    ("Junior Programmer", "software_developer"),
    ("Developer Devops - 4 Months Co-Op Internship", "software_developer"),
    ("Software Engineer Intern, Machine Learning", "software_developer"),
    ("Intern – IT Analyst", "it_support"),
    ("Information Technology Co-op", "it_support"),
    ("IT Business Analyst Intern", "business_analyst"),
    ("Statistics Intern", "statistical_analyst"),
    ("Machine Learning Engineer Intern", "data_scientist"),
    ("Winter 2027 Co-op: AI Specialist Intern (4 months)", "data_scientist"),
    ("Front End React Intern", "web_developer"),
    ("Junior Backend Engineer", "software_developer"),
    # A field alone is not enough, and neither is a level beside another kind of work.
    ("Machine Learning Engineer", "other"),
    ("AI Trainer - Entry Level", "other"),
    ("Software Sales Intern", "other"),
    ("Statistics Canada Student Program", "other"),
    ("Recreation Programmer Student", "other"),
    ("Junior Curriculum Developer", "other"),
    ("Business Intelligence (BI) Developer Intern", "other"),
    ("Front End Cashier - Entry Level", "other"),
    ("Junior Front End Loader Operator", "other"),
    ("Front End Engineering Design Intern", "other"),
])
def test_student_titles_that_name_only_a_field(title, role):
    assert classify_role_title(title) == role


def test_the_first_matrix_keeps_its_wording():
    # A saved round of the first version is checked against these exact queries.
    queries = {task["role_family"]: task["role_query"] for task in QUERY_MATRICES["jsearch-role-career-matrix-v1"]}
    assert queries["data_scientist"] == "data scientist"
    assert queries["data_engineer"] == '"data engineer" OR "etl developer"'


def test_matrices_name_their_exact_roles():
    enum = json.loads((CONTRACTS_DIR / "schemas/common.schema.json").read_text(encoding="utf-8"))["$defs"]["roleId"]["enum"]
    assert set(enum) == CORE_ROLE_FAMILIES
    assert set(NEW_ROLE_KEYWORDS) < set(ROLE_QUERIES)
    assert set(ROLE_QUERIES) | set(RETIRED_ROLE_QUERIES) == CORE_ROLE_FAMILIES
    earlier = QUERY_MATRICES["jsearch-role-career-matrix-v1"]
    assert {task["role_family"] for task in earlier} == CORE_ROLE_FAMILIES - set(NEW_ROLE_KEYWORDS)
    assert (len(earlier), len(SEARCH_QUERIES)) == (24, 33)
    assert QUERY_MATRICES[QUERY_CONFIG_VERSION] is SEARCH_QUERIES
    # Five weekly rounds fit in the 180 requests of a month.
    assert 5 * len(SEARCH_QUERIES) <= 180


def stored_row(job_id, title, **changes):
    now = datetime.now(timezone.utc)
    return {
        "job_id": job_id, "employer_name": "Employer", "job_title": title, "job_country": "CA",
        "job_state": "Ontario", "job_city": "Toronto", "job_employment_type": "Internship",
        "job_posted_at_datetime_utc": (now - timedelta(days=3)).isoformat(),
        "job_description": "Write software in Python. " * 50, "job_apply_link": f"https://jobs.utoronto.ca/{job_id}",
        "source": "jsearch", "collected_at_utc": now.isoformat(), "search_query": "software developer",
        "role_family": "software_developer", "search_level": "internship", "role_query": "", "page_number": 1, **changes,
    }


def store(history_dir, rows):
    (history_dir / "new_roles").mkdir()
    (history_dir / "new_roles/jobs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_stored_postings_meet_the_usual_rules(tmp_path):
    assert stored_jobs(tmp_path).empty
    store(tmp_path, [
        stored_row("1", "Software Developer Intern"), stored_row("2", "Senior Software Developer"),
        stored_row("3", "Data Analyst Intern"), stored_row("4", "IT Help Desk Student", job_country="US"),
        stored_row("5", "Actuarial Intern"),
    ])
    assert Counter(stored_jobs(tmp_path)["classified_role_family"]) == {"software_developer": 1, "actuarial_analyst": 1}


def test_blank_dates_and_countries_do_not_drop_student_postings(tmp_path):
    def row(job_id, title="Software Developer Intern", text="", **changes):
        return stored_row(job_id, title, job_description=text + " Write software in Python. " * 50, **changes)
    store(tmp_path, [
        row("undated", job_posted_at_datetime_utc=None),
        row("last-year", "Software Developer Intern - Summer 2025", job_posted_at_datetime_utc=None),
        row("text", text="Location: Hybrid in Ottawa.", job_country=None, job_city=None, job_state=None),
        row("title", "Software Developer Intern (Canada)", job_country=None, job_city=None, job_state=None),
        row("nothing", job_country=None, job_city=None, job_state=None),
        row("both", text="Offices in the US and Canada.", job_country=None, job_city=None, job_state=None),
        row("abroad", text="Work with our Toronto team.", job_country="US"),
    ])
    assert set(stored_jobs(tmp_path)["job_id"]) == {"undated", "text", "title"}
