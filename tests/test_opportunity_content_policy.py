"""The agreed list of what is collected and what is left out, for every account."""

import json
from datetime import datetime, timezone

import pytest

from src.opportunities.content import doubt_reasons, exclusion_reason
from src.opportunities.extract import build_draft
from src.opportunities.scan import opportunity_relevance
from src.opportunities.triage import process_local_post
from tests.test_opportunity_extract import _raw_post


@pytest.mark.parametrize("caption,activity", [
    ("Winter Party! January 23, 2027 at 7 PM in the Student Centre.", "social"),
    ("Winter Party January 23, 2027. 20% off tickets with promo code UTSC.", "social"),
    ("Montreal trip February 15, 2027! Bus leaves at 8 AM from UTSC.", "social"),
    ("Movie night January 21, 2027 at 6 PM in SY 110. All students welcome!", "social"),
    ("Free breakfast January 13, 2027 at 9 AM in the Student Centre while supplies last.", "social"),
    ("Hoodie giveaway! January 12, 2027 at noon in the Student Centre. First come, first served.", "social"),
    ("Free study supplies on January 14, 2027 at 11 AM, Bladen Wing.", "social"),
    ("Annual Gala February 27, 2027. Tickets include dinner and an open bar. Tickets available now.", "social"),
    ("Research seminar January 22, 2027 at 3 PM in SW 309. Everyone welcome.", "talk"),
    ("Resume Workshop January 20, 2027 at 5 PM. Free pizza! Register now.", "workshop"),
    ("Join us for a Resume Workshop January 20, 2027. Raffle prizes: follow us and tag a friend.", "workshop"),
    ("Blockchain workshop January 20, 2027 at 5 PM. Learn about airdrops. Register now.", "workshop"),
    ("Industry networking night January 16, 2027. 19+. Register now, link in bio.", "networking"),
    ("We're hiring event staff. Must be 19+. DJ experience a plus. Apply by January 20, 2027.", "recruitment"),
])
def test_open_activities_are_collected_with_one_tag(tmp_path, caption, activity):
    assert opportunity_relevance(caption, False) == "collect"
    draft = build_draft(_raw_post(caption), tmp_path)
    assert draft["exclusion_reason"] is None
    assert draft["opportunity"]["activity_type_ids"] == [activity]


@pytest.mark.parametrize("caption,reason", [
    ("Nightclub takeover January 16, 2027! Tickets available, link in bio.", "nightlife_event"),
    ("Pub crawl January 16, 2027. Sign up via link in bio.", "nightlife_event"),
    ("Kickoff party January 16, 2027, 19+, DJ all night. Tickets available.", "nightlife_event"),
    ("Vote for Jane Doe for SCSU President! Register to vote by February 2, 2027.", "campaign_content"),
    ("Vote NO on the referendum, February 2, 2027.", "campaign_content"),
    ("Join us at the rally against OSAP cuts on January 20, 2027.", "campaign_content"),
    ("Our token launches January 20, 2027! Register for the airdrop now.", "token_promotion"),
    ("Mint our NFT January 20, 2027! Sign up for the whitelist.", "token_promotion"),
    ("Bar takeover January 16, 2027! Sign up.", "nightlife_event"),
    ("Register for a free SIM card! Use code UTSC for $10 off until January 31, 2027.", "discount_promotion"),
    ("Happy Lunar New Year! Enjoy the celebrations on February 17, 2027.", "greeting"),
    ("GIVEAWAY! Follow us, like this post and tag 2 friends. Sign up by January 10, 2027.", "prize_draw"),
    ("Sign up with promo code UTSC for 20% off meal delivery until January 31, 2027!", "discount_promotion"),
])
def test_unwanted_content_is_left_out_even_with_a_call_to_action(tmp_path, caption, reason):
    assert exclusion_reason(caption) == reason
    assert opportunity_relevance(caption, True) == "exclude"
    assert build_draft(_raw_post(caption), tmp_path)["exclusion_reason"] == reason


