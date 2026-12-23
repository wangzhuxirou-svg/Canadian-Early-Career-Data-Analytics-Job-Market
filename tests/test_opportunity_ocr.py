import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from PIL import Image

from src.opportunities.ocr import _image_result


ROOT = Path(__file__).resolve().parents[1]


class FakeReader:
    def __init__(self, detections):
        self.detections = detections
        self.calls = 0

    def readtext(self, image, detail, paragraph, **options):
        self.calls += 1
        assert image.ndim == 3
        assert detail == 1
        assert paragraph is False
        return self.detections


def validate_ocr_result(result):
    schema_dir = ROOT / "contracts" / "schemas"
    schemas = {
        path.name.removesuffix(".schema.json"): json.loads(
            path.read_text(encoding="utf-8")
        )
        for path in schema_dir.glob("*.schema.json")
    }
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema))
        for schema in schemas.values()
    )
    Draft202012Validator(
        schemas["ocr-result"],
        registry=registry,
        format_checker=FormatChecker(),
    ).validate(result)


def test_ocr_creates_schema_valid_boxes_and_reuses_cache(tmp_path):
    image_path = tmp_path / "poster.png"
    Image.new("RGB", (40, 20), color="white").save(image_path)
    reader = FakeReader([
        ([(1, 2), (20, 2), (20, 10), (1, 10)], "Workshop", 0.9),
    ])

    first = _image_result(
        image_path, reader, "test-version", tmp_path / "cache",
        ["en"], "exif_transpose_rgb_v1", "2026-10-28T12:00:00Z",
    )
    second = _image_result(
        image_path, reader, "test-version", tmp_path / "cache",
        ["en"], "exif_transpose_rgb_v1", "2026-10-28T12:01:00Z",
    )

    validate_ocr_result(first)
    assert first["status"] == "success"
    assert first["text"] == "Workshop"
    assert second == first
    assert reader.calls == 1


@pytest.mark.parametrize(
    ("detections", "expected_status", "expected_text"),
    [
        ([], "empty", None),
        (
            [([(0, 0), (10, 0), (10, 10), (0, 10)], "Unclear", 0.2)],
            "low_confidence",
            "Unclear",
        ),
    ],
)
def test_ocr_records_empty_and_low_confidence_results(
    tmp_path, detections, expected_status, expected_text
):
    image_path = tmp_path / "poster.png"
    Image.new("RGB", (10, 10), color="white").save(image_path)

    result = _image_result(
        image_path, FakeReader(detections), "test-version", tmp_path / "cache",
        ["en"], "exif_transpose_rgb_v1", "2026-10-28T12:00:00Z",
    )

    validate_ocr_result(result)
    assert result["status"] == expected_status
    assert result["text"] == expected_text


def test_ocr_records_corrupt_images_without_calling_reader(tmp_path):
    image_path = tmp_path / "broken.png"
    image_path.write_bytes(b"not an image")
    reader = FakeReader([])

    result = _image_result(
        image_path, reader, "test-version", tmp_path / "cache",
        ["en"], "exif_transpose_rgb_v1", "2026-10-28T12:00:00Z",
    )

    validate_ocr_result(result)
    assert result["status"] == "corrupt"
    assert reader.calls == 0


def test_spacing_normalization_does_not_guess_ambiguous_digit_glyphs():
    from src.opportunities.ocr_quality import normalize_date_spacing, date_signature
    assert normalize_date_spacing("BYOCT7THAT1159PM") == "BY OCT 7TH AT 11:59PM"
    assert date_signature("BYOCT7THAT1159PM") == ("OCT", 7)
    assert date_signature("BY OCT71HAT1159PM") is None


def test_weak_deadline_row_cannot_hide_behind_high_average_confidence(tmp_path):
    from src.opportunities.ocr_quality import CONFIG
    path = tmp_path / "poster.png"
    Image.new("RGB", (100, 100), color="white").save(path)
    polygon = [(5, 20), (90, 20), (90, 40), (5, 40)]
    reader = FakeReader([(polygon, "BY OCT71HAT1159PM", 0.74),
                         ([(5, 60), (90, 60), (90, 80), (5, 80)], "HIRING ASSOCIATES", 0.99)])
    result = _image_result(path, reader, "test-version", tmp_path / "cache", ["en"], CONFIG, "2026-10-28T12:00:00Z")
    assert result["status"] == "low_confidence"
    assert reader.calls == 4  # One initial pass and three bounded ROI retries.
    validate_ocr_result(result)
    audit = json.loads(next((tmp_path / "cache/attempts").glob("*.json")).read_text())
    assert len(audit["attempts"]) == 4


