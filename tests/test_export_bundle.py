import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.export_bundle import (
    BundleValidationError,
    _candidate_digest,
    _provenance,
    _validate_provenance,
    _verify_checksums,
    _write_checksums,
    _write_package_files,
    build_package,
    publish_package,
    validate_bundle,
    validate_package,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "contracts" / "fixtures"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_base_package(path: Path, bundle: dict) -> Path:
    path.mkdir(parents=True)
    bundle_path = path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    (path / "SHA256SUMS.txt").write_text(f"{digest}  bundle.json\n", encoding="ascii")
    return path


def write_reference_files(path: Path, bundle: dict) -> Path:
    path.mkdir(exist_ok=True)
    for filename, key in (
        ("courses.json", "courses"),
        ("learning_resources.json", "resources"),
    ):
        (path / filename).write_text(
            json.dumps(bundle[key]), encoding="utf-8"
        )
    return path


def test_d7_build_reuses_market_timestamps_and_only_includes_current_approved(
    tmp_path, monkeypatch
):
    fixture_bundle = read_json(FIXTURES / "valid_bundle.json")
    base = copy.deepcopy(fixture_bundle)
    base.pop("opportunities")
    base["opportunities"] = []
    base["organizers"] = []
    market_package = write_base_package(tmp_path / "market", base)

    organizer = read_json(FIXTURES / "valid_bundle.json")["organizers"][0]
    organizer["last_verified_at"] = "2026-10-27T12:00:00Z"
    resource_dir = tmp_path / "resources"
    resource_dir.mkdir()
    write_reference_files(resource_dir, fixture_bundle)
    (resource_dir / "organizers.json").write_text(
        json.dumps([organizer]), encoding="utf-8"
    )

    data_dir = tmp_path / "opportunities"
    (data_dir / "drafts").mkdir(parents=True)
    approved = read_json(FIXTURES / "valid_bundle.json")["opportunities"][0]
    for status, post_id in (("approved", "demo_post"), ("needs_review", "unapproved_post")):
        opportunity = copy.deepcopy(approved)
        opportunity["opportunity_id"] = f"opportunity_{post_id}"
        opportunity["source_post_id"] = post_id
        opportunity["source_post_ids"] = [post_id]
        (data_dir / "drafts" / f"{post_id}.json").write_text(
            json.dumps({"opportunity": {**opportunity, "review_status": status}}),
            encoding="utf-8",
        )
    for post_id in ("demo_post", "unapproved_post"):
        (data_dir / f"{post_id}.json").write_text(
            json.dumps(
                {
                    "collection_status": "complete",
                    "first_seen_at": "2026-10-26T16:00:00Z",
                    "last_seen_at": "2026-10-27T16:00:00Z",
                    "last_fetched_at": "2026-10-27T16:00:00Z",
                }
            ),
            encoding="utf-8",
        )
    monkeypatch.setattr(
        "src.opportunities.review.effective_publishable_opportunity",
        lambda draft, _data_dir: (
            {"opportunity": draft["opportunity"], "eligibility": {
                "decision": "human_approved", "content_revision": draft["opportunity"]["content_revision"],
                "evaluated_at": "2026-10-28T06:00:00Z"}}
            if draft["opportunity"]["review_status"] == "approved"
            else None
        ),
    )

    package_dir = build_package(
        market_package,
        tmp_path / "candidate",
        dataset_version="1.2.3",
        data_dir=data_dir,
        resources_dir=resource_dir,
    )
    result = validate_package(package_dir)

    assert result["manifest"]["collected_from"] == base["manifest"]["collected_from"]
    assert result["manifest"]["collected_to"] == base["manifest"]["collected_to"]
    assert [item["opportunity_id"] for item in result["opportunities"]] == [
        "opportunity_demo_post"
    ]
    provenance = read_json(package_dir / "dataset_provenance.json")
    assert provenance["datasets"]["opportunities"]["collected_from"] == "2026-10-26T16:00:00Z"
    assert provenance["datasets"]["opportunities"]["collected_to"] == "2026-10-27T16:00:00Z"
    assert provenance["datasets"]["courses"]["records"][0]["verified_at"]


def test_invalid_and_damaged_packages_cannot_be_built_or_published(tmp_path):
    invalid = copy.deepcopy(read_json(FIXTURES / "valid_bundle.json"))
    invalid["market_jobs"][0]["role_id"] = "invented_role"
    invalid_package = write_base_package(tmp_path / "invalid", invalid)
    output = tmp_path / "must-not-exist"

    with pytest.raises(BundleValidationError):
        build_package(
            invalid_package,
            output,
            dataset_version="1.2.3",
            data_dir=tmp_path / "empty-data",
        )
    assert not output.exists()
    with pytest.raises(BundleValidationError):
        publish_package(
            invalid_package,
            tmp_path / "bad-published",
            tmp_path / "not-needed-because-package-is-invalid.json",
        )
    assert not (tmp_path / "bad-published").exists()

    damaged = copy.deepcopy(read_json(FIXTURES / "valid_bundle.json"))
    damaged["opportunities"][0]["review_status"] = "needs_review"
    with pytest.raises(BundleValidationError, match="contract validation failed"):
        validate_bundle(damaged)


def test_legacy_manifest_upgrade_is_explicit_and_preserves_market_dates(tmp_path):
    base = copy.deepcopy(read_json(FIXTURES / "valid_bundle.json"))
    base["manifest"]["schema_version"] = "1.0.0"
    market_package = write_base_package(tmp_path / "legacy-market", base)
    (market_package / "manifest.json").write_text(
        json.dumps(base["manifest"]), encoding="utf-8"
    )
    bundle_path = market_package / "bundle.json"
    (market_package / "SHA256SUMS.txt").write_text(
        "\n".join(
            f"{hashlib.sha256((market_package / filename).read_bytes()).hexdigest()}  {filename}"
            for filename in ("bundle.json", "manifest.json")
        )
        + "\n",
        encoding="ascii",
    )
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "organizers.json").write_text("[]", encoding="utf-8")
    write_reference_files(resources, base)

    with pytest.raises(BundleValidationError, match="schema version is stale"):
        build_package(
            market_package,
            tmp_path / "without-upgrade",
            dataset_version="1.2.3",
            data_dir=tmp_path / "empty-data",
            resources_dir=resources,
        )
    result = build_package(
        market_package,
        tmp_path / "upgraded",
        dataset_version="1.2.3",
        data_dir=tmp_path / "empty-data",
        resources_dir=resources,
        upgrade_legacy_manifest=True,
    )
    upgraded = validate_package(result)
    assert upgraded["manifest"]["schema_version"] == "1.1.0"
    assert upgraded["manifest"]["collected_from"] == base["manifest"]["collected_from"]
    assert upgraded["manifest"]["collected_to"] == base["manifest"]["collected_to"]


