"""Offline Instagram post relevance rules shared by collection and review."""

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.opportunities.extract import EXCLUSION_TERMS, NAMED_INVITATION

LOCAL_ZONE = ZoneInfo("America/Toronto")
ACTION_TERMS = (
    "chance to apply", "submit your application", "submit an application", "apply to join",
    "abstract submissions are now open", "submit your abstract",
    "register", "registration", "sign up", "sign-up", "apply now", "apply today", "apply by",
    "apply through", "apply via", "applications open", "applications are open",
    "applications close", "applications closes", "application deadline",
    "applications are now open", "application required", "deadline to apply",
    "hiring", "we're recruiting", "we are recruiting", "recruiting now",
    "recruitment open", "volunteer",
    "volunteering", "join our team", "join the team", "become a",
    "join us for", "join us at", "come join us for", "rsvp",
    "reserve your spot", "save your spot", "tickets available",
    "sign-ups are now open", "sign-ups are open",
    "bring your questions", "applications are due", "submit abstracts", "submit your abstract", "book your appointment", "no booking required", "stop by every",
    "stop by our booth", "submission deadline", "call for student-created", "drop by our booth", "no registration required", "registration is not required", "interest form is now open", "waitlist opens", "tickets are live", "secure your spot", "join the international student centre", "join us to",
)
EVENT_TERMS = (
    "workshop", "exam review", "bootcamp", "competition", "hackathon", "datathon", "seminar",
    "talk", "panel", "lecture", "summit", "networking", "career", "conference",
    "general meeting", "sports day", "mentorship", "ambassador", "research",
    "volunteer", "event", "session", "program", "review seminar",
    "lab tour", "graduate school expo", "grad school expo", "game night",
    "information session", "industry spotlight", "industry exploration", "job shadowing",
    "academic advising", "career advising", "career circle", "connection clubs", "office hours", "student support",
    "scholarship", "professional connections", "poster presentations", "work term presentations", "pursuing further education", "resource roulette", "experience fair", "schools fair", "learning abroad fair", "learningabroadfair",
    "club tabling", "cultural fair", "music festival", "goodie bag", "study supplies", "review materials", "practice questions", "request a recording", "de-stressor", "destressor", "town hall", "reflection room", "day in the life", "keychain", "mix & mingle", "mix n’ mingle", "mix n' mingle", "campus group fair", "club fair", "student organization fair", "volunteer fair", "fundraiser", "donation drive", "launch party", "employer tabling", "webinar", "symposium", "repair café", "repair cafe", "shopping trip", "craft", "paint & sip", "social", "headshot", "photoshoot", "speaker", "devfest", "office tour", "q&a session", "interest form", "waitlist",
)
PROMOTION_TERMS = (
    "discount", "off at", "% off", "promo code", "special offer",
    "attendee deal", "exclusive deal",
)
MONTH_DAY_PATTERN = re.compile(
    r"\b(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<year>20\d{2}))?\b",
    re.IGNORECASE,
)
DAY_MONTH_PATTERN = re.compile(
    r"\b(?P<day>\d{1,2})(?:st|nd|rd|th)?[ \t]*"
    r"(?:\r?\n[ \t]*[^\r\n]*){1,2}\r?\n[ \t]*\b"
    r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\b(?:,?\s+(?P<year>20\d{2}))?",
    re.IGNORECASE,
)
UPCOMING_TERMS = (
    "is coming", "coming soon", "upcoming", "will be held", "will take place",
    "taking place", "is here", "is back", "back this", "returns", "this fall",
    "this winter", "this spring", "program begins", "starts soon", "coming to",
    "invite you to", "invites you to", "tomorrow", "today",
)
RETROSPECTIVE_TERMS = (
    *EXCLUSION_TERMS,
    "recap", "thank you to everyone who attended",
    "thank you to those who attended", "thanks to everyone who attended",
    "thank you to everyone who joined", "thank you to those who joined",
    "thanks to everyone who joined",
    "thank you to everyone who applied", "the event was a success",
    "was a success", "was an amazing", "we had the honour of hosting",
    "we had the honor of hosting", "memories from",
)
DATE_SIGNAL = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\.?\s+\d{1,2}(?:st|nd|rd|th)?\b|\b20\d{2}-\d{2}-\d{2}\b",
    re.IGNORECASE,
)


def _normalize_text(text: str) -> str:
    return " ".join(text.casefold().split())


