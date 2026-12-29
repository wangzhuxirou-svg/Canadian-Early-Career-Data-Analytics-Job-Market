import base64
import copy
import json
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pandas as pd
import pytest

from config.settings import (
    CORE_ROLE_FAMILIES, EARLIER_CONTRACT, NEW_ROLE_CONTRACT, NEW_ROLE_KEYWORDS, QUERY_CONFIG_VERSION, QUERY_MATRICES,
)
from src import prepare_cloudflare_release, prepare_market_review
from src.clean import clean_locations
from src.export_bundle import (
    _candidate_digest, _verify_checksums, build_package, publish_package, validate_package,
)
from src.market_export import used_skills
from src.market_identity import (
    clean_employer, past_season, market_area, merge_postings, outside_canada, posting_id, stated_area,
)
from src.prepare_cloudflare_release import prepare_release
from tests.test_new_roles import store, stored_row

EARLIER_ROLES = CORE_ROLE_FAMILIES - set(NEW_ROLE_KEYWORDS)
FIXTURE = Path(__file__).resolve().parents[1] / "contracts/fixtures/valid_bundle.json"
URL = "https://release-gate-fixture.utoronto.ca/"
QUERY_VERSION = "jsearch-role-career-matrix-v1"


def source_id(posting: str, search: str) -> str:
    return base64.b64encode(f"{posting:A<22}==::{search}".encode()).decode()


def job(posting, search, **changes):
    row = copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["market_jobs"][0])
    row["source_job_id"] = source_id(posting, search)
    row["source_url"] = f"{URL}{posting}"
    row.update(changes)
    row["job_key"] = f"jsearch:{row['source_job_id']}"
    return row


@pytest.mark.parametrize(("title", "expected"), [
    ("Business Analyst - Life Sciences Strategy, NYC", True),
    ("Growth Strategy Data Analyst Intern in Paris, France", True),
    ("Junior Data Scientist Opportunity at TensorOps in Pakistan (Remote)", True),
    ("Data Analytics Summer 2027 Internship- Hybrid -Des Moines, Iowa", True),
    ("Online Data Analyst - French Speakers", False),
    ("Data Analyst Intern - Paris, Ontario", False),
    ("Junior Analyst, US Equities", False),
    ("Data Analyst, Toronto or New York City", False),
    ("Data Analyst Intern", False),
    (None, False),
])
def test_only_titles_that_state_a_foreign_location_are_outside_canada(title, expected):
    assert outside_canada(title) is expected


def test_region_is_unknown_without_a_usable_location():
    jobs = pd.DataFrame({
        "job_state": ["Ontario", "Quebec", None, "British Columbia", "Ontario", None],
        "job_city": [None, None, None, None, "Ottawa", "Toronto"],
    })
    assert clean_locations(jobs)[0]["market_area"].tolist() == [
        "Unknown", "Unknown", "Unknown", "Other Canada", "Other Canada", "Toronto GTA",
    ]


def test_posting_id_ignores_the_part_that_changes_with_each_search():
    assert posting_id(source_id("a", "one")) == posting_id(source_id("a", "two")) != posting_id(source_id("b", "one"))
    assert posting_id("demo1") is None
    assert posting_id(None) is None


def test_repeated_postings_keep_the_first_key_and_the_latest_sighting():
    first = job("a", "one", first_seen_at="2026-10-21T02:00:00Z", market_area="other_canada")
    repeat = job("a", "two", first_seen_at="2026-10-21T02:00:05.5Z", last_seen_at="2026-12-01T00:00:00Z")
    other_city = job("b", "one")
    other_title = job("a", "three", job_title="Senior role", source_url=f"{URL}else")

    rows, represented_by = merge_postings([repeat, other_city, first], [other_title])

    assert {row["job_key"] for row in rows} == {first["job_key"], other_city["job_key"], other_title["job_key"]}
    kept = next(row for row in rows if row["job_key"] == first["job_key"])
    assert kept["first_seen_at"] == "2026-10-21T02:00:00Z"
    assert kept["last_seen_at"] == "2026-12-01T00:00:00Z"
    assert kept["market_area"] == "toronto_gta"
    assert represented_by[repeat["source_job_id"]] == first["source_job_id"]