def test_split_retry_fragments_do_not_silently_turn_bad_date_into_success(tmp_path):
    from src.opportunities.ocr_quality import CONFIG
    path = tmp_path / "poster.png"
    Image.new("RGB", (100, 60), color="white").save(path)
    class SplitReader:
        calls = 0
        def readtext(self, image, **options):
            self.calls += 1
            if self.calls == 1:
                return [([(5, 5), (90, 5), (90, 40), (5, 40)], "BY OCT71HAT1159PM", .74)]
            return [([(5, 5), (35, 5), (35, 20), (5, 20)], "BY", .99),
                    ([(40, 5), (70, 5), (70, 20), (40, 20)], "OCT", .99)]
    result = _image_result(path, SplitReader(), "test", tmp_path / "cache", ["en"], CONFIG, "2026-10-28T12:00:00Z")
    assert result["status"] == "low_confidence"


def test_recovered_critical_row_preserves_audit_and_cache_version(tmp_path, monkeypatch):
    import src.opportunities.ocr_quality as quality
    path = tmp_path / "poster.png"
    Image.new("RGB", (100, 60), color="white").save(path)
    reader = FakeReader([([(5, 5), (90, 5), (90, 40), (5, 40)], "BY OCT71HAT1159PM", .74)])
    def recover(image, old, reader):
        fixed = {**old, "text": "BY OCT 7 AT 11:59PM", "confidence": .98}
        return fixed, {"pass": "critical_fields", "boxes": [fixed], "field_readings": []}
    monkeypatch.setattr(quality, "_recover_date_line", recover)
    result = _image_result(path, reader, "test", tmp_path / "cache", ["en"], quality.CONFIG, "2026-10-28T12:00:00Z")
    assert result["status"] == "success"
    assert result["text"] == "BY OCT 7 AT 11:59PM"
    assert result["boxes"][0]["polygon"][0] == {"x": 5, "y": 5}
    validate_ocr_result(result)
    assert quality.CONFIG != "exif_transpose_rgb_v1"


def test_video_frames_are_cached_and_extracted_with_provenance(tmp_path, monkeypatch):
    from src.opportunities import ocr, extract
    from tests.test_opportunity_extract import _raw_post, _validate_draft

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video fixture")
    monkeypatch.setattr(ocr, "_sample_video", lambda path: iter([
        (0.0, Image.new("RGB", (100, 60), "white")),
        (5.0, Image.new("RGB", (100, 60), "black")),
    ]))
    reader = FakeReader([([(5, 5), (90, 5), (90, 20), (5, 20)], "Research Workshop", .99),
                         ([(5, 25), (90, 25), (90, 40), (5, 40)], "November 27, 2026", .99)])
    result = ocr._video_result(video, reader, "test", tmp_path / "ocr", "2026-10-28T12:00:00Z")
    assert result["status"] == "success"
    validate_ocr_result(result)
    assert [frame["timestamp_seconds"] for frame in result["frames"]] == [0.0, 5.0]
    assert result["text"].count("Research Workshop") == 1
    calls = reader.calls
    assert ocr._video_result(video, reader, "test", tmp_path / "ocr", "2026-10-28T12:01:00Z") == result
    assert reader.calls == calls
    raw = _raw_post("See you there!")
    raw["media"] = [{"type": "video", "position": 1, "download_status": "downloaded", "sha256": result["image_hash"]}]
    draft = extract.build_draft(raw, tmp_path / "ocr")
    _validate_draft(draft)
    assert draft["opportunity"]["title"] == "Research Workshop"
    assert draft["opportunity"]["start_date"] == "2026-11-27"
    assert any(item["field"] == "start_date" and item["source_part"] == "video_ocr" for item in draft["evidence"])


def test_actual_video_sampling_includes_first_and_last_frames(tmp_path):
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    from src.opportunities.ocr import _sample_video
    path = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (64, 48))
    assert writer.isOpened()
    for index in range(16):
        writer.write(np.full((48, 64, 3), index * 12, dtype=np.uint8))
    writer.release()
    frames = list(_sample_video(path))
    assert len(frames) == 12
    assert frames[0][0] == 0 and frames[-1][0] == 3.75
    assert np.asarray(frames[-1][1]).mean() > np.asarray(frames[0][1]).mean()


