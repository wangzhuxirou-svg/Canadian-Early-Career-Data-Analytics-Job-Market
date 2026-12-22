"""Caption-first intent rules: stale poster calls to action cannot reopen a closed call."""

import re

CURRENT_ACTION = re.compile(
    r"\b(?:apply\s+(?:now|today|by|through|via|to join)|register\s+(?:now|today|here|through|via|by|for)|"
    r"(?:applications?|registration)\s+(?:(?:are|is)\s+)?(?:now\s+)?open|open for registration|"
    r"(?:interest form|waitlist) (?:is )?(?:now )?open(?:s)?|registration (?:link|closes)|sign[ -]?up\s+(?:now|here|through|via|in (?:our |the )?bio)|rsvp|we are hiring|we're hiring)\b", re.I)
RETROSPECTIVE = re.compile(
    r"\b(?:thank(?:s| you).{0,55}(?:applied|attended|joined)|(?:event |workshop )?recap|"
    r"was (?:a |an )?(?:success|amazing)|we had the hono[u]?r of hosting|"
    r"highlights from|throwback to|congratulations to|that.?s a wrap|applications? (?:have |are )?closed)\b", re.I)
TEASER = re.compile(r"\b(?:more details coming soon|details (?:coming|to follow)|stay tuned(?: for more)?|save the date|coming soon)\b", re.I)
PUBLIC_INVITATION = re.compile(r"\b(?:open to (?:everyone|all students|all undergraduates|all(?=\s*(?:[.!?]|$)))|everyone (?:is )?welcome|all students (?:are )?welcome|drop[ -]?ins? (?:are )?welcome|public meeting|open house)\b", re.I)
INTERNAL_MEETING = re.compile(r"\b(?:(?:annual|yearly)\s+)?general\s+meeting\b|\b(?:internal|executive|exec|committee|members?[ -]only|members?|developers?|club|team)\s+meeting\b", re.I)
DATED_FOLLOWUP = re.compile(
    r"\b(?:our|the) next (?:session|meeting|workshop|lecture)\b.{0,200}"
    r"\bdate\s*:\s*(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?"
    r"(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\.?\s+\d{1,2}\b",
    re.I | re.S,
)
DATED_EVENT_ANNOUNCEMENT = re.compile(
    r"\b(?:case competition|workshop|conference|hackathon|seminar)\b.{0,240}"
    r"\b(?:happening on|takes place on|will be held on)\s+"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d{2}\b",
    re.I,
)
DATED_SAVE_THE_DATE = re.compile(
    r"\bsave the date\s*:\s*(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|"
    r"sep\w*|oct\w*|nov\w*|dec\w*)\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?"
    r"\s+for\s+(?:our|the)\s+[^.!?\n]{1,80}\b(?:competition|workshop|conference|seminar)\b",
    re.I,
)


def exclusion_reason(caption: str | None) -> str | None:
    text = " ".join((caption or "").split())
    if not text:
        return None
    private_only = re.search(r"\bmembers?[ -]only\b|\bfor (?:existing|current) members\b", text, re.I)
    if INTERNAL_MEETING.search(text) and (private_only or not PUBLIC_INVITATION.search(text)):
        return "internal_club_meeting"
    action = CURRENT_ACTION.search(text) or DATED_FOLLOWUP.search(text)
    if RETROSPECTIVE.search(text) and not action:
        return "retrospective_or_closed_call"
    if TEASER.search(text) and not action and not (
        DATED_EVENT_ANNOUNCEMENT.search(text) or DATED_SAVE_THE_DATE.search(text)
    ):
        return "announcement_only"
    return None