def test_publication_requires_complete_market_data_and_human_attestation(tmp_path):
    from config.settings import QUERY_MATRICES

    base = copy.deepcopy(read_json(FIXTURES / "valid_bundle.json"))
    base["opportunities"] = []
    base["organizers"] = []
    base["manifest"]["query_config_version"] = "jsearch-role-career-matrix-v1"
    for dataset, field in (
        ("market_jobs", "source_url"), ("courses", "official_url"), ("resources", "source_url")
    ):
        for row in base[dataset]:
            row[field] = "https://release-gate-fixture.utoronto.ca/sample"
    market_package = write_base_package(tmp_path / "market", base)
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "organizers.json").write_text("[]", encoding="utf-8")
    write_reference_files(resources, base)
    sample_count = len(base["market_jobs"])
    evidence = {
        "data_mode": "real",  # Exercise the positive gate using fixture-only evidence.
        "market": {
            "run_id": "test-checkpoint",
            "query_config_version": "jsearch-role-career-matrix-v1",
            "collected_from": base["manifest"]["collected_from"],
            "collected_to": base["manifest"]["collected_to"],
            "usage_ref": "test-usage-record",
            "raw_rows": sample_count,
            "unique_source_jobs": sample_count,
            "queries": [
                {
                    "role_id": task["role_family"], "career_level": task["search_level"],
                    "status": "verified_publishable" if index == 0 else "checked_no_valid_results",
                    "attempts": 1, "result_count": sample_count if index == 0 else 0,
                }
                for index, task in enumerate(QUERY_MATRICES["jsearch-role-career-matrix-v1"])
            ],
        },
        "sources": [
            {
                "source_id": dataset, "dataset": dataset,
                "source_url": "https://release-gate-fixture.utoronto.ca/sample",
                "status": "verified_publishable", "checked_at": "2026-10-26T16:00:00Z",
                "record_ids": [item[id_field] for item in base[dataset]],
                "usage_ref": "test-usage-record",
            }
            for dataset, id_field in (("courses", "course_id"), ("resources", "resource_id"))
        ] + [{
            "source_id": "opportunities", "dataset": "opportunities",
            "source_url": "https://release-gate-fixture.utoronto.ca/sample",
            "status": "checked_no_valid_results", "checked_at": "2026-10-26T16:00:00Z",
            "record_ids": [], "usage_ref": None,
        }],
    }
    evidence_path = tmp_path / "release-evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    package_dir = build_package(
        market_package,
        tmp_path / "candidate",
        dataset_version="1.2.3",
        data_dir=tmp_path / "empty-data",
        resources_dir=resources,
        release_evidence_path=evidence_path,
    )
    with pytest.raises(BundleValidationError, match="release_attestation.json"):
        validate_package(package_dir, for_publication=True)

    checksums = _verify_checksums(package_dir)
    attestation = tmp_path / "attestation.json"
    attestation.write_text(
        json.dumps(
            {
                "dataset_version": "1.2.3",
                "candidate_sha256": _candidate_digest(checksums),
                "reviewer": "Reviewer",
                "approval_ref": "test-approval",
                "confirmed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "confirmations": {
                    "role_classifications": True,
                    "course_evidence": True,
                    "opportunity_dates": True,
                    "sources_and_usage": True,
                },
            }
        ),
        encoding="utf-8",
    )
    published = publish_package(
        package_dir, tmp_path / "published", attestation
    )
    assert (published / "release_attestation.json").is_file()
    validate_package(published, for_publication=True, require_provenance=True)
    assert _candidate_digest(_verify_checksums(published)) == _candidate_digest(checksums)

    released_evidence = package_dir / "release_evidence.json"
    approved_bytes = released_evidence.read_bytes()
    changed = copy.deepcopy(evidence)
    changed["market"]["usage_ref"] = "changed-usage-record"
    released_evidence.write_text(json.dumps(changed), encoding="utf-8")
    _write_checksums(package_dir)
    with pytest.raises(BundleValidationError, match="candidate_sha256"):
        validate_package(package_dir, for_publication=True, attestation_path=attestation)
    changed["data_mode"] = "synthetic"
    released_evidence.write_text(json.dumps(changed), encoding="utf-8")
    _write_checksums(package_dir)
    with pytest.raises(BundleValidationError, match="Synthetic"):
        validate_package(package_dir, for_publication=True, attestation_path=attestation)
    released_evidence.write_bytes(approved_bytes)
    _write_checksums(package_dir)
    extra = package_dir / "unlisted.txt"
    extra.write_text("Unlisted", encoding="utf-8")
    with pytest.raises(BundleValidationError, match="unexpected files"):
        validate_package(package_dir, for_publication=True, attestation_path=attestation)
    extra.unlink()

    partial = copy.deepcopy(base)
    partial["manifest"]["run_status"] = "partial"
    partial_package = write_base_package(tmp_path / "partial-market", partial)
    candidate = build_package(
        partial_package,
        tmp_path / "partial-candidate",
        dataset_version="1.2.4",
        data_dir=tmp_path / "empty-data",
        resources_dir=resources,
    )
    with pytest.raises(BundleValidationError, match="not complete"):
        publish_package(candidate, tmp_path / "blocked", attestation)
    assert not (tmp_path / "blocked").exists()

    legacy = build_package(
        market_package, tmp_path / "legacy-candidate", dataset_version="1.2.5",
        data_dir=tmp_path / "empty-data", resources_dir=resources,
    )
    with pytest.raises(BundleValidationError, match="schema version 2.0.0"):
        publish_package(legacy, tmp_path / "legacy-publish", attestation)


