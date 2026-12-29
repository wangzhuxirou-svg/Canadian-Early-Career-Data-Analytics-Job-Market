import json
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

import pytest

from src.opportunities.extract import _skills, build_draft, public_eligibility, split_exchange_deadline_draft, split_timed_schedule_draft
from src.opportunities.temporal import expiration_reason


ROOT = Path(__file__).resolve().parents[1]


def _raw_post(caption, caption_status="available"):
    return {
        "source": "instagram",
        "source_post_id": "sample_post",
        "organizer_id": "ds3_utsc",
        "source_url": "https://www.instagram.com/p/sample_post/",
        "posted_at": "2026-10-22T13:40:50Z",
        "caption_raw": caption,
        "caption_status": caption_status,
        "media": [],
        "media_completeness": "complete",
        "first_seen_at": "2026-10-22T13:40:50Z",
        "last_seen_at": "2026-10-22T13:40:50Z",
        "last_fetched_at": "2026-10-22T13:40:50Z",
        "content_hash": "a" * 64,
        "collection_status": "complete",
        "errors": [],
    }


def _validate_draft(draft):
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
        schemas["opportunity-draft"],
        registry=registry,
        format_checker=FormatChecker(),
    ).validate(draft)


def test_colloquium_open_call_is_an_ongoing_opportunity(tmp_path):
    raw = _raw_post("AMACSS Colloquium\nInterested in presenting? Sign-ups are now open!")
    draft = build_draft(raw, tmp_path)
    assert draft["exclusion_reason"] is None
    assert draft["opportunity"]["kind"] == "ongoing_opportunity"
    assert draft["opportunity"]["deadline_date"] is None


def test_confirmed_competition_date_is_not_excluded_by_details_to_follow(tmp_path):
    raw = _raw_post(
        "Get ready for our case competition, Invitationals!\n"
        "Happening on January 9th, 2027. Stay tuned for more details."
    )
    draft = build_draft(raw, tmp_path)
    assert draft["exclusion_reason"] is None
    assert draft["opportunity"]["start_date"] == "2027-01-09"
    assert draft["opportunity"]["registration_url"] is None


def test_course_review_schedule_splits_and_expires_each_session(tmp_path):
    raw = _raw_post(
        "BioAID Final Exam Review Sessions are HERE!\n"
        "Join our free online review sessions.\n"
        "🐇 BIOB34: Nov 5 | 11 AM - 1 PM\n"
        "🌎 BIOB50: Nov 6 | 12 - 2 PM"
    )
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    first, second = [item["opportunity"] for item in sessions]
    for draft in sessions:
        _validate_draft(draft)
    assert first["opportunity_id"] != second["opportunity_id"]
    assert first["source_url"] == second["source_url"] == raw["source_url"]
    assert second["start_at"] == "2026-11-06T17:00:00Z"
    now = datetime(2026, 11, 6, 13, tzinfo=timezone.utc)
    assert expiration_reason(first, now) == "expired_end"
    assert expiration_reason(second, now) is None


def test_course_review_schedule_supports_separate_date_and_clock_lines(tmp_path):
    raw = _raw_post(
        "AMACSS is hosting Review Seminars. Join us online.\n"
        "💻 CSCA08 – Introduction to Computer Science I\n"
        "📅 Thursday, November 12\n⏰ 7:00 PM – 9:30 PM\n\n"
        "📊 STAB52 – An Introduction to Probability\n"
        "📅 Saturday, November 14\n⏰ 1:00 PM – 3:30 PM"
    )
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert [draft["opportunity"]["start_date"] for draft in sessions] == ["2026-11-12", "2026-11-14"]
    assert [draft["opportunity"]["title"] for draft in sessions] == ["CSCA08 Review Session", "STAB52 Review Session"]


def test_workshop_schedule_only_expands_named_and_dated_sessions(tmp_path):
    raw = _raw_post(
        "Three upcoming workshops from the campus team!\n"
        "📊 Power BI: Advanced\n📅 November 25 | 5:00–7:00 PM\n"
        "💻 How to Excel Level 3\n📅 December 3 | 5:00–6:30 PM\n"
        "More workshop details will follow."
    )
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert [(item["opportunity"]["title"], item["opportunity"]["start_date"]) for item in sessions] == [
        ("Power BI: Advanced", "2026-11-25"),
        ("How to Excel Level 3", "2026-12-03"),
    ]
    for draft in sessions:
        _validate_draft(draft)


def test_program_schedule_preserves_all_day_and_separate_same_day_events(tmp_path):
    raw = _raw_post(
        "Stress Less Week is back! Join us at the library.\n"
        "🪴 Nov. 4 | 11 AM–12 PM: Plant Lending\n"
        "🐶 Nov. 4 | 7–8 PM: Library Paws – Therapy Dogs\n"
        "🔎 Nov. 6 | All Day: Scavenger Hunt"
    )
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    first, second, all_day = [draft["opportunity"] for draft in sessions]
    assert first["start_date"] == second["start_date"] == "2026-11-04"
    assert first["opportunity_id"] != second["opportunity_id"]
    assert all_day["start_date"] == all_day["end_date"] == "2026-11-06"
    assert all_day["start_at"] is None and all_day["end_at"] is None
    for draft in sessions:
        _validate_draft(draft)


def test_named_save_the_date_is_kept_without_inventing_registration(tmp_path):
    raw = _raw_post(
        "Save the date: November 25 for our Data Analytics Case Competition. More details coming soon!"
    )
    draft = build_draft(raw, tmp_path)
    assert draft["exclusion_reason"] is None
    assert draft["opportunity"]["start_date"] == "2026-11-25"
    assert draft["opportunity"]["registration_url"] is None