@pytest.mark.parametrize("caption", [
    "Vote for your favourite poster at our Research Fair January 20, 2027! Register now.",
    "Join us for the SCSU all-candidates debate January 28, 2027 at 5 PM.",
    "Academic petition workshop January 20, 2027 at 1 PM. Register now.",
    "Annual General Meeting January 25, 2027 at 6 PM. Open to all students. Vote for your new executive team! Candidates will speak.",
    "Join our AGM January 25, 2027. Everyone welcome. Vote for next year's president.",
    "Run for a position! Nominations open January 18, 2027. Apply by January 25, 2027. Members vote for candidates later.",
    "Law society panel January 20, 2027: the history of student protest against tuition fees. Register now.",
    "Welcome Party January 15, 2027 at 6 PM, Student Centre. All ages, 19+ for drinks.",
    "Win a $5000 prize! Pitch your startup February 6, 2027. Tag your teammate and apply by January 20, 2027.",
    "We're recruiting campus ambassadors! Get your own referral code. Apply by January 20, 2027.",
    "March for better mental health: charity walk March 6, 2027. Register now.",
    "Happy Lunar New Year! Celebration February 17, 2027 at 5 PM in the Meeting Place.",
    "Buy 2 tickets get 10% off! Semi-formal February 12, 2027. Get yours, link in bio.",
    "Third-party tools workshop January 20, 2027. Register now.",
])
def test_similar_words_do_not_exclude_a_real_activity(tmp_path, caption):
    assert exclusion_reason(caption) is None
    assert opportunity_relevance(caption, False) == "collect"
    assert build_draft(_raw_post(caption), tmp_path)["exclusion_reason"] is None


@pytest.mark.parametrize("caption", [
    "Free tax clinic March 5, 2027 in IC 200. Book your appointment.",
    "Karaoke January 22, 2027 at 7 PM. Everyone welcome!",
    "Bake sale January 14, 2027 11 AM in the Meeting Place.",
])
def test_a_collected_post_is_not_dropped_unseen_afterwards(tmp_path, caption):
    assert opportunity_relevance(caption, False) == "collect"
    assert build_draft(_raw_post(caption), tmp_path) is not None


def _decide(tmp_path, caption):
    post = _raw_post(caption)
    for field in ("posted_at", "first_seen_at", "last_seen_at", "last_fetched_at"):
        post[field] = "2026-12-30T13:40:50Z"
    (tmp_path / "sample_post.json").write_text(json.dumps(post), encoding="utf-8")
    return process_local_post(tmp_path, post, datetime(2026, 12, 31, 6, tzinfo=timezone.utc))


@pytest.mark.parametrize("caption,reason", [
    ("Clubbing with us! 19+ January 16, 2027. Networking and good vibes. Tickets available.", "possible_unwanted_content"),
    ("Support our slate in the SCSU election February 2, 2027. Sign up to volunteer.", "possible_unwanted_content"),
    ("Rally for change January 20, 2027. Join us at 2 PM.", "possible_unwanted_content"),
    ("Welcome Party January 15, 2027 at 6 PM, Student Centre. All ages, 19+ for drinks.", "possible_unwanted_content"),
    ("Congratulations to our winners! Our next case competition is February 6, 2027.", "mixed_retrospective_and_action"),
    ("Thank you to everyone who attended! Movie night #2 is January 22, 2027 at 6 PM.", "mixed_retrospective_and_action"),
    ("Save the date: Career Fair January 28, 2027, Meeting Place.", "details_may_follow"),
    ("Our general meeting is January 25, 2027 at 6 PM in IC 130. Come meet the club!", "meeting_access_unclear"),
    ("Looking for work in the new year? ALL JOB POSITIONS ARE AVAILABLE. Link in bio!", "missing_start_date"),
    ("We are looking for passionate students to join our design team. Link in bio.", "missing_start_date"),
    ("AI conference.\nBUILD | Sat, Feb 6 Are bigger models better?\nBREAK | Sun, Feb 7 Join the conversation on AI regulation.\n"
     "Register at the link in bio!", "earlier_date_in_caption"),
    ("DAY 1 | Feb 6 keynote\nDAY 2 | Feb 27 workshop\nHackathon. Register now.", "missing_start_date"),
    ("Apply by January 10, 2027 for your new student credit card. Link in bio.", "unfamiliar_activity"),
    ("DON'T MISS OUT!!! Sign up with link in bio", "missing_start_date"),
    ("EARLY BIRD TICKETS ARE LIVE!\nJoin us at our case competition.\nJanuary 15, 2027\nRegister now.", "title_names_no_activity"),
    ("Chess and chill January 21, 2027 at 5 PM in SL 210.", "unfamiliar_activity"),
])
def test_a_doubtful_post_waits_for_a_person(tmp_path, caption, reason):
    decision = _decide(tmp_path, caption)
    assert decision["decision"] == "needs_review" and reason in decision["reasons"]


