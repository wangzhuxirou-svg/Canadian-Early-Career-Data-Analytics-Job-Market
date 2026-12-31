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

# Social activities open to students: accepted for every account, like career events.
SOCIAL_EVENT = re.compile(
    r"(?<!third[- ])(?<!political )\bpart(?:y|ies)\b(?! (?:leader|member|platform))|\bfield trip\b|"
    r"\b(?:ski|road|day|camping|hiking|bus|group|weekend|beach|montr[eé]al|ottawa|niagara|toronto|blue mountain) trip\b|\btrip to\b|"
    r"\b(?:movie|trivia|karaoke|games?|board games?|skate|skating|bowling|paint) night\b|\b(?:ice |roller )?skating\b|\bkaraoke\b|\bboard games?\b|\bescape room\b|"
    r"\b(?:semi-?|winter |spring |fall )formal\b|\bbanquet\b|\bcelebrations?\b|\bfestival\b|\b(?:film|movie|documentary) screening\b|"
    r"\bbake sale\b|\bspeed[ -]?friending\b|\btournament\b|\bintramurals?\b|\bpotluck\b|\bgala\b|\bpicnic\b|"
    r"\bfree (?:breakfast|lunch|dinner|food|pizza|coffee|snacks|donuts|hot chocolate|pancakes)\b|\bcare packages?\b|\bstudy supplies\b|"
    r"\b(?:food|snack|supply|supplies|swag|merch|hoodie|sweater|textbook) giveaway\b", re.I)
# A post about one of these goes to review whatever else it mentions. Leaving a post out is
# silent, while a post let in by mistake is still seen by the reviewer, so doubt means "let in".
REAL_ACTIVITY = re.compile(
    r"\b(?:workshops?|conferences?|competitions?|hackathons?|datathons?|bootcamps?|seminars?|panels?|webinars?|symposium|"
    r"lectures?|talks?|networking|career|information session|info session|speakers?|hiring|volunteers?|game night|"
    r"trivia night|movie night|tournament|fair|gala|study session|general meeting|agm|debate|nominations?|run for|"
    r"pitch|scholarships?|bursar(?:y|ies)|apply|applications?|ambassadors?|recruiting|recruitment|charity|clinic|screening)\b", re.I)
PRIZE_DRAW = re.compile(r"\b(?:giveaway|raffle|prize draw|win (?:a|an|one of|free|\$))", re.I)
DRAW_ENTRY = re.compile(
    r"\b(?:tag (?:a|\d|one|two|three|your|some)\b|like (?:this|our|the) (?:post|page)|follow (?:us|our|@|both)|"
    r"comment (?:below|your|with|a )|(?:share|repost) (?:this|to) )", re.I)
NIGHTLIFE = re.compile(
    r"\bnight ?clubs?\b|\bclubbing\b|\b(?:pub|bar) (?:crawl|hop(?:ping)?|night|takeover)\b|\bbottle service\b", re.I)
ALL_AGES = re.compile(r"\ball[ -]ages\b", re.I)
ADULT_ONLY = re.compile(r"(?<!\d)19\s?\+|\b19 and (?:over|older)\b", re.I)
ADULT_PARTY = re.compile(r"\bpart(?:y|ies)\b|\bdj\b|\bdrinks?\b|\brave\b|\bbar\b", re.I)
CAMPAIGN = re.compile(
    r"\bvote (?:for\b(?!\s+(?:your|the) (?:favou?rite|best))|yes\b|no\b).{0,200}\b(?:president|candidates?|slate|elections?|referendum|director|voting)\b|"
    r"\b(?:our|support the) slate\b|\bsign (?:the|our|this) (?:petition|open letter)\b|\b(?:rally|protest|walkout) (?:against|to stop|to demand)\b|"
    r"\bjoin (?:us|the) [^.!?]{0,30}\b(?:protest|walkout)\b", re.I)
TOKEN_PROMOTION = re.compile(
    r"\bairdrops?\b|\btoken (?:launch(?:es)?|sale|presale)\b|\bpresale\b.{0,60}\btokens?\b|"
    r"\bbuy (?:our|the) (?:tokens?|coins?)\b|\b(?:trading|crypto|forex) signals?\b|\bmint (?:our|your|an?) nfts?\b", re.I)
SHOP_DISCOUNT = re.compile(r"\b(?:promo|discount) code\b|\d\s?% off\b|\$\d+ off\b", re.I)
TICKETED = re.compile(r"\btickets?\b|\bevents?\b", re.I)

GREETING = re.compile(r"^\W*(?:happy|merry|wishing (?:you|everyone)|warm wishes)\b", re.I)
EVENT_DETAIL = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s?[ap]\.?m\b|\b(?:join|register|sign[ -]?up|rsvp|tickets?|location|where|room|our (?:first|next)|night|drop[ -]?in|come (?:by|to|celebrate))\b", re.I)
OTHER_ACTIVITY = re.compile(
    r"\bAGM\b|\bcoffee chats?\b|\bfireside chats?\b|\b(?:info|study|pitch|open mic) night\b|\bopen mic\b|\bmeet (?:and|&|n) greet\b|"
    r"\bmock interviews?\b|\bsite visit\b|\btutoring\b|\bclinic\b|\byoga\b|\bhike\b", re.I)
