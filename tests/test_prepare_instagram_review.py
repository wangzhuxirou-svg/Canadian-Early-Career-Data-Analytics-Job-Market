from datetime import datetime, timezone
import json
from tarfile import open as open_tar

import pytest

from src import prepare_instagram_review


@pytest.mark.parametrize(
    ("kind", "start_date", "deadline_date", "decision", "registration_url", "caption", "expected"),
    [
        ("event", "2026-12-15", None, "human_approved", None, "", True),
        ("ongoing_opportunity", None, "2027-01-01", "auto_candidate", None, "", True),
        ("ongoing_opportunity", None, None, "human_approved", "https://forms.gle/testApplication", "", True),
        ("ongoing_opportunity", None, None, "auto_candidate", "https://forms.gle/testApplication", "", False),
        ("ongoing_opportunity", None, None, "human_approved", None, "Academic Advising for Black Students. Every Thursday from 11 a.m. to 1 p.m. No booking required.", True),
        ("ongoing_opportunity", None, None, "auto_candidate", None, "Academic Advising for Black Students. No booking required.", False),
    ],
)
def test_verified_organizer_can_enter_candidate(
    tmp_path, monkeypatch, kind, start_date, deadline_date, decision, registration_url, caption, expected
):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz") as state:
        if caption:
            from io import BytesIO
            from tarfile import TarInfo
            content = json.dumps({"caption_raw": caption}).encode()
            member = TarInfo("data/opportunities/reviewed_activity.json")
            member.size = len(content)
            state.addfile(member, BytesIO(content))
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    source_url = "https://www.instagram.com/p/reviewed_activity/"
    opportunity = {
        "opportunity_id": "instagram-reviewed",
        "organizer_id": "ds3_utsc",
        "source_url": source_url,
        "source_post_ids": ["reviewed_activity"],
        "source_post_id": "reviewed_activity",
        "title": "Data workshop",
        "kind": kind,
        "start_date": start_date,
        "deadline_date": deadline_date,
        "registration_url": registration_url,
        "verified_at": "2026-12-03T22:00:00Z",
        "time_commitment": "Thursdays 11 a.m. – 1 p.m." if "Every Thursday" in caption else None,
    }
    provenance = {
        "opportunity_id": opportunity["opportunity_id"],
        "eligibility": {"decision": decision},
    }
    monkeypatch.setattr(
        prepare_instagram_review, "_current_opportunities",
        lambda *_: ([opportunity], [provenance]),
    )
    organizer = {"organizer_id": "ds3_utsc", "enabled": True, "last_verified_at": "2026-12-03T22:00:00Z"}
    registry = tmp_path / "organizers.json"
    registry.write_text(json.dumps([organizer]), encoding="utf-8")
    monkeypatch.setattr(prepare_instagram_review, "ORGANIZERS_PATH", registry)
    source = "https://sop.utoronto.ca/group/data-science/"
    source_registry = tmp_path / "organizer_sources.json"
    source_registry.write_text(json.dumps({"ds3_utsc": source}), encoding="utf-8")
    monkeypatch.setattr(prepare_instagram_review, "ORGANIZER_VERIFICATION_SOURCES", source_registry)
    bundle = {"organizers": [], "opportunities": []}
    records, evidence = [], {"sources": []}

    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, records, evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 4, tzinfo=timezone.utc),
    )

    if not expected:
        assert changes == records == evidence["sources"] == []
        return
    assert [change["change"] for change in changes] == ["added"]
    assert bundle["opportunities"] == [opportunity]
    if "Every Thursday" in caption:
        assert bundle["opportunities"][0]["time_commitment"] == "Thursdays 11 a.m. – 1 p.m."
    assert bundle["organizers"] == [organizer]
    assert records == [provenance]
    organizer_evidence, activity_evidence = evidence["sources"]
    assert organizer_evidence == {
        "source_id": "organizers-ds3_utsc",
        "dataset": "organizers",
        "source_url": source,
        "status": "verified_publishable",
        "checked_at": organizer["last_verified_at"],
        "record_ids": ["ds3_utsc"],
        "usage_ref": "https://github.com/owner/repo/actions/runs/1",
    }
    assert activity_evidence["source_url"] == source_url