def test_qr_code_is_decoded_without_opening_url():
    cv2 = pytest.importorskip("cv2")
    from src.opportunities.ocr import _decoded_qr_urls
    qr = cv2.QRCodeEncoder_create().encode("https://example.org/register")
    qr = cv2.copyMakeBorder(qr, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    qr = cv2.resize(qr, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    assert _decoded_qr_urls(Image.fromarray(qr)) == ["https://example.org/register"]


def test_qr_evidence_requires_action_and_human_confirmation(tmp_path):
    from src.opportunities.extract import build_draft
    from tests.test_opportunity_extract import _raw_post, _validate_draft

    raw = _raw_post("Research Workshop\nNovember 27, 2026\nRegister with the QR code")
    raw["media"] = [{"type": "image", "position": 1, "download_status": "downloaded", "sha256": "b"*64}]
    (tmp_path / "qr.json").write_text(json.dumps({"image_hash": "b"*64, "status": "low_confidence",
        "text": "unclear", "qr_urls": ["https://example.org/register"]}), encoding="utf-8")
    draft = build_draft(raw, tmp_path)
    _validate_draft(draft)
    assert draft["opportunity"]["registration_url"] == "https://example.org/register"
    assert any(e["field"] == "registration_url" and e["rule_id"] == "registration_url.decoded_qr" and e["source_part"] == "image_ocr" for e in draft["evidence"])
    raw["caption_raw"] = "Research Workshop\nNovember 27, 2026"
    assert build_draft(raw, tmp_path)["opportunity"]["registration_url"] is None
    raw["caption_raw"] = "Research Workshop\nNovember 27, 2026\nRegister: https://example.org/official"
    assert build_draft(raw, tmp_path)["opportunity"]["registration_url"] == "https://example.org/official"


def test_reading_order_rejoins_nearby_cells_without_mixing_columns():
    from src.opportunities.ocr import _reading_order_text
    from src.opportunities.ocr_quality import normalize_date_spacing

    def box(text, x, y):
        return {"text": text, "polygon": [{"x": xx, "y": yy} for xx, yy in
                 ((x,y),(x+50,y),(x+50,y+20),(x,y+20))]}
    boxes = [box("26", 70, 60), box("September", 10, 60), box("accepting applications", 10, 25),
             box("different column", 300, 60)]
    text = _reading_order_text(boxes)
    assert text == "accepting applications\nSeptember 26\ndifferent column"
    assert normalize_date_spacing("8.00-9.30 PM ET") == "8:00-9:30 PM ET"
    assert normalize_date_spacing("FRIDAY, DEC: 4TH") == "FRIDAY, DEC 4TH"


def test_club_tabling_caption_with_ordinal_date_is_collected():
    from src.opportunities.scan import opportunity_relevance
    assert opportunity_relevance("Come check out our Frosh Club Tabling! September 6th", True) == "inspect_image"


def test_ambiguous_labelled_event_date_is_never_guessed():
    from src.opportunities.ocr_quality import critical_date_row, date_signature
    assert critical_date_row("Date: March HI")
    assert critical_date_row("March Sth")
    assert date_signature("Date: March HI") is None
    assert critical_date_row("Date: March 11")
    assert date_signature("Date: March 11") == ("MAR", 11)


def test_explicit_relative_when_label_does_not_guess_malformed_date(tmp_path):
    from src.opportunities.extract import build_draft
    from tests.test_opportunity_extract import _raw_post
    raw = _raw_post("IDSSA Office Hours\nWhen: This Friday; November 2Oth from 2-5 PM\nWhere: HL414")
    raw["posted_at"] = "2026-11-19T16:00:00Z"
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["start_date"] == "2026-11-20"
    assert any(e["field"] == "start_date" and "relative_to_posted_at" in e["rule_id"] for e in draft["evidence"])


def test_clock_after_month_is_not_mistaken_for_calendar_day(tmp_path):
    from src.opportunities.extract import build_draft
    from tests.test_opportunity_extract import _raw_post
    raw = _raw_post("DIY Keychain Workshop\nNovember 11:30 AM-2:30 PM")
    raw["media"] = [{"type": "image", "position": 1, "download_status": "downloaded", "sha256": "b"*64}]
    (tmp_path / "poster.json").write_text(json.dumps({"image_hash": "b"*64, "status": "success",
        "text": "WEDNESDAY, NOVEMBER 4"}), encoding="utf-8")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["start_date"] == "2026-11-04"



def test_map_reminder_with_relative_date_is_collected():
    from src.opportunities.scan import opportunity_relevance
    assert opportunity_relevance("Find us here! Use this map to find your way to our DIY Keychain Workshop! Tomorrow | 11:30 AM–2:30 PM", True) == "inspect_image"


def test_each_weak_date_row_is_independently_reread(monkeypatch):
    from src.opportunities import ocr_quality as quality
    from PIL import Image

    class Reader:
        def recognize(self, *args, **kwargs):
            return []
    def row(text, y):
        return {"text": text, "confidence": .65, "polygon": [{"x": x, "y": z}
                for x,z in ((5,y),(95,y),(95,y+15),(5,y+15))]}
    rows = [row("RSVP by November I7th", 5), row("Date: November I8th", 30)]
    fixed = ["RSVP by November 17th", "Date: November 18th"]
    def reread(image, row, reader):
        replacement = {**row, "text": fixed.pop(0), "confidence": .99}
        return replacement, {"pass": "direct_line_recognition", "boxes": [replacement]}
    monkeypatch.setattr(quality, "_reread_critical_box", reread)
    selected, attempts = quality.improve_boxes(Image.new("RGB",(100,60)), rows, Reader())
    assert [r["text"] for r in selected] == ["RSVP by November 17th","Date: November 18th"]
    assert not quality.unresolved_critical_rows(selected, attempts)


def test_matching_poster_deadline_supplies_explicit_time(tmp_path):
    from src.opportunities.extract import build_draft
    from tests.test_opportunity_extract import _raw_post
    raw = _raw_post("We are hiring! Apply by November 17th 11:59, link in bio!")
    raw["media"] = [{"type": "image", "position": 1, "download_status": "downloaded", "sha256": "d"*64}]
    (tmp_path / "poster.json").write_text(json.dumps({"image_hash": "d"*64, "status": "success",
        "text": "Apply by November 17th at 11:59 PM"}), encoding="utf-8")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["deadline_at"] == "2026-11-18T04:59:00Z"
    assert any(e["field"] == "deadline_at" and e["source_part"] == "image_ocr" for e in draft["evidence"])


def test_malformed_clock_is_not_parsed_as_shorter_valid_clock():
    from src.opportunities.temporal import deadline_clock
    assert deadline_clock("Apply by August 12th, I1:59pm", "2026-08-12") is None
    assert deadline_clock("Apply by August 12th, 11:59pm", "2026-08-12") == "2026-08-13T03:59:00Z"


def test_isolated_clock_recovery_preserves_row_confidence_and_rejects_conflict():
    from PIL import Image, ImageDraw
    from src.opportunities.ocr_quality import _reread_clock_word

    image = Image.new("RGB", (210, 40), "white")
    draw = ImageDraw.Draw(image)
    for left in (8, 45, 82, 119, 156):
        draw.rectangle((left, 8, left + 20, 30), fill="black")
    box = {"text": "Apply by August 12th I1:59pm", "confidence": .58,
           "polygon": [{"x": x, "y": y} for x, y in ((0, 0), (210, 0), (210, 40), (0, 40))]}

    class Reader:
        def __init__(self, conflict=False):
            self.conflict = conflict
            self.calls = 0

        def recognize(self, *args, **kwargs):
            self.calls += 1
            clock = "1:59pm" if self.conflict and self.calls == 2 else "11:59pm"
            return [(None, clock, .75)]

    result, audit = _reread_clock_word(image, box, Reader())
    assert result["text"] == "Apply by August 12th 11:59PM"
    assert result["confidence"] == box["confidence"]
    assert audit["pass"] == "isolated_clock_word"
    assert _reread_clock_word(image, box, Reader(conflict=True)) is None
    corroborating = {**box, "text": "Apply by August 12th 11:59", "confidence": .71}
    result, _ = _reread_clock_word(image, box, Reader(conflict=True), [box, corroborating])
    assert result["text"] == "Apply by August 12th 11:59PM"


def test_verified_clock_from_low_confidence_image_is_available_for_review(tmp_path, monkeypatch):
    from src.opportunities import ocr
    from src.opportunities.extract import build_draft
    from tests.test_opportunity_extract import _raw_post

    path = tmp_path / "poster.png"
    Image.new("RGB", (100, 60), color="white").save(path)
    reader = FakeReader([
        ([(5, 5), (95, 5), (95, 20), (5, 20)], "Apply by November 17th @LL:S9pm", .58),
        ([(5, 30), (95, 30), (95, 45), (5, 45)], "Apply by November 17th 11:59", .71),
    ])
    def recover(image, boxes, reader):
        corrected = {**boxes[0], "text": "Apply by November 17th @11:59PM"}
        return [corrected, boxes[1]], [{"pass": "original", "boxes": boxes},
                                     {"pass": "isolated_clock_word", "boxes": [corrected]}]
    monkeypatch.setattr(ocr, "improve_boxes", recover)
    result = _image_result(path, reader, "test", tmp_path / "ocr", ["en"], ocr.CONFIG, "2026-10-28T12:00:00Z")
    validate_ocr_result(result)
    assert result["status"] == "low_confidence"
    assert result["verified_critical_text"] == "Apply by November 17th @11:59PM"
    raw = _raw_post("We are hiring! Apply by November 17th 11:59, link in bio!")
    raw["media"] = [{"type": "image", "position": 1, "download_status": "downloaded", "sha256": result["image_hash"]}]
    draft = build_draft(raw, tmp_path / "ocr")
    assert draft["opportunity"]["deadline_at"] == "2026-11-18T04:59:00Z"


def test_corroborated_field_verification_resolves_weak_rows_without_changing_scores():
    from src.opportunities.ocr_quality import verified_critical_rows, unresolved_critical_rows

    def box(text, confidence, y):
        return {"text": text, "confidence": confidence,
                "polygon": [{"x": x, "y": z} for x, z in ((0, y), (100, y), (100, y+10), (0, y+10))]}

    original = box("RSVP by November 17th @LL:S9pm", .59, 0)
    peer = box("RSVP by November 17th 11:59", .71, 20)
    fixed = {**original, "text": "RSVP by November 17th @11:59PM"}
    attempts = [{"pass": "original", "boxes": [original, peer]},
                {"pass": "isolated_clock_word", "boxes": [fixed],
                 "field_readings": [{"text": "11:59pm", "confidence": .7}, {"text": "11:59pm", "confidence": .8}]}]
    assert verified_critical_rows([fixed, peer], attempts) == [peer, fixed]
    assert not unresolved_critical_rows([fixed, peer], attempts)
    assert fixed["confidence"] == .59 and peer["confidence"] == .71
    conflict = {**peer, "text": "RSVP by November 17th 11:59AM"}
    assert not verified_critical_rows([fixed, conflict], attempts)
    assert unresolved_critical_rows([fixed, conflict], attempts)


def test_isolated_ordinal_recovery_preserves_year_and_requires_matching_date():
    from PIL import Image, ImageDraw
    from src.opportunities.ocr_quality import _reread_date_word, verified_critical_rows, unresolved_critical_rows

    image = Image.new("RGB", (150, 40), "white")
    draw = ImageDraw.Draw(image)
    for left in (8, 60, 110):
        draw.rectangle((left, 8, left + 20, 30), fill="black")
    box = {"text": "NOVEMBER I8TH 2026", "confidence": .65,
           "polygon": [{"x": x, "y": y} for x, y in ((0, 0), (150, 0), (150, 40), (0, 40))]}

    class Reader:
        def recognize(self, *args, **kwargs):
            return [(None, "18TH", .92)]

    fixed, audit = _reread_date_word(image, box, Reader())
    assert fixed["text"] == "NOVEMBER 18TH 2026"
    assert fixed["confidence"] == box["confidence"]
    assert not verified_critical_rows([fixed], [audit])
    peer = {"text": "November 18th", "confidence": .51,
            "polygon": [{"x": x, "y": y} for x, y in ((0, 60), (150, 60), (150, 100), (0, 100))]}
    assert verified_critical_rows([fixed, peer], [audit]) == [fixed]
    assert not unresolved_critical_rows([fixed, peer], [{"pass": "original", "boxes": [box, peer]}, audit])
    assert not verified_critical_rows([fixed, {**peer, "text": "November 18th 2027"}], [audit])