def test_exchange_destinations_have_independent_deadlines(tmp_path):
    raw = _raw_post(
        "Applications are now open for Fall 2027 exchanges!\n\n"
        "📅 Application deadlines:\nUK & Japan: December 2, 2026\n"
        "All other destinations: January 13, 2027\n\n"
        "Learn more and apply with the link in our bio!"
    )
    groups = split_exchange_deadline_draft(build_draft(raw, tmp_path), raw)
    early, late = [item["opportunity"] for item in groups]
    assert early["deadline_date"] == "2026-12-02"
    assert late["deadline_date"] == "2027-01-13"
    assert early["opportunity_id"] != late["opportunity_id"]
    assert early["source_url"] == late["source_url"]
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    assert expiration_reason(early, now) == "expired_deadline"
    assert expiration_reason(late, now) is None
    for draft in groups:
        assert draft["conflicts"] == []
        _validate_draft(draft)


def test_relative_event_date_uses_toronto_post_date_and_defers_to_explicit_date(tmp_path):
    raw = _raw_post("Case competition presentations are TOMORROW, 5–8 PM! Registration link in bio.")
    raw["posted_at"] = "2026-11-20T02:30:00Z"
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["start_date"] == "2026-11-20"
    raw["caption_raw"] += "\nUpdated date: November 22, 2026"
    corrected = build_draft(raw, tmp_path)
    assert corrected["opportunity"]["start_date"] == "2026-11-22"


def test_course_review_announcement_with_inline_time(tmp_path):
    raw = _raw_post(
        "Our PSYA01 Final Exam Review Session is scheduled December 8th 6:00-7:30PM "
        "on the PSYA01 voice channel in the General PNDA server.\n"
        "Join the Discord server through the link in our bio."
    )
    draft = build_draft(raw, tmp_path)
    _validate_draft(draft)
    assert draft["opportunity"]["start_date"] == "2026-12-08"
    assert draft["opportunity"]["start_at"] == "2026-12-08T23:00:00Z"


def test_dated_study_session_without_registration_is_an_event(tmp_path):
    raw = _raw_post(
        "Bridge the Gap\nJoin AMACSS for a first-year review and study session.\n"
        "Date: December 4, 2026\nTime: 3:00 PM – 5:00 PM\nLocation: IA2021"
    )
    draft = build_draft(raw, tmp_path)
    _validate_draft(draft)
    assert draft["opportunity"]["kind"] == "event"
    assert draft["opportunity"]["start_date"] == "2026-12-04"
    assert "workshop" in draft["opportunity"]["activity_type_ids"]


def test_funding_challenge_uses_application_deadline_and_university_short_link(tmp_path):
    raw = _raw_post(
        "Apply by Jan 5, 2027 for startup funding.\n"
        "Applications are now open for the 2027 YES Challenge.\n"
        "Learn more and apply: uoft.me/yes-challenge (link in bio)"
    )
    draft = build_draft(raw, tmp_path)
    _validate_draft(draft)
    opportunity = draft["opportunity"]
    assert opportunity["title"] == "2027 YES Challenge"
    assert opportunity["kind"] == "ongoing_opportunity"
    assert opportunity["deadline_date"] == "2027-01-05"
    assert opportunity["start_date"] is None
    assert opportunity["registration_url"] == "https://uoft.me/yes-challenge"


def test_extracts_only_explicit_text_and_records_compact_source_evidence(tmp_path):
    raw_post = _raw_post(
        "DS3 ML Bootcamp Workshop\n"
        "Date: Monday, October 26, 2026\n"
        "Time: 4 PM - 6 PM\n"
        "Location: IC-230\n"
        "For all registered participants."
    )

    draft = build_draft(raw_post, tmp_path)

    _validate_draft(draft)
    opportunity = draft["opportunity"]
    assert opportunity["title"] == "DS3 ML Bootcamp Workshop"
    assert opportunity["start_date"] == "2026-10-26"
    assert opportunity["start_at"] == "2026-10-26T20:00:00Z"
    assert opportunity["end_at"] == "2026-10-26T22:00:00Z"
    assert opportunity["start_precision"] == "datetime"
    assert opportunity["location"] == "IC-230"
    assert opportunity["activity_type_ids"] == ["workshop"]
    assert opportunity["topic_ids"] == ["data_ai"]
    assert opportunity["review_status"] == "needs_review"
    assert opportunity["beginner_level"] == "unknown"
    assert all(item["source_part"] == "caption" for item in draft["evidence"])
    assert opportunity["start_date_text"] == "Date: Monday, October 26, 2026 | Time: 4 PM - 6 PM"
    assert "registration_url" not in draft["missing_fields"]


def test_uses_only_successful_ocr_and_keeps_image_evidence_separate(tmp_path):
    raw_post = _raw_post(None, caption_status="unavailable")
    raw_post["media"] = [{
        "position": 2,
        "type": "image",
        "source_url": "https://cdn.example/poster.jpg",
        "local_path": "poster.jpg",
        "sha256": "b" * 64,
        "width": 1080,
        "height": 1080,
        "download_status": "downloaded",
    }, {
        "position": 3,
        "type": "image",
        "source_url": "https://cdn.example/other-poster.jpg",
        "local_path": "other-poster.jpg",
        "sha256": "c" * 64,
        "width": 1080,
        "height": 1080,
        "download_status": "downloaded",
    }]
    (tmp_path / "success.json").write_text(json.dumps({
        "image_hash": "c" * 64,
        "status": "success",
        "processed_at": "2026-10-22T14:00:00Z",
        "text": "Data Analytics Workshop\nLocation: IC-230",
    }), encoding="utf-8")
    (tmp_path / "low.json").write_text(json.dumps({
        "image_hash": "b" * 64,
        "status": "low_confidence",
        "processed_at": "2026-10-22T14:01:00Z",
        "text": "Register at https://wrong.example",
    }), encoding="utf-8")

    draft = build_draft(raw_post, tmp_path)

    _validate_draft(draft)
    assert draft["opportunity"]["title"] == "Data Analytics Workshop"
    assert draft["opportunity"]["registration_url"] is None
    assert {item["source_part"] for item in draft["evidence"]} == {"image_ocr"}
    assert {item["media_position"] for item in draft["evidence"]} == {3}


