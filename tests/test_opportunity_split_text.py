"""A post whose date is on the poster and whose words are in the caption must never stop a collection."""

import json
from datetime import datetime, timezone

import pytest

from src.opportunities import triage
from tests.test_opportunity_extract import _raw_post

NOW = datetime(2026, 12, 31, 6, tzinfo=timezone.utc)


def _save(tmp_path, caption, poster, confidence=0.98):
    post = _raw_post(caption)
    for field in ("posted_at", "first_seen_at", "last_seen_at", "last_fetched_at"):
        post[field] = "2026-12-30T13:40:50Z"
    post["media"] = [{"position": 1, "type": "image", "source_url": "https://cdn.example/poster.jpg", "local_path": "poster.jpg",
                      "sha256": "c" * 64, "width": 1080, "height": 1080, "download_status": "downloaded"}]
    (tmp_path / "ocr").mkdir(exist_ok=True)
    (tmp_path / "ocr" / "poster.json").write_text(json.dumps({
        "image_hash": "c" * 64, "status": "success", "processed_at": "2026-12-30T14:00:00Z", "text": poster,
        "boxes": [{"text": line, "confidence": confidence, "polygon": []} for line in poster.splitlines()]}), encoding="utf-8")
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


@pytest.mark.parametrize("caption,poster,expected", [
    ("We can't wait to see you there!", "GAME NIGHT\nJanuary 21, 2027\n6 PM\nSL 232",
     {"title": "GAME NIGHT", "start_date": "2027-01-21"}),
    ("See you January 20, 2027 at 5 PM! Link in bio", "RESUME WORKSHOP\nIC 220",
     {"title": "RESUME WORKSHOP", "start_at": "2027-01-20T22:00:00Z", "location": "IC 220"}),
    ("Python Workshop at 5 PM in IC 220. Register at the link in bio!", "JANUARY 20, 2027",
     {"start_date": "2027-01-20", "start_at": "2027-01-20T22:00:00Z", "location": "IC 220"}),
    ("Sign up now, spots are limited! Link in bio", "SKI TRIP\nBLUE MOUNTAIN\nJanuary 30, 2027",
     {"title": "SKI TRIP", "start_date": "2027-01-30"}),
])
def test_caption_and_poster_are_combined_without_a_person(tmp_path, caption, poster, expected):
    assert triage.process_local_post(tmp_path, _save(tmp_path, caption, poster), NOW)["decision"] == "auto_candidate"
    saved = json.loads((tmp_path / "drafts" / "sample_post.json").read_text(encoding="utf-8"))["opportunity"]
    assert {key: saved[key] for key in expected} == expected


def test_a_poorly_read_or_ambiguous_poster_never_names_the_activity(tmp_path):
    from src.opportunities.extract import build_draft
    caption = "We can't wait to see you there!"
    post = _save(tmp_path, caption, "RESUNE WORKSHOP\nJanuary 21, 2027", confidence=0.7)
    assert build_draft(post, tmp_path / "ocr")["opportunity"]["title"] == caption
    post = _save(tmp_path, caption, "GAME NIGHT\nRESUME WORKSHOP\nJanuary 21, 2027")
    assert build_draft(post, tmp_path / "ocr")["opportunity"]["title"] == caption


def test_different_days_on_caption_and_poster_need_a_person(tmp_path):
    post = _save(tmp_path, "Python Workshop January 20, 2027. Register now.", "PYTHON WORKSHOP\nJANUARY 21, 2027")
    decision = triage.process_local_post(tmp_path, post, NOW)
    assert decision["decision"] == "needs_review" and "caption_and_poster_dates_differ" in decision["reasons"]


@pytest.mark.parametrize("poster,reason", [
    ("KICKOFF PARTY\nJANUARY 16, 2027\n19+ ONLY\nDJ", "nightlife_event"),
    ("CAMPUS RALLY AGAINST FEES\nJANUARY 16, 2027\n5 PM", "campaign_content"),
    ("VOTE FOR MAYA\nSCSU PRESIDENT\nJANUARY 16, 2027", "no_actionable_opportunity"),
    ("TOKEN LAUNCH\nJANUARY 16, 2027\n5 PM", "token_promotion"),
])
def test_a_poster_that_is_only_unwanted_content_is_left_out(tmp_path, poster, reason):
    decision = triage.process_local_post(tmp_path, _save(tmp_path, "Link in bio, see you there!", poster), NOW)
    assert (decision["decision"], decision["reasons"]) == ("excluded", [reason])


@pytest.mark.parametrize("caption,poster", [
    ("Join us for our winter gala! Tickets at the link in bio.", "WINTER GALA\nJANUARY 16, 2027\n19+\nDJ"),
    ("Industry networking night. Register now!", "NETWORKING NIGHT\nJANUARY 16, 2027\n19+\nDRINKS"),
    ("Everyone is welcome, link in bio!", "ANNUAL GENERAL MEETING\nJANUARY 16, 2027\n5 PM\nVOTE FOR YOUR NEW PRESIDENT"),
    ("Register now, link in bio!", "BLOCKCHAIN WORKSHOP\nJANUARY 16, 2027\n5 PM\nTOKEN LAUNCH DEMO"),
])
def test_a_real_activity_with_doubtful_words_on_the_poster_asks_a_person(tmp_path, caption, poster):
    decision = triage.process_local_post(tmp_path, _save(tmp_path, caption, poster), NOW)
    assert decision["decision"] == "needs_review" and "possible_unwanted_content" in decision["reasons"]
