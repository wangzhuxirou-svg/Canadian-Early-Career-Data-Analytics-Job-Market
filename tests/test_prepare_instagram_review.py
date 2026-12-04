from datetime import datetime, timezone
from tarfile import open as open_tar

from src import prepare_instagram_review


def test_current_reviewed_instagram_activity_enters_candidate(tmp_path, monkeypatch):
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
        "start_date": "2026-12-15",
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
    bundle = {
        "organizers": [{"organizer_id": "ds3_utsc", "last_verified_at": "2026-12-03T22:00:00Z"}],
        "opportunities": [],
    }
    records, evidence = [], {"sources": []}

    changes = prepare_instagram_review.merge_instagram_activities(
        bundle, records, evidence, archive, tmp_path / "extracted",
        "https://github.com/owner/repo/actions/runs/1", datetime(2026, 12, 4, tzinfo=timezone.utc),
    )

    assert [change["change"] for change in changes] == ["added"]
    assert bundle["opportunities"] == [opportunity]
    assert records == [provenance]
    assert evidence["sources"][0]["source_url"] == source_url