def published_baseline(tmp_path, jobs):
    """Publish the jobs through the real gate and return the ZIP and its pin."""
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))
    base.update(opportunities=[], organizers=[], market_jobs=sorted(jobs, key=lambda row: row["job_key"]))
    base["manifest"].update(query_config_version=QUERY_VERSION, sample_count=len(jobs))
    for dataset, field in (("courses", "official_url"), ("resources", "source_url")):
        for row in base[dataset]:
            row[field] = URL
    skills = {row["skill_id"]: row for row in base["skills"]}
    for skill in {skill for row in jobs for skill in row["technical_skill_ids"] + row["soft_skill_ids"]}:
        skills.setdefault(skill, {"skill_id": skill, "label": skill, "category": "technical", "aliases": [skill]})
    base["skills"] = sorted(skills.values(), key=lambda row: row["skill_id"])
    market = tmp_path / "market"
    market.mkdir()
    (market / "bundle.json").write_text(json.dumps(base), encoding="utf-8")
    digest = sha256((market / "bundle.json").read_bytes()).hexdigest()
    (market / "SHA256SUMS.txt").write_text(f"{digest}  bundle.json\n", encoding="ascii")
    resources = tmp_path / "resources"
    resources.mkdir()
    for name, rows in (("organizers", []), ("courses", base["courses"]), ("learning_resources", base["resources"])):
        (resources / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    checked = {"source_url": URL, "checked_at": "2026-10-26T16:00:00Z"}
    evidence = {
        "data_mode": "real",
        "market": coverage(base["manifest"]["collected_from"], base["manifest"]["collected_to"], len(jobs)),
        "sources": [
            {"source_id": dataset, "dataset": dataset, "status": "verified_publishable", "usage_ref": "usage",
             "record_ids": [row[field] for row in base[dataset]], **checked}
            for dataset, field in (("courses", "course_id"), ("resources", "resource_id"))
        ] + [{"source_id": "opportunities", "dataset": "opportunities", "status": "checked_no_valid_results",
              "usage_ref": None, "record_ids": [], **checked}],
    }
    (tmp_path / "evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
    package = build_package(market, tmp_path / "package", dataset_version="2.0.1", data_dir=tmp_path / "none",
                            resources_dir=resources, release_evidence_path=tmp_path / "evidence.json")
    published = publish_package(package, tmp_path / "published", attest(tmp_path, package, "2.0.1"))
    archive_path = tmp_path / "baseline.zip"
    with ZipFile(archive_path, "w") as archive:
        for path in published.iterdir():
            archive.write(path, path.name)
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"archiveSha256": sha256(archive_path.read_bytes()).hexdigest(),
                               "datasetVersion": "2.0.1"}), encoding="utf-8")
    return archive_path, pin


def attest(tmp_path, package, version):
    path = tmp_path / f"attestation-{version}.json"
    path.write_text(json.dumps({
        "dataset_version": version, "candidate_sha256": _candidate_digest(_verify_checksums(package)),
        "reviewer": "Reviewer", "approval_ref": "approval",
        "confirmed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "confirmations": {name: True for name in (
            "role_classifications", "course_evidence", "opportunity_dates", "sources_and_usage")},
    }), encoding="utf-8")
    return path


def coverage(collected_from, collected_to, rows, version=QUERY_VERSION):
    return {
        "run_id": "round", "query_config_version": version, "usage_ref": "usage",
        "collected_from": collected_from, "collected_to": collected_to, "raw_rows": rows, "unique_source_jobs": rows,
        "queries": [
            {"role_id": task["role_family"], "career_level": task["search_level"], "attempts": 1,
             "status": "checked_no_valid_results" if index else "verified_publishable",
             "result_count": 0 if index else rows}
            for index, task in enumerate(QUERY_MATRICES[version])
        ],
    }