def test_candidate_build_timestamp_follows_reprocessing(tmp_path, monkeypatch):
    from hashlib import sha256
    from zipfile import ZipFile

    module = prepare_instagram_review
    baseline = tmp_path / "baseline.zip"
    names = module.D7_CHECKSUM_FILES | {module.RELEASE_ATTESTATION, module.RELEASE_EVIDENCE, "SHA256SUMS.txt"}
    with ZipFile(baseline, "w") as archive:
        for name in names:
            archive.writestr(name, "{}")
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"archiveSha256": sha256(baseline.read_bytes()).hexdigest(), "datasetVersion": "old"}), encoding="utf-8")
    bundle = {"manifest": {"dataset_version": "old"}, "opportunities": [], "market_jobs": [], "courses": [],
              "resources": [], "skills": []}
    monkeypatch.setattr(module, "validate_package", lambda _: bundle)
    evidence = {"sources": []}
    original_read = module.read_json
    def read(path):
        if path.name == module.RELEASE_EVIDENCE:
            return evidence
        if path.name == "dataset_provenance.json":
            return {"datasets": {"opportunities": {"records": []}}}
        return original_read(path)
    monkeypatch.setattr(module, "read_json", read)
    ticks = iter([datetime(2026, 12, 22, 14, 0, 0, tzinfo=timezone.utc), datetime(2026, 12, 22, 14, 1, 0, tzinfo=timezone.utc)])
    class Clock:
        @staticmethod
        def now(_):
            return next(ticks)
    monkeypatch.setattr(module, "datetime", Clock)
    def merge(*args):
        evidence["sources"].append({"dataset": "organizers", "checked_at": "2026-12-22T14:00:30Z"})
        return [{"change": "added"}]
    monkeypatch.setattr(module, "merge_instagram_activities", merge)
    monkeypatch.setattr(module, "_provenance", lambda *_: {})
    def validate(bundle, evidence, *_args, **_kwargs):
        assert bundle["manifest"]["generated_at"] == "2026-12-22T14:01:00Z"
        assert evidence["sources"][0]["checked_at"] < bundle["manifest"]["generated_at"]
        raise RuntimeError("verified clock")
    monkeypatch.setattr(module, "_validate_release_evidence", validate)
    with pytest.raises(RuntimeError, match="verified clock"):
        module.prepare_candidate(baseline, pin, None, "new", tmp_path / "output", "https://example.com/review")


def test_consolidated_event_replaces_older_cards_and_preserves_deadline(tmp_path, monkeypatch):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz"):
        pass
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    organizer = {"organizer_id": "ds3_utsc", "enabled": True, "last_verified_at": "2026-12-03T22:00:00Z"}
    incoming = {"opportunity_id": "club_current", "organizer_id": "ds3_utsc", "kind": "event", "title": "Invitationals",
                "source_url": "https://www.instagram.com/p/current/", "source_post_id": "current",
                "source_post_ids": ["current", "a", "b"], "start_date": "2027-01-09", "deadline_date": "2027-01-04",
                "verified_at": "2026-12-04T00:00:00Z", "registration_url": None}
    old = [{**incoming, "opportunity_id": f"club_{post}", "source_post_id": post,
            "source_post_ids": [post], "source_url": f"https://www.instagram.com/p/{post}/", "deadline_date": None}
           for post in ("a", "b")]
    provenance = {"opportunity_id": "club_current", "eligibility": {"decision": "auto_candidate"}}
    monkeypatch.setattr(prepare_instagram_review, "_current_opportunities", lambda *_: ([incoming], [provenance]))
    bundle = {"organizers": [organizer], "opportunities": old}
    records = [{"opportunity_id": item["opportunity_id"]} for item in old]
    evidence = {"sources": [{"source_id": f"old-{post}", "dataset": "opportunities", "record_ids": [f"club_{post}"]} for post in ("a", "b")]}
    changes = prepare_instagram_review.merge_instagram_activities(bundle, records, evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 4, 1, tzinfo=timezone.utc))
    assert [row["change"] for row in changes] == ["merged", "merged", "added"]
    assert bundle["opportunities"] == [incoming] and incoming["deadline_date"] == "2027-01-04"
    assert records == [provenance]
    assert all(row["record_ids"] == ["club_current"] for row in evidence["sources"])


