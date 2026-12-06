from datetime import date

from src.opportunities.scan import (
    _draft_is_expired,
    opportunity_relevance,
)


def test_relevance_keeps_explicit_opportunities_and_skips_retrospectives():
    assert opportunity_relevance("Applications open for our research assistant team", False) == "collect"
    assert opportunity_relevance("Join us for our workshop next week", False) == "collect"
    assert opportunity_relevance("Registration link in bio for the summit", False) == "collect"
    assert opportunity_relevance(
        "Career panel invites you to apply today; registration is required",
        False,
    ) == "collect"
    assert opportunity_relevance("MESA x HRA Sports Day is here", True) == "inspect_image"
    assert opportunity_relevance("Event recap: thank you for joining", False) == "exclude"
    assert opportunity_relevance(
        "Thank you to everyone who joined the program. Stay tuned for upcoming events.",
        True,
    ) == "exclude"
    assert opportunity_relevance("Congratulations to our graduating members", False) == "exclude"
    assert opportunity_relevance("Packing for Hack the Valley 11?", True) == "exclude"
    assert opportunity_relevance("Welcome back to our conference sponsor!", True) == "exclude"
    assert opportunity_relevance("The AMACSS Lounge is launching!", True) == "exclude"
    assert opportunity_relevance(
        "HTV attendees get 20% OFF at our partner locations October 16-23",
        True,
    ) == "exclude"


def test_missing_caption_is_only_a_bounded_image_ocr_fallback():
    assert opportunity_relevance(None, True) == "inspect_image"
    assert opportunity_relevance("", True) == "inspect_image"
    assert opportunity_relevance(None, False) == "exclude"


def test_relevance_preserves_a_dated_next_session_and_an_image_based_program():
    assert opportunity_relevance(
        "Thank you to those who attended the bootcamp. Get ready for our next session!\n"
        "Date: Monday, Nov. 30, 2026",
        False,
    ) == "collect"
    assert opportunity_relevance("Get connected with our Connection Clubs! Link in bio!", True) == "inspect_image"


def test_draft_date_filter_skips_expired_events_and_deadlines():
    assert _draft_is_expired(
        {"opportunity": {"kind": "event", "start_date": "2026-10-19"}},
        today=date(2026, 10, 28),
    )
    assert _draft_is_expired(
        {"opportunity": {"kind": "ongoing_opportunity", "deadline_date": "2026-10-27"}},
        today=date(2026, 10, 28),
    )
    assert not _draft_is_expired(
        {"opportunity": {"kind": "event", "start_date": "2026-11-02"}},
        today=date(2026, 10, 28),
    )
    assert _draft_is_expired(
        {
            "opportunity": {
                "kind": "event",
                "start_date": None,
                "description": "Review seminar\nDate: Tuesday, October 13",
            }
        },
        today=date(2026, 10, 28),
    )
    assert not _draft_is_expired(
        {
            "opportunity": {
                "kind": "event",
                "start_date": None,
                "description": "Career panel\nDate: November 2",
            }
        },
        today=date(2026, 10, 28),
    )
    assert _draft_is_expired(
        {
            "opportunity": {
                "kind": "event",
                "start_date": "2026-11-02",
                "deadline_date": "2026-10-22",
                "description": "Career panel\nApply by October 22",
            }
        },
        today=date(2026, 10, 28),
    )
    assert _draft_is_expired(
        {"opportunity": {"kind": "event", "description": "Newsletter opportunity"}},
        today=date(2026, 10, 28),
        source_text="Delegate 101 OCT 21\nDelegate Registration Deadline OCT 23",
    )
    assert _draft_is_expired(
        {"opportunity": {"kind": "event", "description": "Newsletter opportunity"}},
        today=date(2026, 10, 28),
        source_text=(
            "Delegate 101:\n21\nNationals Winners Panel\nOCT\n"
            "23\nDelegate Registration Deadline\nOCT"
        ),
    )
    assert _draft_is_expired(
        {
            "opportunity": {
                "kind": "event",
                "start_date": "2026-11-02",
                "deadline_date": None,
                "description": "Career panel\nApply today through link by October 22",
            }
        },
        today=date(2026, 10, 28),
    )
