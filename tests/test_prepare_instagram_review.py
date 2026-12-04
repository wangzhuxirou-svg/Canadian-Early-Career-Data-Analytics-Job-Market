from datetime import datetime, timezone
import json
from tarfile import open as open_tar

import pytest

from src import prepare_instagram_review


@pytest.mark.parametrize(
    ("kind", "start_date", "deadline_date"),
    [("event", "2026-12-15", None), ("ongoing_opportunity", None, "2027-01-01")],
)
def test_current_reviewed_instagram_activity_enters_candidate(tmp_path, monkeypatch, kind, start_date, deadline_date):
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
        "verified_at": "2026-12-03T22:00:00Z",
    }
    provenance = {
        "opportunity_id": opportunity["opportunity_id"],
        "eligibility": {"decision": "human_approved"},
    }
    monkeypatch.setattr(
        prepare_instagram_review, "_current_opportunities",
        lambda *_: ([opportunity], [provenance]),
    )
    organizer = {"organizer_id": "ds3_utsc", "enabled": True, "last_verified_at": "2026-12-03T22:00:00Z"}
    registry = tmp_path / "organizers.json"
    registry.write_text(json.dumps([organizer]), encoding="utf-8")
    monkeypatch.setattr(prepare_instagram_review, "ORGANIZERS_PATH", registry)
    bundle = {"organizers": [], "opportunities": []}
    records, evidence = [], {"sources": []}

    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, records, evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 4, tzinfo=timezone.utc),
    )

    assert [change["change"] for change in changes] == ["added"]
    assert bundle["opportunities"] == [opportunity]
    assert bundle["organizers"] == [organizer]
    assert records == [provenance]
    assert evidence["sources"][0]["source_url"] == source_url