def test_does_not_create_opportunity_from_unavailable_caption():
    assert build_draft(_raw_post(None, caption_status="unavailable")) is None


def test_excludes_retrospective_posts_with_contract_valid_reason():
    draft = build_draft(_raw_post("Thank you for joining our workshop! Event recap"))

    _validate_draft(draft)
    assert draft["exclusion_reason"] == "retrospective_or_closed_call"
    assert draft["opportunity"]["review_status"] == "draft"


def test_conflicting_dates_are_left_unknown_for_review():
    draft = build_draft(_raw_post(
        "Workshop\nDate: October 26, 2026\nDate: November 2, 2026"
    ))

    assert draft["opportunity"]["start_date"] is None
    assert draft["opportunity"]["start_precision"] == "unknown"
    assert any("Multiple distinct event dates" in item for item in draft["conflicts"])


def test_link_in_bio_does_not_create_a_registration_url_or_missing_link_flag():
    draft = build_draft(_raw_post(
        "Register for our data workshop. Link in bio."
    ))

    assert draft["opportunity"]["registration_url"] is None
    assert "registration_url" not in draft["missing_fields"]


def test_missing_registration_url_is_reported_only_after_explicit_call_to_action():
    draft = build_draft(_raw_post("Register now for our data workshop."))

    assert "registration_url" in draft["missing_fields"]


def test_unclassified_topic_is_left_empty_instead_of_filled_with_other():
    draft = build_draft(_raw_post("Join us for a workshop on campus."))

    assert draft["opportunity"]["topic_ids"] == []


def test_ocr_internal_general_meeting_is_excluded(tmp_path):
    raw_post = _raw_post(None, caption_status="unavailable")
    raw_post["media"] = [{
        "position": 1,
        "type": "image",
        "source_url": "https://cdn.example/poster.jpg",
        "local_path": "poster.jpg",
        "sha256": "d" * 64,
        "width": 1080,
        "height": 1080,
        "download_status": "downloaded",
    }]
    (tmp_path / "meeting.json").write_text(json.dumps({
        "image_hash": "d" * 64,
        "status": "success",
        "processed_at": "2026-10-28T04:00:00Z",
        "text": "CREATE\nYEARLY\nGENERAL\nMEETING\n2026-27",
    }), encoding="utf-8")

    draft = build_draft(raw_post, tmp_path)

    _validate_draft(draft)
    opportunity = draft["opportunity"]
    assert opportunity["title"] == "YEARLY GENERAL MEETING"
    assert opportunity["kind"] == "event"
    assert opportunity["activity_type_ids"] == []
    assert opportunity["start_date"] is None
    assert opportunity["review_status"] == "draft"
    assert draft["exclusion_reason"] == "internal_club_meeting"


# Transcribed activity signals from the supplied THE BRIDGE / AA&CC posts.
def test_student_support_and_career_activity_examples(tmp_path):
    from src.opportunities.scan import opportunity_relevance
    examples = [
        ("YES Challenge. Scholarship opportunity for student entrepreneurs. Apply by Jan 5.", "2026-12-09", "ongoing_opportunity", None, "2027-01-05"),
        ("Join us for In The Field with CBC on February 3! Tour CBC and meet professionals.\nAttend one preparation session beforehand:\nWednesday, January 13 | 2 PM | IA4180\nMonday, January 18 | 2 PM | Virtual\nRegister through the link in bio!", "2026-12-10", "event", "2027-02-03", None),
        ("Join us at Find Your Route - Resource Roulette. Explore resources and mentorship.\nNovember 25, 2026\nCorrection - the event is from 4 PM - 6 PM.", "2026-11-17", "event", "2026-11-25", None),
        ("Join the upcoming UTemp Information Session to learn about flexible work.\nNovember 4, 2026", "2026-10-30", "event", "2026-11-04", None),
        ("Join Alumni Connections to meet U of T alumni and build professional connections.\nNov 11 | 6 PM - 8 PM. Register now!", "2026-10-29", "event", "2026-11-11", None),
        ("Industry Spotlight: Safety, Security & Defence. Join us to gain insight. November 12. Register now!", "2026-10-29", "event", "2026-11-12", None),
        ("Academic Advising for Black Students returns this Fall. Stop by every Thursday from 11 AM to 1 PM. No booking required.", "2026-09-15", "ongoing_opportunity", None, None),
        ("Join us for Careers in Health, a Health Professions Student Panel. October 21, 2026.", "2026-10-06", "event", "2026-10-21", None),
        ("Join us for an Industry Spotlight featuring networking opportunities! Oct 22. Register now.", "2026-10-06", "event", "2026-10-22", None),
        ("Join AA&CC for an In The Field experience. Students must attend ONE prep session on Oct 15 or 21 before the November 10 experience. Register now.", "2026-10-01", "event", "2026-11-10", None),
        ("Join us for In The Field with @sunlifeca to explore careers. Join one of two prep sessions below to attend the event on November 5:\nOct 8 | 2 PM\nOct 13 | 2 PM", "2026-10-01", "event", "2026-11-05", None),
        ("Get ready for Job Shadowing at UTSC! Sign up for a prep session by October 12. Register now.", "2026-09-30", "ongoing_opportunity", None, "2026-10-12"),
        ("Pursuing Further Education: The Black Experience. Hear Mark's perspective October 1, 2026. Registration is not required.", "2026-09-25", "event", "2026-10-01", None),
        ("Panelist for Pursuing Further Education: The Black Experience. October 1, 2026.", "2026-09-25", "event", "2026-10-01", None),
        ("Academic & Career Advising for Black Students. Book your appointment: uoft.me/bse-appt", "2026-09-20", "ongoing_opportunity", None, None),
        ("Career Circle is a 3-part interactive series. Sessions begin Sept 29. Session dates: Sept 29 | Oct 20 | Nov 24. Link in bio to register!", "2026-09-20", "event", None, None),
        ("Pursuing Further Education: The Black Experience. Join us on Thursday, October 1, 2026 to learn from Dr. Sabree. Registration is not required.", "2026-09-25", "event", "2026-10-01", None),
    ]
    for caption, posted, kind, start, deadline in examples:
        raw = _raw_post(caption)
        raw["posted_at"] = posted + "T12:00:00Z"
        assert opportunity_relevance(caption, False) != "exclude", caption
        draft = build_draft(raw, tmp_path)
        assert draft and not draft["exclusion_reason"], caption
        assert draft["opportunity"]["kind"] == kind, caption
        assert draft["opportunity"]["start_date"] == start, caption
        assert draft["opportunity"]["deadline_date"] == deadline, caption
        _validate_draft(draft)


