from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from src.opportunities import cleanup as module
from src.opportunities.cleanup import blocked_posts, cleanup, is_due, load_record
from src.opportunities.drafts import atomic_json
from src.opportunities.triage import reprocess

NOW = datetime(2027, 6, 1, 12, tzinfo=timezone.utc)


def stamp(value):
    return value.isoformat().replace("+00:00", "Z")


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "data" / "opportunities"
    folder.mkdir(parents=True)
    return folder


def save(data_dir, post_id, caption, posted, read, image=None):
    image = image or post_id.encode()
    digest = hashlib.sha256(image).hexdigest()
    media = data_dir / "media" / digest
    media.parent.mkdir(exist_ok=True)
    media.write_bytes(image)
    post = {
        "source": "instagram", "source_post_id": post_id, "organizer_id": "ds3_utsc",
        "source_url": f"https://www.instagram.com/p/{post_id}/", "posted_at": stamp(posted),
        "caption_raw": caption, "caption_status": "available",
        "media": [{"position": 1, "type": "image", "source_url": None, "sha256": digest, "width": 1, "height": 1,
                   "local_path": f"data/opportunities/media/{digest}", "download_status": "downloaded"}],
        "media_completeness": "complete", "first_seen_at": stamp(posted), "last_seen_at": stamp(read),
        "last_fetched_at": stamp(read), "collection_status": "complete", "errors": [],
        "content_hash": hashlib.sha256((caption + digest).encode()).hexdigest(),
    }
    atomic_json(data_dir / f"{post_id}.json", post)
    atomic_json(data_dir / "snapshots" / "run1" / f"{post_id}.json", post)
    atomic_json(data_dir / "ocr" / f"key-{post_id}.json",
                {"image_hash": digest, "status": "success", "text": "poster words", "processed_at": stamp(read)})
    return media


def workshop(day):
    return f"Python Workshop\nDate: {day:%B} {day.day}, {day.year}\nTime: 5:00 PM - 6:00 PM\nLocation: IC 220\nRegister now, link in bio."


def test_media_waits_for_post_age_activity_end_and_last_read(data_dir):
    old = NOW - timedelta(days=100)
    cases = {
        "finished": (workshop(NOW - timedelta(days=20)), old, NOW - timedelta(days=20), True),
        "justEnded": (workshop(NOW - timedelta(days=10)), old, NOW - timedelta(days=20), False),
        "upcoming": (workshop(NOW + timedelta(days=30)), old, NOW - timedelta(days=20), False),
        "recent": ("Thank you to everyone who attended our mixer!", NOW - timedelta(days=40), NOW - timedelta(days=20), False),
        "recap": ("Thank you to everyone who attended our mixer!", NOW - timedelta(days=50), NOW - timedelta(days=20), True),
        # The collector still reads this post and would download the image again.
        "stillRead": ("Thank you to everyone who attended our mixer!", NOW - timedelta(days=50), NOW - timedelta(days=1), False),
    }
    media = {post_id: save(data_dir, post_id, caption, posted, read)
             for post_id, (caption, posted, read, _) in cases.items()}
    reprocess(data_dir, NOW)

    preview = cleanup(data_dir, NOW)
    expected = {post_id for post_id, case in cases.items() if case[3]}
    assert {row["source_post_id"] for row in preview["posts"]} == expected
    assert all(path.exists() for path in media.values()) and not load_record(data_dir)["posts"]

    assert cleanup(data_dir, NOW, apply=True)["media_files"] == len(expected)
    assert {post_id for post_id, path in media.items() if not path.exists()} == expected
    assert all((data_dir / f"{post_id}.json").exists() for post_id in cases)
    # Later rebuilds work without the images.
    reprocess(data_dir, NOW)


def test_undated_ongoing_listing_waits_until_it_has_left_the_website(data_dir):
    caption = "Mentorship program applications are open all year. Apply now, link in bio."
    for post_id, days in {"listed": 40, "dropped": 45}.items():
        save(data_dir, post_id, caption, NOW - timedelta(days=120), NOW - timedelta(days=days))
    reprocess(data_dir, NOW)
    for post_id in ("listed", "dropped"):
        draft = json.loads((data_dir / "drafts" / f"{post_id}.json").read_text())
        assert draft["opportunity"]["kind"] == "ongoing_opportunity" and not draft.get("exclusion_reason")
        assert not draft["opportunity"]["deadline_date"]
    # Read them as separate listings.
    for path in (data_dir / "event_groups").glob("*.json"):
        path.unlink()
    assert [row["source_post_id"] for row in cleanup(data_dir, NOW)["posts"]] == ["dropped"]


def test_reviewed_later_date_keeps_the_media(data_dir):
    save(data_dir, "moved", workshop(NOW - timedelta(days=30)), NOW - timedelta(days=100), NOW - timedelta(days=20))
    reprocess(data_dir, NOW)
    key = json.loads((data_dir / "drafts" / "moved.json").read_text())["opportunity"]["opportunity_id"]
    atomic_json(data_dir / "review_overrides" / f"{key}.json",
                {"opportunity_id": key, "field_overrides": {"start_date": f"{NOW + timedelta(days=5):%Y-%m-%d}"}})
    assert not cleanup(data_dir, NOW)["posts"]