def opportunity_relevance(caption: str | None, has_image: bool) -> str:
    """Return collect, exclude, or inspect_image without guessing missing text."""
    normalized = _normalize_text(caption or "")
    from src.opportunities.content import DATED_FOLLOWUP, JOB_OPENING, NEXT_DATE, OTHER_ACTIVITY, REAL_ACTIVITY, SOCIAL_EVENT, exclusion_reason, has_time_and_place
    if exclusion_reason(caption):
        return "exclude"
    has_action = bool(DATED_FOLLOWUP.search(caption or "") or any(term in normalized for term in ACTION_TERMS)
                      or JOB_OPENING.search(normalized))
    if normalized and any(term in normalized for term in RETROSPECTIVE_TERMS) and not has_action and not NEXT_DATE.search(normalized):
        return "exclude"
    if normalized and any(term in normalized for term in PROMOTION_TERMS) and not has_action and not (
            SOCIAL_EVENT.search(normalized) or REAL_ACTIVITY.search(normalized)):
        return "exclude"
    if re.search(r"\b(?:come to|visit|stop by|drop by) (?:the|our) [^.!?]{0,45}\bbooth\b", normalized):
        return "inspect_image" if has_image else "collect"
    if re.search(r"\b(?:review materials|practice questions|recordings?)\b", normalized) and re.search(r"\b(?:available|access|request|download)\b", normalized) and re.search(r"\b(?:discord|link in (?:our |the )?bio)\b", normalized):
        return "collect"
    if has_action or ("link in bio" in normalized and DATE_SIGNAL.search(normalized)
                      and NAMED_INVITATION.search(caption or "")):
        return "collect"
    has_event_signal = any(term in normalized for term in EVENT_TERMS) or bool(SOCIAL_EVENT.search(normalized) or OTHER_ACTIVITY.search(normalized) or has_time_and_place(caption))
    has_upcoming_signal = (
        any(term in normalized for term in UPCOMING_TERMS)
        or DATE_SIGNAL.search(normalized) is not None or re.search(r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\s+20\d{2}\b", normalized) is not None
    )
    if has_event_signal and (has_upcoming_signal or has_image and re.search(r"\b(?:date|when)\s*:", normalized) and re.search(r"\b(?:time|location|venue|where)\s*:", normalized)):
        return "inspect_image" if has_image else "collect"
    if has_image and (
        not normalized or has_upcoming_signal or NAMED_INVITATION.search(caption or "")
        or ("link in bio" in normalized and re.search(r"\b(?:clubs?|programme?s?|sessions?)\b", normalized))
    ):
        return "inspect_image"
    return "exclude"


def _draft_is_expired(
    draft: dict,
    today: date | None = None,
    source_text: str | None = None,
) -> bool:
    opportunity = draft.get("opportunity", {})
    current_date = today or datetime.now(LOCAL_ZONE).date()
    for field in ("start_date", "deadline_date"):
        date_text = opportunity.get(field)
        if not date_text:
            continue
        try:
            event_date = date.fromisoformat(date_text)
        except ValueError:
            continue
        if event_date < current_date:
            return True

    description = source_text or opportunity.get("description") or ""
    normalized = _normalize_text(description)
    month_names = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    candidates = []
    date_matches = [
        (match, match.group("day"), match.group("month"), match.group("year"), False)
        for match in MONTH_DAY_PATTERN.finditer(normalized)
    ]
    date_matches.extend(
        (match, match.group("day"), match.group("month"), match.group("year"), True)
        for match in DAY_MONTH_PATTERN.finditer(description)
    )
    for match, day_text, month_text, year_text, reversed_order in date_matches:
        month = month_names[month_text[:3].casefold()]
        year = int(year_text or current_date.year)
        try:
            candidate = date(year, month, int(day_text))
        except ValueError:
            continue
        if reversed_order:
            before = ""
            surrounding = match.group(0).casefold()
        else:
            before = normalized[max(0, match.start() - 70):match.start()]
            surrounding = normalized[match.start():match.end()]
        is_deadline = any(
            marker in before or marker in surrounding
            for marker in (
                "deadline", "due date", "apply by", "application closes",
                "registration closes", "closes on", " by ",
            )
        )
        candidates.append((candidate, is_deadline))
        if is_deadline and candidate < current_date:
            return True
    if candidates and all(candidate < current_date for candidate, _ in candidates):
        return True
    return False