@pytest.mark.parametrize(("kind", "live_verified", "live_skills", "renewed"), [
    ("ongoing_opportunity", "2026-11-29T00:00:00Z", [], True),
    ("ongoing_opportunity", "2026-12-20T00:00:00Z", [], False),
    ("event", "2026-11-29T00:00:00Z", [], False),
    ("event", "2026-12-20T00:00:00Z", ["git"], True),  # A corrected tag must reach the site.
])
def test_unchanged_ongoing_listing_is_renewed_before_it_expires(tmp_path, monkeypatch, kind, live_verified, live_skills, renewed):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz"):
        pass
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    organizer = {"organizer_id": "ds3_utsc", "enabled": True, "last_verified_at": "2026-12-03T22:00:00Z"}
    incoming = {"opportunity_id": "club_current", "organizer_id": "ds3_utsc", "kind": kind, "title": "Fellowship",
                "source_url": "https://www.instagram.com/p/current/", "source_post_id": "current",
                "source_post_ids": ["current"], "start_date": "2027-01-15" if kind == "event" else None,
                "deadline_date": "2027-01-15", "verified_at": "2026-12-23T00:00:00Z", "registration_url": None, "skill_ids": []}
    live = {**incoming, "verified_at": live_verified, "skill_ids": live_skills}
    provenance = {"opportunity_id": "club_current", "eligibility": {"decision": "human_approved"}}
    monkeypatch.setattr(prepare_instagram_review, "_current_opportunities", lambda *_: ([incoming], [provenance]))
    bundle = {"organizers": [organizer], "opportunities": [live]}
    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, [], {"sources": []}, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 24, tzinfo=timezone.utc))
    assert [row["change"] for row in changes] == (["updated"] if renewed else [])
    assert bundle["opportunities"][0]["verified_at"] == (incoming if renewed else live)["verified_at"]


def test_enabled_account_publishes_without_separate_verification(tmp_path, monkeypatch):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz"):
        pass
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    registry = tmp_path / "organizers.json"
    registry.write_text(json.dumps([
        {"organizer_id": key, "enabled": enabled, "last_verified_at": None, "profile_url": f"https://www.instagram.com/{key}/"}
        for key, enabled in (("create_uoft", True), ("closed_club", False))]), encoding="utf-8")
    monkeypatch.setattr(prepare_instagram_review, "ORGANIZERS_PATH", registry)
    rows = [{"opportunity_id": f"{key}_{n}", "organizer_id": key, "kind": "event", "title": f"Workshop {n}",
             "source_url": f"https://www.instagram.com/p/{key}{n}/", "source_post_id": f"{key}{n}",
             "source_post_ids": [f"{key}{n}"], "start_date": f"2027-01-1{n}", "deadline_date": None,
             "verified_at": f"2026-12-23T0{n}:00:00Z", "registration_url": None}
            for key in ("create_uoft", "closed_club") for n in (1, 2)]
    records = [{"opportunity_id": row["opportunity_id"], "eligibility": {"decision": "auto_candidate"}} for row in rows]
    monkeypatch.setattr(prepare_instagram_review, "_current_opportunities", lambda *_: (rows, records))
    bundle, evidence = {"organizers": [], "opportunities": []}, {"sources": []}
    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, [], evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 24, tzinfo=timezone.utc))
    assert [row["opportunity_id"] for row in bundle["opportunities"]] == ["create_uoft_1", "create_uoft_2"]
    assert len(changes) == 2
    assert [(row["organizer_id"], row["last_verified_at"]) for row in bundle["organizers"]] == [
        ("create_uoft", "2026-12-23T01:00:00Z")]
    organizer_sources = [row for row in evidence["sources"] if row["dataset"] == "organizers"]
    assert [row["source_url"] for row in organizer_sources] == ["https://www.instagram.com/create_uoft/"]