def test_text_goes_90_days_after_media_and_leaves_the_conclusion(data_dir):
    save(data_dir, "finished", workshop(NOW - timedelta(days=20)), NOW - timedelta(days=100), NOW - timedelta(days=20))
    save(data_dir, "other", workshop(NOW + timedelta(days=300)), NOW - timedelta(days=100), NOW - timedelta(days=20))
    reprocess(data_dir, NOW)
    key = json.loads((data_dir / "drafts" / "finished.json").read_text())["opportunity"]["opportunity_id"]
    atomic_json(data_dir / "review_overrides" / f"{key}.json",
                {"opportunity_id": key, "review_status": "approved", "content_revision": 1,
                 "updated_at": stamp(NOW), "field_overrides": {}, "history": ["Python Workshop"]})
    cleanup(data_dir, NOW, apply=True)
    assert not cleanup(data_dir, NOW + timedelta(days=89), apply=True)["posts"]
    report = cleanup(data_dir, NOW + timedelta(days=90), apply=True)
    assert [(row["source_post_id"], row["delete"]) for row in report["posts"]] == [("finished", "text")]

    left = [path for path in data_dir.rglob("*") if path.is_file() and b"finished" in path.read_bytes()]
    assert left == [module.record_path(data_dir)]
    assert not (data_dir / "ocr" / "key-finished.json").exists() and (data_dir / "ocr" / "key-other.json").exists()
    assert (data_dir / "other.json").exists() and (data_dir / "snapshots" / "run1" / "other.json").exists()
    row = load_record(data_dir)["posts"]["finished"]
    assert row["source_url"].endswith("/finished/") and row["decision"] == "excluded"
    assert row["reviews"][key]["review_status"] == "approved"
    assert "Workshop" not in json.dumps(row)
    assert not blocked_posts(data_dir)


def test_merged_posts_and_shared_images_stay_together(data_dir):
    old, read = NOW - timedelta(days=100), NOW - timedelta(days=20)
    shared = save(data_dir, "first", "Thank you to everyone who attended!", old, read, b"same poster")
    save(data_dir, "second", workshop(NOW + timedelta(days=30)), old, read, b"same poster")
    reprocess(data_dir, NOW)
    cleanup(data_dir, NOW, apply=True)
    assert shared.exists()

    atomic_json(data_dir / "event_groups" / "second.json",
                {"members": [{"source_post_id": "first"}, {"source_post_id": "second"}],
                 "draft": {"opportunity": {"opportunity_id": "club_group"}}})
    module.record_path(data_dir).unlink()
    assert not cleanup(data_dir, NOW)["posts"]


def test_removed_post_leaves_nothing_but_its_id(data_dir):
    media = save(data_dir, "wanted", workshop(NOW + timedelta(days=30)), NOW - timedelta(days=2), NOW)
    kept = save(data_dir, "want", workshop(NOW + timedelta(days=60)), NOW - timedelta(days=2), NOW)
    reprocess(data_dir, NOW)
    atomic_json(data_dir / "event_groups" / "want.json",
                {"members": [{"source_post_id": "want"}, {"source_post_id": "wanted"}], "canonical_post_id": "want",
                 "content_revision": 1, "fingerprint": "x", "draft": {"opportunity": {"opportunity_id": "club_group"}}})
    atomic_json(data_dir / "feed-inventory" / "ds3_utsc.json",
                {"posts": [{"source_post_id": "wanted"}, {"source_post_id": "want"}]})
    (data_dir / "review").mkdir()
    (data_dir / "review" / "review.csv").write_text("wanted,caption")

    report = cleanup(data_dir, NOW, apply=True, remove_posts=("wanted", "neverSaved"))

    assert not report["posts"] and not media.exists() and kept.exists() and (data_dir / "want.json").exists()
    left = [path for path in data_dir.rglob("*") if path.is_file() and b"wanted" in path.read_bytes()]
    assert left == [module.record_path(data_dir)]
    assert load_record(data_dir)["posts"]["wanted"] == {"removed_on_request_at": stamp(NOW)}
    assert blocked_posts(data_dir) == {"wanted", "neverSaved"}
    # A request must not postpone or replace the weekly cleanup.
    assert is_due(data_dir, NOW)
    with pytest.raises(ValueError):
        cleanup(data_dir, NOW, apply=True, remove_posts=("../state",))


def test_weekly_cleanup_is_due_after_a_week(data_dir):
    assert is_due(data_dir, NOW)
    cleanup(data_dir, NOW, apply=True)
    assert not is_due(data_dir, NOW + timedelta(days=6))
    assert is_due(data_dir, NOW + timedelta(days=7))