def prepare(tmp_path, monkeypatch, published, latest, history=(),
            window=("2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z"), version=QUERY_VERSION,
            roles=CORE_ROLE_FAMILIES, stored=()):
    baseline, pin = published_baseline(tmp_path, published)
    round_dir = tmp_path / "round"
    (round_dir / "market").mkdir(parents=True)
    for name, value in (
        ("market-coverage.json", coverage(*window, len(latest), version)),
        ("market/market_jobs.json", latest), ("market/skills.json", []),
    ):
        (round_dir / name).write_text(json.dumps(value), encoding="utf-8")
    history_dir = tmp_path / "history"
    history_dir.mkdir()
    (history_dir / "market_jobs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in history), encoding="utf-8")
    if stored:
        store(history_dir, stored)
    schema = tmp_path / "website-schema.json"
    schema.write_text(json.dumps({"$defs": {"roleId": {"enum": sorted(roles)}}}), encoding="utf-8")
    monkeypatch.setattr(prepare_market_review, "CollectionHistory",
                        lambda _: SimpleNamespace(restore_completed_run=lambda _: None))
    monkeypatch.setattr(prepare_market_review, "export_completed_round", lambda *_: round_dir)
    report = prepare_market_review.prepare_candidate(baseline, pin, history_dir, "round", "2.0.2", tmp_path / "out",
                                                     schema)
    if "sha256" not in report:
        return report, None
    candidate = tmp_path / "out/candidate"
    # The corrected package must still pass the publication gate.
    return report, validate_package(candidate, for_publication=True,
                                    attestation_path=attest(tmp_path, candidate, "2.0.2"))


def test_published_repeats_are_corrected_without_new_jobs(tmp_path, monkeypatch):
    first = job("a", "one", first_seen_at="2026-10-21T02:00:00Z", market_area="other_canada")
    repeat = job("a", "two", first_seen_at="2026-10-21T02:00:05Z", market_area="other_canada")
    abroad = job("b", "one", job_title="Business Analyst, NYC")
    history = [{"source_job_id": row["source_job_id"], "job_province_clean": None, "job_city_clean": None}
               for row in (first, repeat)]

    report, bundle = prepare(tmp_path, monkeypatch, [first, repeat, abroad], [repeat], history)

    assert [row["job_key"] for row in bundle["market_jobs"]] == [first["job_key"]]
    assert bundle["market_jobs"][0]["market_area"] == "unknown"
    assert (report["added"], report["repeated_postings_merged"], report["locations_corrected"]) == (0, 1, 2)
    assert report["outside_canada_removed"] == ["Business Analyst, NYC"]


def test_new_round_adds_only_new_postings_and_keeps_saved_keys(tmp_path, monkeypatch):
    first = job("a", "one")
    seen_again = job("a", "later", first_seen_at="2026-12-01T00:30:00Z", last_seen_at="2026-12-01T00:30:00Z")
    new = job("c", "later", first_seen_at="2026-12-01T00:30:00Z", last_seen_at="2026-12-01T00:30:00Z")
    new_repeat = {**new, "source_job_id": source_id("c", "again"), "job_key": f"jsearch:{source_id('c', 'again')}"}

    report, bundle = prepare(tmp_path, monkeypatch, [first], [seen_again, new, new_repeat])

    rows = {row["job_key"]: row for row in bundle["market_jobs"]}
    assert len(rows) == 2 and report["added"] == 1
    assert rows[first["job_key"]]["first_seen_at"] == first["first_seen_at"]
    assert rows[first["job_key"]]["last_seen_at"] == "2026-12-01T00:30:00Z"


def test_unchanged_round_produces_no_candidate(tmp_path, monkeypatch):
    resources = tmp_path / "current-resources"
    resources.mkdir()
    (resources / "learning_resources.json").write_text(
        json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8"))["resources"]), encoding="utf-8")
    (resources / "courses.json").write_text(
        json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8"))["courses"]), encoding="utf-8")
    monkeypatch.setattr(prepare_market_review, "RESOURCES_DIR", resources)
    first = job("a", "one")
    assert prepare(tmp_path, monkeypatch, [first], [first]) == ({"added": 0}, None)


def test_rule_change_can_add_postings_from_the_published_round(tmp_path, monkeypatch):
    first, recovered = job("a", "one"), job("d", "one", job_title="Data Analytics Intern")
    manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))["manifest"]

    report, bundle = prepare(tmp_path, monkeypatch, [first], [first, recovered],
                             window=(manifest["collected_from"], manifest["collected_to"]))

    assert report["added"] == 1
    assert {row["job_key"] for row in bundle["market_jobs"]} == {first["job_key"], recovered["job_key"]}


def test_recovered_postings_join_the_published_round_in_cumulative_releases(tmp_path, monkeypatch):
    window = ("2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z")
    seen = {"first_seen_at": "2026-12-01T00:30:00Z", "last_seen_at": "2026-12-01T00:30:00Z"}
    old, latest = job("a", "one"), job("c", "one", **seen)
    recovered = job("d", "one", job_title="Data Analytics Intern", **seen)
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    with monkeypatch.context() as patch:
        prepare(tmp_path / "one", patch, [old], [latest], window=window)
    released = publish_package(tmp_path / "one/out/candidate", tmp_path / "released",
                               tmp_path / "one/attestation-2.0.2.json")
    archive_path, pin = tmp_path / "released.zip", tmp_path / "released-pin.json"
    with ZipFile(archive_path, "w") as archive:
        for path in released.iterdir():
            archive.write(path, path.name)
    pin.write_text(json.dumps({"archiveSha256": sha256(archive_path.read_bytes()).hexdigest(),
                               "datasetVersion": "2.0.2"}), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "published_baseline", lambda *_: (archive_path, pin))

    report, bundle = prepare(tmp_path / "two", monkeypatch, [], [latest, recovered], window=window)

    assert report["added"] == 1 and len(bundle["market_jobs"]) == 3
    evidence = json.loads((tmp_path / "two/out/candidate/release_evidence.json").read_text(encoding="utf-8"))
    assert evidence["market_history"]["historical_job_ids"] == [old["source_job_id"]]
    assert set(evidence["market_history"]["latest_job_ids"]) == {latest["source_job_id"], recovered["source_job_id"]}


def software_job(posting, **changes):
    return job(posting, "one", job_title="Software Developer Intern", role_id="software_developer", role_subtype=None,
               career_level="internship", employer_name=f"Employer {posting}", **changes)


def test_a_release_adds_the_new_roles_and_the_postings_stored_before(tmp_path, monkeypatch):
    seen = {"first_seen_at": "2026-12-01T00:30:00Z", "last_seen_at": "2026-12-01T00:30:00Z"}
    first, new = job("a", "one"), software_job("c", **seen)
    stored = [stored_row(source_id("e", "one"), "IT Help Desk Student"),
              stored_row(source_id("f", "one"), "Senior Software Developer")]

    report, bundle = prepare(tmp_path, monkeypatch, [first], [new], version=QUERY_CONFIG_VERSION, stored=stored)

    assert bundle["manifest"]["query_config_version"] == QUERY_CONFIG_VERSION
    assert {row["role_id"] for row in bundle["market_jobs"]} == {first["role_id"], "software_developer", "it_support"}
    assert (report["added"], report["jobs_by_role"]["it_support"], report["jobs_by_role"]["web_developer"]) == (2, 1, 0)
    evidence = json.loads((tmp_path / "out/candidate/release_evidence.json").read_text(encoding="utf-8"))
    assert evidence["market_history"]["latest_job_ids"] == [new["source_job_id"]]
    assert set(evidence["market_history"]["historical_job_ids"]) == {first["source_job_id"], source_id("e", "one")}


def test_new_roles_wait_until_the_website_accepts_them(tmp_path, monkeypatch):
    first, analyst = job("a", "one"), job("b", "one")
    stored = [stored_row(source_id("e", "one"), "IT Help Desk Student")]
    report, bundle = prepare(tmp_path, monkeypatch, [first], [analyst, software_job("c")], roles=EARLIER_ROLES, stored=stored)
    assert report["added"] == 1
    assert {row["role_id"] for row in bundle["market_jobs"]} == {first["role_id"]}


def test_a_new_matrix_waits_until_the_website_accepts_it(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="does not accept the roles"):
        prepare(tmp_path, monkeypatch, [job("a", "one")], [job("b", "one")], version=QUERY_CONFIG_VERSION, roles=EARLIER_ROLES)


def test_release_pin_names_the_contract_that_accepts_its_roles(tmp_path, monkeypatch):
    baseline, pin = published_baseline(tmp_path, [job("a", "one")])
    pin.write_text(json.dumps({"contractCommit": EARLIER_CONTRACT, "datasetVersion": "2.0.0"}), encoding="utf-8")
    package = tmp_path / "published"
    assert prepare_release(package, pin, tmp_path / "earlier")["contractCommit"] == EARLIER_CONTRACT
    bundle = json.loads((package / "bundle.json").read_text(encoding="utf-8"))
    bundle["market_jobs"][0]["role_id"] = "it_support"
    monkeypatch.setattr(prepare_cloudflare_release, "validate_package", lambda *_, **__: bundle)
    assert prepare_release(package, pin, tmp_path / "later")["contractCommit"] == NEW_ROLE_CONTRACT


def test_published_skills_follow_the_current_skill_list(tmp_path, monkeypatch):
    first = job("a", "one", technical_skill_ids=["python"])
    history = [{"source_job_id": first["source_job_id"], "job_description": "Python, R and Java"}]

    report, bundle = prepare(tmp_path, monkeypatch, [first], [first], history)

    assert (report["added"], report["skills_corrected"]) == (0, 1)
    assert bundle["market_jobs"][0]["technical_skill_ids"] == ["java", "python", "r"]
    assert {"java", "python", "r"} <= {row["skill_id"] for row in bundle["skills"]}


def test_description_can_state_a_foreign_work_location():
    assert outside_canada("STAGE : Purchasing Data Analyst", "Position Type: Stage\n\nLocation: Green Campus, Poissy,\n\n, FR\n\nDate")
    assert not outside_canada("Data Analyst Intern", "Location: Toronto, Ontario\nClients in London, UK")
    assert not outside_canada("Data Analyst Intern", "Our location: anywhere. We also work with teams in Paris, France")


@pytest.mark.parametrize(("province", "city", "area"), [
    ("ON", "Scarborough", "Toronto GTA"), ("ON", "Richmond Hill", "Toronto GTA"), ("ON", "Kitchener", "Other Canada"),
    ("BC", "Richmond", "Other Canada"), ("NS", "Milton", "Other Canada"), ("QC", "Laval", "Montreal Metro"),
    ("QC", "Côte-Saint-Luc", "Montreal Metro"), ("QC", "Québec City", "Other Canada"), (None, "Toronto", "Toronto GTA"),
])
def test_metropolitan_regions_include_their_suburbs(province, city, area):
    assert market_area(province, city) == area


def test_copies_on_other_job_sites_join_only_when_they_are_the_same_opening():
    text = "Build reports in SQL and Power BI for the finance team in a hybrid office."
    names = ("first", "same_city", "no_city", "other_city", "other_text", "later")
    rows = {name: job(name[:3] + str(n), "one", posted_date="2026-11-01") for n, name in enumerate(names)}
    rows["same_city"]["employer_name"] = rows["first"]["employer_name"] + ", Inc."
    rows["later"]["posted_date"] = "2027-01-20"
    details = {rows["first"]["source_job_id"]: ("Toronto", text), rows["same_city"]["source_job_id"]: ("Toronto", None),
               rows["no_city"]["source_job_id"]: (None, text.upper()), rows["other_city"]["source_job_id"]: ("Ottawa", text),
               rows["other_text"]["source_job_id"]: (None, "A different job"), rows["later"]["source_job_id"]: ("Toronto", text)}

    merged, represented_by = merge_postings(list(rows.values()), [], details)

    assert len(merged) == 4
    first = rows["first"]["source_job_id"]
    joined = {name for name, row in rows.items() if represented_by[row["source_job_id"]] == represented_by[first]}
    assert joined == {"first", "same_city", "no_city"}


def test_published_jobs_follow_the_current_level_and_role_rules(tmp_path, monkeypatch):
    kept = job("a", "one", job_title="Jr. Data Analyst", career_level="internship", career_level_status="classified",
               role_id="data_analyst", role_subtype=None)
    wrong_level = job("b", "one", job_title="Data Analyst")
    wrong_role = job("c", "one", job_title="Junior Security Operations Analyst")
    history = [{"source_job_id": row["source_job_id"], "job_description": "Tell us at any stage of hiring."}
               for row in (kept, wrong_level, wrong_role)]

    report, bundle = prepare(tmp_path, monkeypatch, [kept, wrong_level, wrong_role], [kept], history,
                             roles=EARLIER_ROLES)

    assert [(row["job_title"], row["career_level"]) for row in bundle["market_jobs"]] == [("Jr. Data Analyst", "entry_level")]
    assert {row["reason"] for row in report["outside_sample_removed"]} == {"career_level", "role"}


def test_published_resources_take_their_current_link(tmp_path, monkeypatch):
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["resources"]
    current = {**rows[0], "source_url": f"{URL}new", "verified_at": "2026-12-01T00:00:00Z"}
    resources = tmp_path / "current-resources"
    resources.mkdir()
    (resources / "learning_resources.json").write_text(json.dumps([current]), encoding="utf-8")
    (resources / "courses.json").write_text(
        json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8"))["courses"]), encoding="utf-8")
    monkeypatch.setattr(prepare_market_review, "RESOURCES_DIR", resources)
    first = job("a", "one")

    report, bundle = prepare(tmp_path, monkeypatch, [first], [first])

    assert report["resources_refreshed"] == 1
    assert bundle["resources"][0]["source_url"] == f"{URL}new"


def test_reviewed_resources_join_a_release_only_for_skills_it_uses(tmp_path, monkeypatch):
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["resources"]
    def resource(name, skills):
        return {**rows[0], "resource_id": name, "skill_ids": skills, "source_url": f"{URL}{name}"}
    resources = tmp_path / "current-resources"
    resources.mkdir()
    (resources / "learning_resources.json").write_text(json.dumps(
        [resource("campus-docker", ["docker"]), *rows, resource("unused-siem", ["siem"])]), encoding="utf-8")
    (resources / "courses.json").write_text(
        json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8"))["courses"]), encoding="utf-8")
    monkeypatch.setattr(prepare_market_review, "RESOURCES_DIR", resources)
    first = job("a", "one", technical_skill_ids=["docker"])

    report, bundle = prepare(tmp_path, monkeypatch, [first], [first])

    assert (report["added"], report["resources_added"]) == (0, 1)
    assert [row["resource_id"] for row in bundle["resources"]] == ["campus-docker", *(row["resource_id"] for row in rows)]
    assert "siem" not in {row["skill_id"] for row in bundle["skills"]}


def test_reviewed_courses_join_a_release_and_replace_older_wording(tmp_path, monkeypatch):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    old = fixture["courses"][0]
    updated = {**old, "official_url": f"{URL}updated", "evidence_text": "Newer evidence.", "verified_at": "2026-12-01T00:00:00Z"}
    new = {**updated, "course_id": "STAZ99H3", "official_url": f"{URL}staz99", "candidate_skill_ids": ["matlab"]}
    resources = tmp_path / "current-resources"
    resources.mkdir()
    (resources / "learning_resources.json").write_text(json.dumps(fixture["resources"]), encoding="utf-8")
    (resources / "courses.json").write_text(json.dumps([updated, *fixture["courses"][1:], new]), encoding="utf-8")
    monkeypatch.setattr(prepare_market_review, "RESOURCES_DIR", resources)
    first = job("a", "one")

    report, bundle = prepare(tmp_path, monkeypatch, [first], [first])

    assert (report["added"], report["courses_added"], report["courses_refreshed"]) == (0, 1, 1)
    courses = {row["course_id"]: row for row in bundle["courses"]}
    assert courses[old["course_id"]]["evidence_text"] == "Newer evidence."
    assert "STAZ99H3" in courses
    assert "matlab" in {row["skill_id"] for row in bundle["skills"]}


def test_jobs_known_only_from_raw_batches_are_corrected_too(tmp_path, monkeypatch):
    kept = job("a", "one", job_title="Junior Data Analyst", market_area="other_canada")
    wrong = job("b", "one", job_title="Data Scientist")
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw/jobs_20261021_000000.jsonl").write_text("".join(json.dumps({
        "job_id": row["source_job_id"], "job_description": "Mentor junior engineers.",
        "job_state": "Ontario", "job_city": "Vaughan"}) + "\n" for row in (kept, wrong)), encoding="utf-8")

    report, bundle = prepare(tmp_path, monkeypatch, [kept, wrong], [kept])

    assert [row["job_title"] for row in bundle["market_jobs"]] == ["Junior Data Analyst"]
    assert bundle["market_jobs"][0]["market_area"] == "toronto_gta"
    assert [row["reason"] for row in report["outside_sample_removed"]] == ["career_level"]