def test_work_term_poster_presentations_keep_repeated_topics_and_dates(tmp_path):
    raw = _raw_post("Join our Virtual Work Term Poster Presentations.\nDates:\n• Jan 7: Physical Science\n• Jan 13: Physical Science\n• Jan 18: Molecular Biology\nMeeting links in Compass Calendar")
    raw["posted_at"] = "2026-12-12T12:00:00Z"
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert [item["opportunity"]["start_date"] for item in sessions] == ["2027-01-07", "2027-01-13", "2027-01-18"]
    assert len({item["opportunity"]["opportunity_id"] for item in sessions}) == 3
    for item in sessions:
        _validate_draft(item)


def test_connection_club_cohorts_preserve_start_and_end_dates(tmp_path):
    raw = _raw_post("Sign up for our 4-week Connection Clubs.\nConnection Club Offerings:\nJanuary (Thursdays, Jan 7 - Jan 28 from 1-2pm)\nFebruary (Wednesdays, Feb 3 - Mar 3 from 3-4pm, excluding Feb 17)\nMarch (Mondays, Mar 8 - Mar 29 from 1-2pm)")
    raw["posted_at"] = "2026-11-27T12:00:00Z"
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert [(item["opportunity"]["start_date"], item["opportunity"]["end_date"]) for item in sessions] == [("2027-01-07", "2027-01-28"), ("2027-02-03", "2027-03-03"), ("2027-03-08", "2027-03-29")]
    for item in sessions:
        _validate_draft(item)


def test_explicit_time_correction_precedes_original_caption_and_poster(tmp_path):
    raw = _raw_post("Join us at Find Your Route - Resource Roulette.\nNovember 25, 2026\n5 p.m. to 6 p.m.\nCorrection - the event is from 4:00 p.m. - 6:00 p.m.")
    draft = build_draft(raw, tmp_path)
    item = draft["opportunity"]
    assert not draft["conflicts"]
    assert item["start_at"] == "2026-11-25T21:00:00Z"
    assert item["end_at"] == "2026-11-25T23:00:00Z"
    _validate_draft(draft)


def test_advising_uses_labelled_booking_link_and_weekly_hours(tmp_path):
    raw = _raw_post("Academic & Career Advising for Black Students.\nBook your appointment: uoft.me/bse-appt\nLearn more: uoft.me/AACC-BSE\nStop by every Thursday from 11 a.m. to 1 p.m. No booking required.")
    draft = build_draft(raw, tmp_path)
    item = draft["opportunity"]
    assert item["kind"] == "ongoing_opportunity"
    assert item["registration_url"] == "https://uoft.me/bse-appt"
    assert item["time_commitment"] == "Thursdays 11 a.m. – 1 p.m."
    assert item["deadline_date"] is None
    assert not draft["conflicts"]
    _validate_draft(draft)


def test_student_support_explicit_end_date_is_not_a_start_date(tmp_path):
    raw = _raw_post("Academic Advising for Black Students. Every Thursday from 11 a.m. to 1 p.m. No booking required.\nAvailable until November 26, 2026.")
    item = build_draft(raw, tmp_path)["opportunity"]
    assert item["start_date"] is None
    assert item["end_date"] == "2026-11-26"
    assert expiration_reason(item, datetime(2026, 11, 27, 12, tzinfo=timezone.utc)) == "expired_end"


def test_professional_development_series_uses_each_venue(tmp_path):
    raw = _raw_post("Professional Development Series: Fall 2026 Workshops\n"
                    "Communicating Like a Professional\nTuesday, Sept 29 | 12:00 - 1:00pm | Virtual\n"
                    "Event Planning 101: From Idea to Execution\nWednesday, Oct 7 | 4:30 - 5:30pm | BV 340\n"
                    "Adobe Basics: Premiere Pro & Lightroom\nThursday, Oct 22 | 2:00 - 4:00pm | BV 494\n"
                    "Build Your Creative Portfolio\nTuesday, Nov 17 | 12:00 - 1:00pm | Virtual")
    sessions = split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert len(sessions) == 4
    assert [item["opportunity"]["location"] for item in sessions] == ["Virtual", "BV 340", "BV 494", "Virtual"]
    for item in sessions:
        _validate_draft(item)


def test_hybrid_event_preserves_both_schedules(tmp_path):
    raw = _raw_post("Exploring Government Careers\nJoin us for an industry panel.\n"
                    "Wed Nov 04 | 5–7 pm (In person)| 5–6 pm (virtual)\nLocation: Catalyst Centre or Zoom")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["format"] == "hybrid"
    assert draft["opportunity"]["start_at"] == "2026-11-04T22:00:00Z"
    assert draft["opportunity"]["end_at"] == "2026-11-05T00:00:00Z"
    assert "5–6 pm (virtual)" in draft["opportunity"]["time_commitment"]
    _validate_draft(draft)


