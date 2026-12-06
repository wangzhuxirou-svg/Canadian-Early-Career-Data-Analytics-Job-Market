from datetime import datetime, timezone
import json
from tarfile import open as open_tar

import pytest

from src import prepare_instagram_review


@pytest.mark.parametrize(
    ("kind", "start_date", "deadline_date", "decision", "registration_url", "expected"),
    [
        ("event", "2026-12-15", None, "human_approved", None, True),
        ("ongoing_opportunity", None, "2027-01-01", "auto_candidate", None, True),
        ("ongoing_opportunity", None, None, "human_approved", "https://forms.gle/testApplication", True),
        ("ongoing_opportunity", None, None, "auto_candidate", "https://forms.gle/testApplication", False),
    ],
)
def test_verified_organizer_can_enter_candidate(
    tmp_path, monkeypatch, kind, start_date, deadline_date, decision, registration_url, expected
):
    archive = tmp_path / "state.tar.gz"
    with open_tar(archive, "w:gz"):
        pass
    source_url = "https://www.instagram.com/p/reviewed_activity/"
    opportunity = {
        "opportunity_id": "instagram-reviewed",
        "organizer_id": "ds3_utsc",
        "source_url": source_url,
        "source_post_ids": ["reviewed_activity"],
        "title": "Data workshop",
        "kind": kind,
        "start_date": start_date,
        "deadline_date": deadline_date,
        "registration_url": registration_url,
        "verified_at": "2026-12-03T22:00:00Z",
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