def test_identical_texts_join_across_employer_names_but_sister_postings_do_not():
    words = [f"word{number}" for number in range(200)]
    text, sister, short = " ".join(words), " ".join(words[:190] + [f"other{n}" for n in range(10)]), "Same short text"
    names = {"bank": ("Bank of Montreal", text), "agency": ("Randstad Canada", text), "sister": ("Bank of Montreal", sister),
             "short": ("One", short), "short_copy": ("Two", short)}
    rows = {name: job(name[:4] + str(n), "one", employer_name=employer, posted_date="2026-11-01", job_title=f"Data Analyst {name}")
            for n, (name, (employer, _)) in enumerate(names.items())}
    details = {row["source_job_id"]: ("Toronto", names[name][1]) for name, row in rows.items()}

    merged, represented_by = merge_postings(list(rows.values()), [], details)

    assert len(merged) == 4
    assert represented_by[rows["bank"]["source_job_id"]] == represented_by[rows["agency"]["source_job_id"]]


def test_past_seasons_and_page_text_are_recognized():
    assert past_season("Data Analyst Intern - SUMMER 2025", "2026-11-20")
    assert not past_season("Data Analyst Intern - Fall 2026 / Winter 2027", "2026-11-20")
    assert not past_season("Data Analyst 2025", "2026-11-20")
    assert clean_employer("UMC Inc.   This link will open in a new window") == "UMC Inc."
    assert clean_employer("Posting Date:03/ 12/2026") is None
    assert clean_employer("Kiewit") == "Kiewit"