def test_management_carousel_splits_named_poster_rows(tmp_path):
    from src.opportunities.extract import split_poster_schedule_draft
    raw = _raw_post("That next co-op is closer than you think! Register for upcoming events, link in bio.")
    raw["posted_at"] = "2026-12-05T15:00:00Z"
    for position, poster in enumerate(("Kickoff Seminars\nThu, Jan 7\n2:30 to 3:30 p.m. (IC 302)\nTue, Jan 12\n1:30 to 2:30 p.m. (IC 318)\nWed, Jan 13\n1:30 to 2:30 p.m. (IC 318)", "Student 2 Student: Networking Breakfast Prep Session\nMon, Jan 18\n5 to 7 p.m. (IC 150)"), 3):
        digest = str(position) * 64
        raw["media"].append({"type": "image", "download_status": "downloaded", "position": position, "sha256": digest})
        (tmp_path / f"{position}.json").write_text(json.dumps({"image_hash": digest, "status": "success", "text": poster}), encoding="utf-8")
    sessions = split_poster_schedule_draft(build_draft(raw, tmp_path), raw, tmp_path)
    assert [item["opportunity"]["start_date"] for item in sessions] == ["2027-01-07", "2027-01-12", "2027-01-13", "2027-01-18"]
    assert len({item["opportunity"]["opportunity_id"] for item in sessions}) == 4
    assert sessions[-1]["opportunity"]["location"] == "IC 150"
    assert all(item["source_part"] == "image_ocr" for draft in sessions for item in draft["evidence"] if item["field"] == "title")
    for item in sessions:
        _validate_draft(item)


def test_da_vinci_continuous_dates_and_early_bird(tmp_path):
    raw = _raw_post("Da Vinci Competition 2027, a 36-hour hybrid case competition.\n"
                    "January 15–17, 2027\nDay 1: Competition Launch\nDay 2: Virtual Competition\n"
                    "Day 3: In-Person Presentations & Awards\nEarly Bird: $15/team until December 21\nGrab your tickets now!")
    raw["posted_at"] = "2026-12-12T15:00:00Z"
    draft = build_draft(raw, tmp_path)
    opportunity = draft["opportunity"]
    assert opportunity["start_date"] == "2027-01-15"
    assert opportunity["end_date"] == "2027-01-17"
    assert opportunity["deadline_date"] is None
    assert expiration_reason(opportunity, datetime(2027, 1, 16, 12, tzinfo=timezone.utc)) is None
    _validate_draft(draft)


def test_early_bird_registration_is_not_final_deadline(tmp_path):
    raw = _raw_post("Register for Invitationals by December 18th to catch the early bird price.\n"
                    "January 9th, 2027\n10AM–3PM\nLocation: Sam Ibrahim Building")
    raw["posted_at"] = "2026-12-14T15:00:00Z"
    opportunity = build_draft(raw, tmp_path)["opportunity"]
    assert opportunity["start_date"] == "2027-01-09"
    assert opportunity["deadline_date"] is None


def test_devfest_day_month_date(tmp_path):
    raw = _raw_post("Meet our DevFest Toronto 2026 speaker.\nSunday, 15 November 2026\nLocation: Northeastern University, Toronto")
    assert build_draft(raw, tmp_path)["opportunity"]["start_date"] == "2026-11-15"


def test_interest_form_is_ongoing_without_invented_deadline(tmp_path):
    raw = _raw_post("Microsoft x UTSC AI Case Competition Interest Form is NOW OPEN!\nComing Winter 2027.\nFill out the interest form through the link in bio!")
    opportunity = build_draft(raw, tmp_path)["opportunity"]
    assert opportunity["kind"] == "ongoing_opportunity"
    assert opportunity["deadline_date"] is None


def test_specialist_summit_two_shifts(tmp_path):
    raw = _raw_post("Specialist Summit\nWednesday, Nov 11\nShift 1: 5-6 PM | Shift 2: 6-7 PM\nLocation: IC Atrium\nSign up link in bio!")
    opportunity = build_draft(raw, tmp_path)["opportunity"]
    assert opportunity["start_at"] == "2026-11-11T22:00:00Z"
    assert opportunity["end_at"] == "2026-11-12T00:00:00Z"
    assert "Shift 2" in opportunity["time_commitment"]


def test_volunteer_recruitment_uses_deadline(tmp_path):
    raw = _raw_post("VOLUNTEERS NEEDED — ACCOUNTING ORIENTATION\nLooking for volunteers.\nOctober 27, 2026\nDeadline: Oct 7, 2026\nSign up through the link in our bio!")
    opportunity = build_draft(raw, tmp_path)["opportunity"]
    assert opportunity["kind"] == "ongoing_opportunity"
    assert opportunity["deadline_date"] == "2026-10-07"


def test_student_club_fairs_fundraisers_and_donation_drives(tmp_path):
    from src.opportunities.scan import opportunity_relevance

    for caption in (
        "Come visit our Campus Group Fair booth! September 28, 2026",
        "Krispy Kreme donut fundraiser\nNovember 24, 2026\n1-4 PM",
        "Holiday Donation Drive\nDecember 16–18, 1-5 PM",
    ):
        assert opportunity_relevance(caption, True) != "exclude"
        draft = build_draft(_raw_post(caption), tmp_path)
        assert draft["opportunity"]["kind"] == "event"
        _validate_draft(draft)
    assert draft["opportunity"]["start_date"] == "2026-12-16"
    assert draft["opportunity"]["end_date"] == "2026-12-18"
    assert draft["opportunity"]["time_commitment"]
    assert not draft["opportunity"]["start_at"]