@pytest.mark.parametrize("human", [False, True])
def test_synthetic_d6_merged_partial_candidate_reaches_bundle(tmp_path, monkeypatch, human):
    from src.opportunities import triage
    from src.opportunities.drafts import atomic_json
    from src.opportunities.review import effective_publishable_opportunity
    from src.export_bundle import _current_opportunities

    now = datetime(2026, 10, 28, 6, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    monkeypatch.setattr(triage, "datetime", Clock)
    data = tmp_path / "posts"
    captions = [
        "UTSFC 2026 is open for registration!\nJoin us on November 15, 2026 at Hart House. Link in bio.",
        "The runway is ready for UTSFC 2026!\nJoin us for our case competition.\nNovember 15, 2026 | 9 AM - 5 PM\nHart House\nRegister now via link in bio.",
    ]
    for index, caption in enumerate(captions):
        post_id = f"post{index}"
        atomic_json(data / f"{post_id}.json", {
            "source": "instagram", "source_post_id": post_id, "organizer_id": "ds3_utsc",
            "source_url": f"https://www.instagram.com/p/{post_id}/",
            "posted_at": f"2026-10-2{index + 3}T16:00:00Z", "caption_raw": caption,
            "caption_status": "available", "media": [], "media_completeness": "partial",
            "first_seen_at": "2026-10-28T05:00:00Z", "last_seen_at": "2026-10-28T05:00:00Z",
            "last_fetched_at": "2026-10-28T05:00:00Z", "content_hash": str(index) * 64,
            "collection_status": "partial", "errors": ["Optional image missing"]})
    report = triage.reprocess(data, now)
    assert report["counts"] == {"auto_candidate": 1, "merged_duplicate": 1}
    group = read_json(data / "event_groups/post0.json")["draft"]["opportunity"]
    ledger = data / "review_overrides" / f"{group['opportunity_id']}.json"
    if human:
        atomic_json(ledger, {"content_revision": group["content_revision"],
                            "review_status": "approved", "field_overrides": {},
                            "updated_at": "2026-10-28T05:30:00Z"})
    base = read_json(FIXTURES / "valid_bundle.json")
    market = write_base_package(tmp_path / "market", base)
    package = build_package(market, tmp_path / "candidate", dataset_version="2.0.0", data_dir=data)
    bundle = validate_package(package, require_provenance=True)
    assert len(bundle["opportunities"]) == 1
    with pytest.raises(BundleValidationError, match="unverified organizer"):
        validate_package(package, for_publication=True)
    item = bundle["opportunities"][0]
    assert item["source_post_ids"] == ["post0", "post1"]
    assert item["start_at"] == "2026-11-15T14:00:00Z"
    assert item["end_at"] == "2026-11-15T22:00:00Z"
    assert item["review_status"] == "approved"
    eligibility = read_json(package / "dataset_provenance.json")["datasets"]["opportunities"]["records"][0]["eligibility"]
    assert eligibility["decision"] == ("human_approved" if human else "auto_candidate")
    if not human:
        provenance_path = package / "dataset_provenance.json"
        provenance = read_json(provenance_path)
        provenance["datasets"]["opportunities"]["records"][0]["eligibility"]["decision"] = "human_approved"
        provenance_path.write_text(json.dumps(provenance), encoding="utf8")
        checksum_path = package / "SHA256SUMS.txt"
        bundle_entry = next(
            line for line in checksum_path.read_text(encoding="ascii").splitlines()
            if line.endswith("  bundle.json")
        )
        checksum_path.write_text(bundle_entry + "\n", encoding="ascii")
        with pytest.raises(BundleValidationError, match="do not cover: .*dataset_provenance"):
            validate_package(package, require_provenance=True)
    assert read_json(data / "drafts/post0.json")["opportunity"]["review_status"] != "approved"
    assert read_json(data / "post0.json")["collection_status"] == "partial"
    if not human:
        assert not ledger.exists()
    # Current rejection cannot be bypassed by the automatic path.
    atomic_json(ledger, {"content_revision": group["content_revision"],
                        "review_status": "rejected", "field_overrides": {}})
    assert _current_opportunities(data, read_json(ROOT / "resources/organizers.json"))[0] == []
    ledger.unlink()
    # Changing a contributing source invalidates the merged candidate.
    raw = read_json(data / "post1.json")
    raw["content_hash"] = "f" * 64
    atomic_json(data / "post1.json", raw)
    assert effective_publishable_opportunity(read_json(data / "drafts/post0.json"), data, now) is None


@pytest.mark.parametrize("fields, now_text, expected", [
    ({"deadline_at": "2026-10-28T13:00:00Z"}, "2026-10-28T16:00:00Z", "expired_deadline"),
    ({"deadline_at": "2026-10-28T16:00:00Z"}, "2026-10-28T16:00:00Z", "expired_deadline"),
    ({"start_date": "2026-10-27", "end_date": "2026-10-29"}, "2026-10-28T16:00:00Z", None),
    ({"start_date": "2026-10-27", "end_at": "2026-10-29T16:00:00Z"}, "2026-10-28T16:00:00Z", None),
    ({"deadline_date": "2026-10-28"}, "2026-10-29T03:59:59Z", None),
    ({"deadline_date": "2026-10-28"}, "2026-10-29T04:00:00Z", "expired_deadline"),
    ({"start_date": "2026-10-28"}, "2026-10-28T23:00:00Z", None),
])
def test_shared_expiry_policy(fields, now_text, expected):
    from src.opportunities.temporal import expiration_reason
    assert expiration_reason({"kind": "event", **fields}, datetime.fromisoformat(now_text)) == expected


def test_publication_rechecks_exact_event_deadline(tmp_path):
    now = datetime.now(timezone.utc)
    base = read_json(FIXTURES / "valid_bundle.json")
    item = base["opportunities"][0]
    base["organizers"][0]["last_verified_at"] = "2026-10-27T12:00:00Z"
    # Keep all fields schema-valid, then place a deadline earlier on the same day.
    item.update(kind="event", deadline_date=now.date().isoformat(),
                deadline_at=now.replace(hour=0, minute=0, second=0).isoformat().replace("+00:00", "Z"),
                deadline_precision="datetime")
    rows = [{"opportunity_id": item["opportunity_id"], "eligibility": {
        "decision": "auto_candidate", "content_revision": item["content_revision"],
        "evaluated_at": now.isoformat()}, "source_post_ids": [
            {"source_post_id": post_id, "first_seen_at": now.isoformat(),
             "last_seen_at": now.isoformat(), "last_fetched_at": now.isoformat()}
            for post_id in item["source_post_ids"]]}]
    package = tmp_path / "candidate"
    package.mkdir()
    _write_package_files(package, base, _provenance(base, rows))
    with pytest.raises(BundleValidationError, match="expired_deadline"):
        validate_package(package, for_publication=True)


def test_release_requires_individual_human_opportunity_approval():
    bundle = read_json(FIXTURES / "valid_bundle.json")
    bundle["manifest"]["schema_version"] = "2.0.0"
    opportunity = bundle["opportunities"][0]
    observed_at = "2026-10-26T16:00:00Z"
    evidence = _provenance(bundle, [{
        "opportunity_id": opportunity["opportunity_id"],
        "eligibility": {
            "decision": "auto_candidate",
            "content_revision": opportunity["content_revision"],
            "evaluated_at": observed_at,
        },
        "source_post_ids": [
            {
                "source_post_id": source_id,
                "first_seen_at": observed_at,
                "last_seen_at": observed_at,
                "last_fetched_at": observed_at,
            }
            for source_id in opportunity["source_post_ids"]
        ],
    }])
    _validate_provenance(bundle, evidence)
    with pytest.raises(BundleValidationError, match="current human approval"):
        _validate_provenance(bundle, evidence, for_publication=True)
    evidence["datasets"]["opportunities"]["records"][0]["eligibility"]["decision"] = "human_approved"
    _validate_provenance(bundle, evidence, for_publication=True)


@pytest.fixture
def d7_candidate(tmp_path):
    bundle = read_json(FIXTURES / "valid_bundle.json")
    bundle["opportunities"] = []
    bundle["organizers"] = []
    package = tmp_path / "candidate"
    package.mkdir()
    _write_package_files(package, bundle, _provenance(bundle, []))
    return package


@pytest.mark.parametrize("filename", [
    "bundle.json", "manifest.json", "market_jobs.json", "skills.json",
    "organizers.json", "courses.json", "learning_resources.json",
    "opportunities.json", "reference_statistics.json", "dataset_provenance.json",
    "release_attestation.template.json", "SHA256SUMS.txt",
])
def test_d7_rejects_missing_required_file(d7_candidate, filename):
    (d7_candidate / filename).unlink()
    with pytest.raises(BundleValidationError, match="missing"):
        validate_package(d7_candidate)


@pytest.mark.parametrize("case, message", [
    ("missing_coverage", "do not cover"),
    ("duplicate", "Duplicate checksum"),
    ("case_alias", "Duplicate checksum"),
    ("unsafe_path", "invalid entry"),
    ("modified", "checksum mismatch"),
])
def test_d7_rejects_invalid_checksums_without_publishing(d7_candidate, tmp_path, case, message):
    checksum = d7_candidate / "SHA256SUMS.txt"
    lines = checksum.read_text(encoding="ascii").splitlines()
    provenance_line = next(line for line in lines if line.endswith("  dataset_provenance.json"))
    if case in {"missing_coverage", "modified"}:
        provenance = d7_candidate / "dataset_provenance.json"
        provenance.write_text(provenance.read_text(encoding="utf8") + " ", encoding="utf8")
    if case == "missing_coverage":
        lines.remove(provenance_line)
    elif case == "duplicate":
        lines.append(provenance_line)
    elif case == "case_alias":
        lines.append(provenance_line.replace("dataset_provenance.json", "DATASET_PROVENANCE.json"))
    elif case == "unsafe_path":
        lines.append(f"{'0' * 64}  ../bundle.json")
    checksum.write_text("\n".join(lines) + "\n", encoding="ascii")

    with pytest.raises(BundleValidationError, match=message):
        validate_package(d7_candidate, require_provenance=True)
    output = tmp_path / "published"
    with pytest.raises(BundleValidationError, match=message):
        publish_package(d7_candidate, output, tmp_path / "unused.json")
    assert not output.exists()


@pytest.mark.parametrize("case, message", [
    ("job_count", "job_count"),
    ("analyzable_description_count", "analyzable_description_count"),
    ("mention_count", "skill rows"),
    ("mention_rate", "skill rows"),
    ("missing_skill", "skill rows"),
    ("duplicate_skill", "duplicate skill_id"),
    ("invalid_shape", "contract validation failed"),
])
def test_d7_rejects_incorrect_statistics_with_valid_checksums(d7_candidate, case, message):
    path = d7_candidate / "reference_statistics.json"
    stats = read_json(path)
    if case in {"job_count", "analyzable_description_count"}:
        stats[case] += 1
    elif case == "mention_count":
        stats["skills"][0][case] += 1
    elif case == "mention_rate":
        row = stats["skills"][0]
        row[case] = row[case] * 0.99999 if row[case] else 0.00001
    elif case == "missing_skill":
        stats["skills"].pop()
    elif case == "duplicate_skill":
        stats["skills"].append(stats["skills"][0])
    elif case == "invalid_shape":
        del stats["skills"][0]["mention_rate"]
    path.write_text(json.dumps(stats), encoding="utf8")
    _write_checksums(d7_candidate)

    with pytest.raises(BundleValidationError, match=message):
        validate_package(d7_candidate)


def _poster_sessions(*starts):
    first = read_json(FIXTURES / "valid_bundle.json")["opportunities"][0]
    return [{**first, "opportunity_id": f"club_session_{number}", "title": "Kickoff Seminars",
             "start_date": start[:10], "start_at": start, "end_date": None, "end_at": None,
             "date_precision": "datetime", "start_precision": "datetime"}
            for number, start in enumerate(starts)]


def test_same_named_poster_sessions_get_titles_the_website_accepts():
    from src.export_bundle import _separate_session_titles, session_name

    sessions = _poster_sessions("2027-01-07T19:30:00Z", "2027-01-12T18:30:00Z", "2027-01-13T18:30:00Z")
    bundle = read_json(FIXTURES / "valid_bundle.json")
    bundle["opportunities"] = sessions
    # The website refuses the whole release here, so the package must be refused too.
    with pytest.raises(BundleValidationError, match="multiple opportunities"):
        validate_bundle(bundle)
    _separate_session_titles(sessions)
    assert [item["title"] for item in sessions] == [
        "Kickoff Seminars — Jan 7", "Kickoff Seminars — Jan 12", "Kickoff Seminars — Jan 13"]
    assert {session_name(item["title"]) for item in sessions} == {"kickoff seminars"}
    validate_bundle(bundle)


def test_session_titles_use_toronto_time_within_a_day_and_leave_single_sessions_alone():
    from src.export_bundle import _separate_session_titles

    same_day = _poster_sessions("2027-01-07T15:00:00Z", "2027-01-07T19:30:00Z")
    _separate_session_titles(same_day)
    assert [item["title"] for item in same_day] == ["Kickoff Seminars — Jan 7, 10:00", "Kickoff Seminars — Jan 7, 14:30"]
    single = _poster_sessions("2027-01-07T15:00:00Z")
    _separate_session_titles(single)
    assert single[0]["title"] == "Kickoff Seminars"