@pytest.mark.parametrize("caption", [
    "Python Workshop January 20, 2027 at 5 PM in IC 220. Register now.",
    "Karaoke January 22, 2027 at 7 PM. Everyone welcome!",
])
def test_a_clear_post_is_not_held_back(tmp_path, caption):
    assert _decide(tmp_path, caption)["decision"] == "auto_candidate"


@pytest.mark.parametrize("caption", [
    "Our office is closed January 1, 2027 from 9 AM.", "Thank you to everyone who attended our workshop on December 3, 2026!",
    "Executive meeting January 20, 2027 in BV 340."])
def test_clearly_unrelated_posts_stay_out(tmp_path, caption):
    assert _decide(tmp_path, caption)["decision"] == "excluded"


def test_poster_text_can_raise_a_doubt():
    caption = "Kickoff party January 16, 2027. Tickets available."
    assert doubt_reasons(caption, caption) == []
    assert doubt_reasons(caption, caption + "\n19+ ONLY\nDJ ALL NIGHT") == ["possible_unwanted_content"]


@pytest.mark.parametrize("caption,expected", [
    ("BUILD / BREAK\n\nConferenceX 2027 is two days of AI talks, panels and workshops.\n\nDAY 1: BUILD | Sat, Feb 6 Are bigger models better?\n\n"
     "DAY 2: BREAK | Sun, Feb 7 Who decides when AI is safe? Join the conversation on AI regulation.\n\n"
     "Early bird tickets start at $25. Regular prices start Sun, Jan 10.\n\nGet yours at the link in bio!",
     {"title": "ConferenceX 2027", "start_date": "2027-02-06", "end_date": "2027-02-07"}),
    ("EARLY BIRD TICKETS ARE LIVE!\n\nJoin us at Da Vinci Competition 2027, a 36-hour hybrid case competition.\n\nJanuary 15-17, 2027\n\nRegister now.",
     {"title": "Da Vinci Competition 2027", "start_date": "2027-01-15", "end_date": "2027-01-17"}),
    ("Propellers, motors, wheels, wires, and a cardboard tube: put it all together and see your rover roll across the floor of the lab this winter term! "
     "Join WIS x LabQuest to build your own rover from scratch. No experience needed!\n\nTuesday, January 12 4:00 PM - 6:00 PM. Sign up from the link in the bio!",
     {"title": "Build your own rover from scratch", "start_date": "2027-01-12"}),
    ("UTMIST | First-Year ML Projects\nMentor-led ML projects for beginners\nApply by Jan 20, 2027!\nLink in linktree",
     {"kind": "ongoing_opportunity", "deadline_date": "2027-01-20", "activity_type_ids": ["recruitment"]}),
])
def test_names_and_dates_written_in_the_caption_need_no_person(tmp_path, caption, expected):
    assert _decide(tmp_path, caption)["decision"] == "auto_candidate"
    saved = json.loads((tmp_path / "drafts" / "sample_post.json").read_text(encoding="utf-8"))["opportunity"]
    assert {key: saved[key] for key in expected} == expected


def test_two_possible_names_are_never_chosen_between(tmp_path):
    draft = build_draft(_raw_post("Tickets are live!\nJoin us at Winter Gala.\nJoin us at Chess Tournament.\nJanuary 15, 2027. Register now."), tmp_path)
    assert draft["opportunity"]["title"] == "Tickets are live!"