def test_waitlist_mention_does_not_convert_networking_event(tmp_path):
    draft = build_draft(_raw_post("Networking Night\nOctober 23\n6-8 PM\nSign up via the link in our bio! You will be notified if placed on the waitlist."), tmp_path)
    assert draft["opportunity"]["kind"] == "event"
    assert draft["opportunity"]["start_date"] == "2026-10-23"


def test_recruitment_role_counts_and_team_registration(tmp_path):
    draft = build_draft(_raw_post("We are hiring:\n\n1x Marketing\n2x Finance\n(x1) Outreach Director\nSocial Media Manager (2)\n\nApply by October 30"), tmp_path)
    assert draft["opportunity"]["responsibilities"].splitlines() == [
        "1x Marketing", "2x Finance", "(x1) Outreach Director", "Social Media Manager (2)"
    ]
    _validate_draft(draft)
    draft = build_draft(_raw_post("Research Case Competition\nRegister your team today.\nRegister by October 30 at 11:59 PM"), tmp_path)
    assert draft["opportunity"]["kind"] == "ongoing_opportunity"
    assert draft["opportunity"]["deadline_date"] == "2026-10-30"


def test_forwarded_club_posts_room_and_placeholder(tmp_path):
    raw = _raw_post("Join us for DIY Glass Mosaic Coasters!\n📍 Nov 27 | 1-4 PM | BV 260")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["location"] == "BV 260"
    assert draft["opportunity"]["title"] == "DIY Glass Mosaic Coasters"
    raw = _raw_post("Come to our UHN Co-op Research Panel!\nNovember 27\nLocation: TBA")
    assert build_draft(raw, tmp_path)["opportunity"]["location"] is None
    raw = _raw_post("Crafts and sips! Feel free to drop by in BV 363 on November 30")
    assert build_draft(raw, tmp_path)["opportunity"]["location"] == "BV 363"


def test_sign_up_in_bio_is_actionable_even_with_save_the_date(tmp_path):
    from src.opportunities.scan import opportunity_relevance
    caption = "Launch Party! Sign up in our bio. Save the date. May 27, 2026"
    assert opportunity_relevance(caption, True) == "collect"
    assert not build_draft(_raw_post(caption), tmp_path)["exclusion_reason"]


def test_frosh_and_student_welfare_and_submission_calls(tmp_path):
    from src.opportunities.scan import opportunity_relevance
    cases = [
        ("Frosh Club Tabling! Stop by, grab a treat. September 6, 2026", "event"),
        ("Goodie bags packed with snacks, study supplies and a Red Bull Sample. Pick yours up November 30, 2026.", "event"),
        ("CALL FOR STUDENT-CREATED LINA01 & LINA02 GAMES! Submission Deadline: November 6 at 11:59 PM", "ongoing_opportunity"),
        ("Abstract Submissions Are Now Open! Scarborough Undergraduate Linguistics Conference happening on February 26, 2027.\nSubmission Deadline: January 15, 2027, at 11:59 PM", "ongoing_opportunity"),
    ]
    for caption, kind in cases:
        assert opportunity_relevance(caption, True) != "exclude"
        draft = build_draft(_raw_post(caption), tmp_path)
        assert draft["opportunity"]["kind"] == kind
        _validate_draft(draft)
    assert draft["opportunity"]["deadline_date"] == "2027-01-15"
    assert draft["opportunity"]["start_date"] == "2027-02-26"


def test_alternative_webinar_dates_and_rsvp(tmp_path):
    raw = _raw_post("Join Prep101’s FREE live webinar, High-Yield MCAT Strategies!\nWed, Nov 25 from 8:00–9:30 PM ET OR Sat, Nov 28 from 7:00–8:30 PM ET\nRegister FREE at the link in our bio")
    draft = build_draft(raw, tmp_path)
    sessions = split_timed_schedule_draft(draft, raw)
    assert [item["opportunity"]["start_date"] for item in sessions] == ["2026-11-25", "2026-11-28"]
    for session in sessions:
        _validate_draft(session)
    raw = _raw_post("Exam De-stressor!\nNovember 18 | 5:30 PM\nLocation: KW329\nRSVP by November 17th 11:59 PM, link in bio!")
    opportunity = build_draft(raw, tmp_path)["opportunity"]
    assert opportunity["start_date"] == "2026-11-18"
    assert opportunity["deadline_date"] == "2026-11-17"


def test_recruitment_departments_and_ccr(tmp_path):
    raw = _raw_post("IDC IS HIRING!\nWe’re opening recruitment for five departments:\n📌 Program\n📌 Logistics\n📌 Outreach\n📌 Marketing\n📌 Finance\n\nApply by January 1!")
    raw["posted_at"] = "2026-12-02T13:00:00Z"
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["deadline_date"] == "2027-01-01"
    assert draft["opportunity"]["responsibilities"].splitlines() == ["Program", "Logistics", "Outreach", "Marketing", "Finance"]
    raw = _raw_post("Join us for our Reflection Room session!\nDate: December 4\nTime: 3-5 PM\nLocation: SL232\nThis event counts towards CCR. Register with the link in our bio!")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["ccr_status"] == "yes"
    _validate_draft(draft)


def test_live_review_and_independently_accessible_resources(tmp_path):
    from src.opportunities.extract import opportunity_variants
    raw = _raw_post("PSYA01 Final Exam Review Session\nDecember 8\n6-7:30 PM\nPractice questions will be available after. Join the Discord server through the link in our bio.")
    draft = build_draft(raw, tmp_path)
    variants = opportunity_variants(draft, raw, tmp_path)
    assert len(variants) == 2
    event, resource = variants
    assert event["opportunity"]["start_date"] == "2026-12-08"
    assert resource["opportunity"]["kind"] == "ongoing_opportunity"
    assert resource["opportunity"]["start_date"] is None
    assert resource["opportunity"]["deadline_date"] is None
    _validate_draft(resource)


