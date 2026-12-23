import json
from datetime import date

import pytest

from src.opportunities import extract
from src.opportunities.temporal import all_dates_passed

POSTED = "2026-11-17T17:00:00Z"  # A Tuesday.


@pytest.mark.parametrize(("text", "today", "passed"), [
    ("Pre-sale: Nov 23, pick-up: Dec 1", date(2026, 12, 2), True),
    ("Pre-sale: Nov 23, pick-up: Dec 1", date(2026, 12, 1), False),
    ("Sessions Nov 25-28", date(2026, 11, 28), False),
    ("Lab tours are THIS FRIDAY!", date(2026, 11, 21), True),
    ("Lab tours are THIS FRIDAY!", date(2026, 11, 20), False),
    ("Workshops on Nov 25 and Jan 7", date(2026, 12, 23), False),
    ("Hiring for Winter 2027, info night Nov 20", date(2026, 12, 23), False),
    ("Tours are running until December", date(2026, 12, 23), False),
    ("Tea time every Friday, last one Nov 27", date(2026, 12, 23), False),
    ("Come explore our labs, link in bio", date(2026, 12, 10), False),
    ("Come explore our labs, link in bio", date(2026, 12, 23), True),
])
def test_undated_activity_ends_only_when_every_mentioned_date_is_past(text, today, passed):
    assert all_dates_passed(text, POSTED, today) is passed


def test_missing_posting_time_never_ends_an_activity():
    assert not all_dates_passed("Nov 1", None, date(2027, 1, 1))


def test_ocr_results_are_reread_only_after_they_change(tmp_path):
    path = tmp_path / "result.json"
    path.write_text(json.dumps({"image_hash": "a", "text": "old"}), encoding="utf-8")
    first = extract._ocr_results(tmp_path, "a")
    assert extract._ocr_results(tmp_path, "a")[0] is first[0]
    path.write_text(json.dumps({"image_hash": "a", "text": "corrected"}), encoding="utf-8")
    assert extract._ocr_results(tmp_path, "a")[0]["text"] == "corrected"
    assert extract._ocr_results(tmp_path, "b") == [] == extract._ocr_results(tmp_path / "missing", "a")
