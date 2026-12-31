"""A post whose date is on the poster and whose words are in the caption must never stop a collection."""

import json
from datetime import datetime, timezone

import pytest

from src.opportunities import triage
from tests.test_opportunity_extract import _raw_post

NOW = datetime(2026, 12, 31, 6, tzinfo=timezone.utc)


def _save(tmp_path, caption, poster):
    post = _raw_post(caption)
    for field in ("posted_at", "first_seen_at", "last_seen_at", "last_fetched_at"):
        post[field] = "2026-12-30T13:40:50Z"
    post["media"] = [{"position": 1, "type": "image", "source_url": "https://cdn.example/poster.jpg", "local_path": "poster.jpg",
                      "sha256": "c" * 64, "width": 1080, "height": 1080, "download_status": "downloaded"}]
    (tmp_path / "ocr").mkdir(exist_ok=True)
    (tmp_path / "ocr" / "poster.json").write_text(json.dumps({
        "image_hash": "c" * 64, "status": "success", "processed_at": "2026-12-30T14:00:00Z", "text": poster}), encoding="utf-8")
    (tmp_path / "sample_post.json").write_text(json.dumps(post), encoding="utf-8")
    return post


@pytest.mark.parametrize("caption,poster", [
    ("Come see us at 5 PM!", "January 20, 2027"),
    ("Come see us in IC 220!", "January 20, 2027"),
    ("Your career starts with us", "January 20, 2027"),
    ("January 20, 2027", "Career evening"),
])
def test_text_split_between_caption_and_poster_goes_to_review(tmp_path, caption, poster):
    decision = triage.process_local_post(tmp_path, _save(tmp_path, caption, poster), NOW)
    assert decision["decision"] == "needs_review"


def test_one_unreadable_post_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    post = _save(tmp_path, "Python Workshop January 20, 2027 at 5 PM. Register now.", "Python Workshop")
    assert triage.process_local_post(tmp_path, post, NOW)["decision"] == "auto_candidate"
    before = (tmp_path / "drafts" / "sample_post.json").read_text(encoding="utf-8")

    def fail(*args):
        raise StopIteration

    monkeypatch.setattr(triage, "build_draft", fail)
    # Unchanged post: what was read before stays, with its approval.
    assert triage.reprocess(tmp_path, NOW)["counts"] == {"auto_candidate": 1}
    assert (tmp_path / "drafts" / "sample_post.json").read_text(encoding="utf-8") == before
    assert "Could not read post sample_post: StopIteration" in capsys.readouterr().err
    # New post: it waits for a person.
    other = tmp_path / "new"
    other.mkdir()
    assert triage.process_local_post(other, _save(other, "Workshop January 20, 2027", "Workshop"), NOW)["decision"] == "needs_review"