def test_component_schedule_and_inline_location(tmp_path):
    raw = _raw_post("Asian Music Festival\nNovember 17\nAsian Market: 2:30-5:30 PM\nAsian Music Performance Night: 6:30-9:30 PM\nLocation 📍\nUTSC Meeting Place")
    draft = build_draft(raw, tmp_path)
    assert draft["opportunity"]["location"] == "UTSC Meeting Place"
    assert draft["opportunity"]["start_at"] == "2026-11-17T19:30:00Z"
    assert draft["opportunity"]["end_at"] == "2026-11-18T02:30:00Z"
    assert "Performance Night" in draft["opportunity"]["time_commitment"]
    raw = _raw_post("Mix N’ Mingle.\n📍 Where: EV Atrium 📅 When: November 24 | 5-7 PM\nSign up from the link in our bio!")
    assert build_draft(raw, tmp_path)["opportunity"]["location"] == "EV Atrium"


def test_poster_course_rows_and_until_deadline(tmp_path):
    from src.opportunities.extract import split_poster_schedule_draft
    raw = _raw_post("Our tutors are hosting online review sessions on Zoom. Sign up in our bio!")
    raw["media"] = [{"type": "image", "position": 1, "download_status": "downloaded", "sha256": "b"*64}]
    (tmp_path / "ocr.json").write_text(json.dumps({"image_hash": "b"*64, "status": "success",
        "text": "FINALS REVIEW SESSION\nEESA01........DEC 10 | 3PM-5PM\nCHMA10........DEC 11 | 1PM-3PM\nCHMB41........DEC 12 | 11AM-1PM\nPHYA11........DEC 14 | 1PM-3PM"}))
    draft = build_draft(raw, tmp_path)
    sessions = split_poster_schedule_draft(draft, raw, tmp_path)
    assert [item["opportunity"]["title"].split()[0] for item in sessions] == ["EESA01", "CHMA10", "CHMB41", "PHYA11"]
    for session in sessions:
        _validate_draft(session)
    raw = _raw_post("ABBS is hiring!\nAccepting applications until September 26")
    raw["posted_at"] = "2026-09-20T13:00:00Z"
    assert build_draft(raw, tmp_path)["opportunity"]["deadline_date"] == "2026-09-26"


def test_verified_cohort_correction_is_bound_to_source_version(tmp_path, monkeypatch):
    from src.opportunities import extract
    raw = _raw_post("Sign up for our 4-week Connection Clubs.\nConnection Club Offerings:\nJanuary (Thursdays, Jan 7 - Jan 28 from 1-2pm)\nFebruary (Wednesdays, Feb 3 - Mar 3 from 3-4pm)\nMarch (Mondays, Mar 8 - Mar 29 from 1-2pm)")
    raw["posted_at"] = "2026-11-27T12:00:00Z"
    record = {"source_url": "https://www.utsc.utoronto.ca/hwc/connectu-connecting-students-creating-community",
              "cohort_corrections": {"January": {"start_date": "2027-01-14", "end_date": "2027-02-04",
                                                   "evidence_text": "January (Thursdays, Jan 14 - Feb 4 from 1-2pm)"}}}
    monkeypatch.setattr(extract, "verified_official_activity", lambda source: record if source["content_hash"] == raw["content_hash"] else {})
    sessions = extract.split_timed_schedule_draft(build_draft(raw, tmp_path), raw)
    assert len(sessions) == 3
    jan = sessions[0]
    assert jan["opportunity"]["start_date"] == "2027-01-14"
    assert jan["opportunity"]["end_date"] == "2027-02-04"
    assert any(e["source_part"] == "official_web" and e["source_url"] == record["source_url"] for e in jan["evidence"])
    _validate_draft(jan)
    changed = {**raw, "content_hash": "b" * 64}
    assert extract.split_timed_schedule_draft(build_draft(changed, tmp_path), changed)[0]["opportunity"]["start_date"] == "2027-01-07"


def test_open_enrollment_requires_current_independent_confirmation(monkeypatch):
    from src.opportunities import extract
    raw = _raw_post("Join the AMACSS Colloquium. Sign-ups are now open!")
    record = {"open_enrollment": True, "registration_url": "https://example.org/apply", "checked_at": "2026-12-23T04:54:59Z"}
    monkeypatch.setattr(extract, "verified_official_activity", lambda raw: record)
    item = {"registration_url": record["registration_url"]}
    assert extract.verified_open_enrollment(raw, item, datetime(2026, 12, 23, 5, tzinfo=timezone.utc))
    assert not extract.verified_open_enrollment(raw, item, datetime(2026, 12, 27, tzinfo=timezone.utc))
    assert not extract.verified_open_enrollment(raw, {"registration_url": "https://example.org/other"}, datetime(2026, 12, 23, 5, tzinfo=timezone.utc))


@pytest.mark.parametrize(("text", "skills", "topics"), [
    ("Digital Tamil Studies Symposium starts here, designed for happy students", set(), set()),
    ("Paws for a break with the law society: laws and excellence", set(), set()),
    ("Learn Git, Python and Excel in our arts & culture workshop", {"git", "python", "excel"}, {"arts_culture"}),
    ("Entrepreneurship and business networking", set(), {"business"}),
])
def test_tags_match_whole_words(text, skills, topics):
    from src.opportunities import extract
    parts = [{"text": text, "source_part": "caption", "media_position": None}]
    assert set(extract._skills(parts)) == skills
    assert set(extract._classified_values(parts, extract.TOPIC_RULES, extract._contains_word)) == topics