@pytest.mark.parametrize(("live", "expected"), [
    ({}, None),  # New: waits for the approval time of this release.
    ({"club_current": "2026-12-30T04:00:00Z"}, "2026-12-30T04:00:00Z"),
    ({"club_current": "absent"}, "absent"),  # Already public before times were recorded.
    ({"club_a": "2026-12-31T04:00:00Z", "club_b": "2026-12-30T04:00:00Z"}, "2026-12-30T04:00:00Z"),
    ({"club_a": "2026-12-31T04:00:00Z", "club_b": "absent"}, "absent"),
])
def test_first_publication_time_survives_updates_and_merges(tmp_path, monkeypatch, live, expected):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz"):
        pass
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    organizer = {"organizer_id": "ds3_utsc", "enabled": True, "last_verified_at": "2026-12-03T22:00:00Z"}
    incoming = {"opportunity_id": "club_current", "organizer_id": "ds3_utsc", "kind": "event", "title": "Invitationals",
                "source_url": "https://www.instagram.com/p/current/", "source_post_id": "current",
                "source_post_ids": ["current", "a", "b"], "start_date": "2027-02-09", "deadline_date": None,
                "verified_at": "2027-01-04T00:00:00Z", "registration_url": None}
    rows, records = [], []
    for key, time in live.items():
        post = key.removeprefix("club_")
        rows.append({**incoming, "opportunity_id": key, "title": "Earlier title", "source_post_id": post,
                     "source_post_ids": [post], "source_url": f"https://www.instagram.com/p/{post}/"})
        records.append({"opportunity_id": key, **({} if time == "absent" else {"first_published_at": time})})
    provenance = {"opportunity_id": "club_current", "eligibility": {"decision": "auto_candidate"}}
    monkeypatch.setattr(prepare_instagram_review, "_current_opportunities", lambda *_: ([incoming], [provenance]))
    prepare_instagram_review.merge_instagram_activities(
        {"organizers": [organizer], "opportunities": rows}, records, {"sources": []}, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2027, 1, 4, 1, tzinfo=timezone.utc))
    assert [row["opportunity_id"] for row in records] == ["club_current"]
    assert records[0].get("first_published_at", "absent") == expected


def test_post_removed_on_request_leaves_the_release(tmp_path, monkeypatch):
    from io import BytesIO
    from tarfile import TarInfo

    archive = tmp_path / "state.tar.gz"
    content = json.dumps({"posts": {"gone": {"removed_on_request_at": "2026-12-29T00:00:00Z"}}}).encode()
    with open_tar(archive, "w:gz") as state:
        member = TarInfo("data/opportunities/retention/posts.json")
        member.size = len(content)
        state.addfile(member, BytesIO(content))
    monkeypatch.setattr("src.opportunities.triage.reprocess", lambda *_: None)
    monkeypatch.setattr(prepare_instagram_review, "_current_opportunities", lambda *_: ([], []))
    rows = [{"opportunity_id": f"club_{post}", "title": post, "source_url": f"https://www.instagram.com/p/{post}/",
             "source_post_ids": [post, "extra"], "start_date": "2027-01-09"} for post in ("gone", "stays")]
    bundle = {"organizers": [], "opportunities": rows}
    records = [{"opportunity_id": row["opportunity_id"]} for row in rows]
    evidence = {"sources": [{"dataset": "opportunities", "status": "verified_publishable", "record_ids": [row["opportunity_id"]]}
                            for row in rows]}

    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, records, evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 30, tzinfo=timezone.utc))

    assert [(change["change"], change["source_url"]) for change in changes] == [("removed", "https://www.instagram.com/p/gone/")]
    assert [row["opportunity_id"] for row in bundle["opportunities"]] == ["club_stays"]
    assert records == [{"opportunity_id": "club_stays"}]
    assert [(row["status"], row["record_ids"]) for row in evidence["sources"]] == [
        ("checked_no_valid_results", []), ("verified_publishable", ["club_stays"])]