def test_skills_that_nothing_uses_leave_the_catalog(tmp_path, monkeypatch):
    first, second = job("a", "one", technical_skill_ids=["siem"]), job("b", "two", technical_skill_ids=["sql"])
    history = [{"source_job_id": first["source_job_id"], "job_description": "Entry level role using Python."}]
    template = json.loads(FIXTURE.read_text(encoding="utf-8"))
    template["skills"].append({"skill_id": "siem", "label": "SIEM", "category": "technical", "aliases": ["siem"]})
    fixture = tmp_path / "with-siem.json"
    fixture.write_text(json.dumps(template), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "FIXTURE", fixture)

    _, bundle = prepare(tmp_path, monkeypatch, [first], [first, second], history)

    catalog = {row["skill_id"] for row in bundle["skills"]}
    assert "siem" not in catalog and {"python", "sql"} <= catalog
    assert {skill for row in bundle["opportunities"] for skill in row["skill_ids"]} <= catalog


def test_an_activity_can_bring_a_new_skill_into_the_catalog():
    bundle = {"market_jobs": [], "courses": [], "resources": [{"skill_ids": ["sql"]}], "skills": [],
              "opportunities": [{"skill_ids": ["tensorflow", "teamwork"]}]}
    assert [(row["skill_id"], row["label"]) for row in used_skills(bundle)] == [
        ("sql", "SQL"), ("teamwork", "Teamwork"), ("tensorflow", "TensorFlow")]