def test_online_activity_with_a_venue_part_is_hybrid(tmp_path):
    caption = "REVIVE case competition\nSaturday, January 30, 2027\nSimulation: Online\n"
    assert build_draft(_raw_post(caption + "Networking Gala: Seeley Hall"), tmp_path)["opportunity"]["format"] == "hybrid"
    assert build_draft(_raw_post(caption + "Networking Gala: Zoom"), tmp_path)["opportunity"]["format"] == "online"


@pytest.mark.parametrize(("caption", "expected"), [
    ("Join us!\n🎓 Exclusively for undergraduate students registered in the PSAP program.", "Exclusively for undergraduate students registered in the PSAP program."),
    ("👤 Eligibility: Students across Ontario\n🎟️ Ticket price: $39", "Eligibility: Students across Ontario"),
    ("Register soon ⏳ Event is open to all students outside of UTSC. See you!", "Event is open to all students outside of UTSC."),
    ("Disclaimer: ticket eligibility: subject to final approval and discretion.", None),
    ("We are open to feedback.", None),
])
def test_public_eligibility_keeps_only_who_may_take_part(caption, expected):
    assert public_eligibility(caption, None) == expected


def test_club_posts_need_the_tool_not_the_everyday_word():
    def skills(text):
        return set(_skills([{"text": text, "source_part": "caption", "media_position": None}]))

    assert skills("Treats to spark long-lasting friendships\nstill in holy azure shining\nSpark excitement!") == set()
    assert skills("Learn Spark, Azure and Excel") == {"spark", "azure", "excel"}
    assert "excel" in skills("How to Excel Level 3")


@pytest.mark.parametrize("caption, location, attendance", [
    ("Workshop on November 20, 2026\n📍 EV Atrium 🗓️", "EV Atrium", "in_person"),
    ("Workshop on November 20, 2026\n📍 KW160 🔗 Sign up using the link in our bio", "KW160", "in_person"),
    ("Register for the office visit on November 20, 2026\n📍 81 Bay St., Toronto 👔 Business casual 🎟️ $7", "81 Bay St., Toronto", "in_person"),
    ("Join us on November 19, from 6-8pm in the IC Atrium for our panel!", "IC Atrium", "in_person"),
    ("Register now for our Open House on November 16, 2026, 2-4 p.m. (AA142)", "AA142", "in_person"),
    ("Join us today @ IA-2120 for the workshop on November 20, 2026", "IA-2120", "in_person"),
    ("Workshop on November 20, 2026\n📍 Catalyst Centre or Zoom", "Catalyst Centre or Zoom", "hybrid"),
    ("Workshop on November 20, 2026\n📍 Zoom (register in bio for the link)", "Zoom", "online"),
    ("Join us for a tour of our lab: lab tours run November 20, 2026", None, "in_person"),
    ("Workshop on November 20, 2026. Register online!\n📍 IC 200", "IC 200", "in_person"),
    ("Workshop on November 20, 2026\n📍 Location: TBA", None, "unknown"),
    ("Competition on November 20, 2026\nWhere:\n🥉 3rd Place: Gift card 🎁", None, "unknown"),
])
def test_venue_is_clean_and_decides_how_people_attend(tmp_path, caption, location, attendance):
    draft = build_draft(_raw_post(caption), tmp_path)
    assert (draft["opportunity"]["location"], draft["opportunity"]["format"]) == (location, attendance)
    _validate_draft(draft)


@pytest.mark.parametrize("caption, types", [
    ("IDC IS HIRING! We are opening recruitment.\nFinance\nWorkshop and Social events\nVolunteer outreach\nApply by January 1", ["recruitment"]),
    ("Social Sciences & Humanities Grad School Expo, November 17, 2026. RSVP now", ["other"]),
    ("Follow our social media and register to talk to an advisor on November 17, 2026", []),
    ("Join our lab tour on November 17, 2026", ["research"]),
    ("Join us for a talk with a property law scholar on November 17, 2026", ["talk"]),
    ("Applications are now open for the Storytelling Fellowship. Apply by November 17, 2026", ["recruitment"]),
    ("Join us for an intro to camera settings on November 17, 2026", ["workshop"]),
    ("Sign up for our Connection Clubs on November 17, 2026", ["social"]),
])
def test_activity_types_describe_the_activity(tmp_path, caption, types):
    opportunity = build_draft(_raw_post(caption), tmp_path)["opportunity"]
    assert opportunity["activity_type_ids"] == types
    if types == ["recruitment"]:
        assert opportunity["topic_ids"] == []


@pytest.mark.parametrize(("poster", "attendance"), [
    ("Explore the centre's work", "unknown"),
    ("Tour CBC's Toronto Head Office", "in_person"),
])
def test_required_preparation_session_is_stated_and_not_read_as_the_venue(tmp_path, monkeypatch, poster, attendance):
    from src.opportunities import extract
    caption = "Join us for In The Field with a local employer on February 11!"
    text = (f"{poster}\nPreparation Sessions\nTuesday, January 19\n2:00 p.m. IA4180\n2:00 p.m. Virtual\n"
            "To attend In The Field on February 11, students must attend one\n"
            "preparation session in advance: either the in-person or the virtual.\nREGISTER NOW")
    monkeypatch.setattr(extract, "_source_parts", lambda *_: [
        {"source_part": "caption", "media_position": None, "text": caption},
        {"source_part": "image_ocr", "media_position": 1, "text": text},
    ])
    opportunity = build_draft(_raw_post(caption), tmp_path)["opportunity"]
    note = ("To attend In The Field on February 11, students must attend one preparation session in advance: "
            "either the in-person or the virtual.")
    assert (opportunity["format"], opportunity["location"]) == (attendance, None)
    assert public_eligibility(caption, opportunity["eligibility_note"]) == note


def test_an_optional_information_session_is_not_a_requirement():
    assert public_eligibility("Come to our information session on January 19 to learn more.", None) is None
    assert public_eligibility("You must register. Our info session is online.", None) is None