MONTH_DATE = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
              r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{1,2}(?:st|nd|rd|th)?\b")
HAS_DATE = re.compile(rf"\b{MONTH_DATE}", re.I)
CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s?[ap]\.?m\b", re.I)
ROOM = re.compile(r"\b(?:AA|AC|BV|EV|HL|HW|IA|IC|MW|SL|SW|SY)[ -]?\d{3,4}\b")
CLOSURE = re.compile(r"\b(?:closed|closures?|holiday hours|reduced hours)\b", re.I)
# "Thank you for coming! Our next session is January 20" looks back and forward at once.
NEXT_DATE = re.compile(rf"(?:\b(?:next|upcoming|but|join us)\b|#\d)[^!?]{{0,120}}\b{MONTH_DATE}", re.I)
SOFT_INVITATION = re.compile(
    r"\bnew members (?:are )?welcome\b|\bbring (?:a|your) friends?\b|\bcome (?:meet|join|out|by)\b|\bcurious\b|\bnot a member\b", re.I)
# Job posts often name no date and say neither "hiring" nor "apply"; their details are on later slides.
JOB_OPENING = re.compile(
    r"\b(?:job|work[ -]study|co-?op|internship|student|part[ -]time|paid|volunteer|open|available) (?:positions?|openings?|postings?|roles?)\b|"
    r"\b(?:positions?|roles?) (?:are |is )?(?:now )?(?:available|open)\b|\bjob opportunit(?:y|ies)\b|\bnow hiring\b|"
    r"\blooking for (?:[\w-]+ ){0,3}(?:students?|people|members|volunteers|interns?|assistants?|tutors?|mentors?|leaders) (?:to|who)\b", re.I)
POLITICAL_HINT = re.compile(r"\brall(?:y|ies)\b|\bprotests?\b|\bslate\b|\bvote for\b|\bcampaign(?:ing)? for\b", re.I)


def has_time_and_place(text: str | None) -> bool:
    """A date with a clock time or a campus room is an activity, even under a name no rule knows."""
    text = text or ""
    return bool(HAS_DATE.search(text) and (CLOCK.search(text) or ROOM.search(text)) and not CLOSURE.search(text))


def doubt_reasons(caption: str | None, all_text: str) -> list[str]:
    """Why a person must look at a post that no rule leaves out. Poster text counts here."""
    caption, text = (" ".join((value or "").split()) for value in (caption, all_text))
    reasons = []
    if (NIGHTLIFE.search(text) or ADULT_ONLY.search(text) and ADULT_PARTY.search(text)
            or CAMPAIGN.search(text) or POLITICAL_HINT.search(text) or TOKEN_PROMOTION.search(text)):
        reasons.append("possible_unwanted_content")
    if not CURRENT_ACTION.search(caption):
        if RETROSPECTIVE.search(caption):
            reasons.append("mixed_retrospective_and_action")
        if TEASER.search(caption):
            reasons.append("details_may_follow")
    if INTERNAL_MEETING.search(caption) and not PUBLIC_INVITATION.search(caption):
        reasons.append("meeting_access_unclear")
    return reasons


def _unwanted_content(text: str) -> str | None:
    """Content the site does not list, whichever account posts it and however it invites people."""
    if REAL_ACTIVITY.search(text):
        return None
    if GREETING.search(text) and not EVENT_DETAIL.search(text):
        return "greeting"
    if not ALL_AGES.search(text) and (
            NIGHTLIFE.search(text) or ADULT_ONLY.search(text) and ADULT_PARTY.search(text)):
        return "nightlife_event"
    if CAMPAIGN.search(text):
        return "campaign_content"
    if TOKEN_PROMOTION.search(text):
        return "token_promotion"
    if SHOP_DISCOUNT.search(text) and not TICKETED.search(text):
        return "discount_promotion"
    if PRIZE_DRAW.search(text) and DRAW_ENTRY.search(text) and not SOCIAL_EVENT.search(text):
        return "prize_draw"
    return None


def exclusion_reason(caption: str | None) -> str | None:
    text = " ".join((caption or "").split())
    if not text:
        return None
    private_only = re.search(r"\bmembers?[ -]only\b|\bfor (?:existing|current) members\b", text, re.I)
    if INTERNAL_MEETING.search(text) and (
            private_only or not (PUBLIC_INVITATION.search(text) or SOFT_INVITATION.search(text) and HAS_DATE.search(text))):
        return "internal_club_meeting"
    unwanted = _unwanted_content(text)
    if unwanted:
        return unwanted
    action = CURRENT_ACTION.search(text) or DATED_FOLLOWUP.search(text)
    if RETROSPECTIVE.search(text) and not action and not NEXT_DATE.search(text):
        return "retrospective_or_closed_call"
    if TEASER.search(text) and not action and not (
        DATED_EVENT_ANNOUNCEMENT.search(text) or DATED_SAVE_THE_DATE.search(text)
        or HAS_DATE.search(text) and (REAL_ACTIVITY.search(text) or SOCIAL_EVENT.search(text) or has_time_and_place(text))
    ):
        return "announcement_only"
    return None