@pytest.mark.parametrize(("title", "path", "employer", "province", "expected"), [
    ("Data Science Intern (Toronto Office)", "jobs/view/1", None, None, "Toronto GTA"),
    ("Data Analyst Intern", "job/Toronto---100-Adelaide-St-W/Data-Analyst", "TSX Inc.", None, "Toronto GTA"),
    ("Data Engineer Co-op", "ca/job/data-engineer-co-op--halifax--ee0", "AXIS Capital", None, "Other Canada"),
    ("Data Analyst Intern", "job/montr%C3%A9al-qc", None, "QC", "Montreal Metro"),
    ("Risk Analyst Intern", "job/risk--montreal--toronto--vancouver--e21", None, None, "Unknown"),
    ("Financial Analyst", "jobs/financial-analyst-bank-of-montreal-canada", "BMO", None, "Unknown"),
    ("Data Analyst Co-op", "jobs/data-analyst-university-of-toronto", None, None, "Unknown"),
    ("Junior Analyst", "jobs/junior-analyst-toronto-hydro", "Toronto Hydro", None, "Unknown"),
    ("Junior Analyst, Montreal", "jobs/1", None, "ON", "Unknown"),
    ("Junior Ajax Developer, New York", "jobs/1", None, None, "Unknown"),
    (None, None, None, None, "Unknown"),
])
def test_title_or_link_supplies_a_region_only_when_it_names_one(title, path, employer, province, expected):
    assert stated_area(title, path and f"https://jobs.example/{path}", employer, province) == expected


def test_a_stated_region_never_replaces_the_source_location():
    jobs = pd.DataFrame({
        "job_state": [None, "ON", None], "job_city": [None, "Ottawa", None],
        "job_title": ["Data Analyst Intern, Toronto", "Data Analyst Intern, Toronto", "Data Analyst Intern"],
        "job_apply_link": [None, None, None], "employer_name": [None, None, None],
    })
    assert clean_locations(jobs)[0]["market_area"].tolist() == ["Toronto GTA", "Other Canada", "Unknown"]


def test_published_job_gains_the_region_stated_in_its_title(tmp_path, monkeypatch):
    kept = job("a", "one", job_title="Junior Data Analyst, Toronto", market_area="unknown")
    report, bundle = prepare(tmp_path, monkeypatch, [kept], [], [])
    assert bundle["market_jobs"][0]["market_area"] == "toronto_gta"
    assert report["locations_corrected"] == 1
