"""Conservative, evidence-preserving opportunity draft generation."""

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from config.settings import ORDINARY_TOOL_WORDS, SOFT_SKILL_KEYWORDS, TECHNICAL_SKILLS_KEYWORDS
from src.opportunities.content import DATED_FOLLOWUP, HAS_DATE, JOB_OPENING, NEXT_DATE, OTHER_ACTIVITY, SOCIAL_EVENT, exclusion_reason, has_time_and_place
from src.opportunities.ocr_quality import normalize_date_spacing
from src.opportunities.temporal import clock_range, deadline_clock, relative_deadline

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "opportunities"


ACTIVITY_RULES = {
    "workshop": ("workshop", "intro to", "introduction to", "policy simulation", "build your own", "bootcamp", "training session", "study session", "review seminar", "exam review", "review session", "review materials", "practice questions"),
    "competition": ("invitationals", "innovators’ den", "innovators' den", "innovators den", "innovator’s den", "case comp", "ace delegate", "yes challenge", "competition", "hackathon", "case competition", "datathon"),
    "talk": ("talk", "panel", "lecture", "guest speaker", "colloquium", "webinar", "symposium", "conference", "poster presentation", "tech summit", "hear directly from", "share their experiences", "co-op & courses 101", "q&a session", "lightning talk", "research seminar", "guest seminar"),
    "networking": ("networking", "networking night", "mix & mingle", "mix n’ mingle", "mix n' mingle", "mixer", "professional connections", "industry spotlight", "in the field", "career expo", "career fair", "meet recruiters", "commute together", "commute with us", "meet professionals", "career sprint", "specialist summit", "interact with real professionals", "big sisters", "mentorship program"),
    "social": ("social", "social night", "music festival", "de-stressor", "destressor", "reflection room", "keychain", "launch party", "fundraiser", "donation drive", "welcome back", "shopping", "winter welcome", "welcome week", "connection club", "make new friends", "tabletop games", "murder mystery", "stressless week", "christmas edition", "guided walk", "glass mosaic", "care package", "exam treat", "goodie bag", "white elephant", "tea time", "paws for a break", "therapy dogs", "stress less", "open house", "craft", "paint & sip", "happy hour", "sports day", "game night", "repair café", "repair cafe"),
    "recruitment": ("recruitment open", "applications open", "join our team", "hiring", "chance to apply", "applications are now open", "applications are open", "extended our application", "submit your application", "fellowship", "student exchange", "associate applications", "brand ambassador"),
    "volunteering": ("volunteer", "volunteering", "holiday drive", "wrap it forward"),
    "research": ("research opportunity", "research assistant", "research position", "research spotlight", "research lab", "lab tour"),
    "other": ("general meeting", "town hall", "learning abroad", "study abroad", "annual general meeting", "yearly general meeting", "information session", "academic advising", "career advising", "office hours", "job shadowing", "career circle", "career exploration", "student support", "study skills support", "pursuing further education", "experience fair", "grad school expo", "graduate school expo", "resource roulette", "boost your major", "drop-in", "drop in", "schools fair", "learning abroad fair", "learningabroadfair", "campus group fair", "club fair", "student organization fair", "volunteer fair", "club tabling", "cultural fair", "employer tabling", "peer mentorship", "professional photoshoot", "headshot", "office tour", "hq tour", "interest form", "waitlist"),
}
TOPIC_RULES = {
    "data_ai": (
        "data science", "data analytics", "machine learning",
        "artificial intelligence", " ai ", " ml ",
    ),
    "software": ("software", "programming", "coding", "computer science", "hackathon", "hack the valley"),
    "finance": ("finance", "financial", "investment", "accounting"),
    "business": ("business", "entrepreneur", "consulting"),
    "arts_culture": ("arts", "culture", "creative", "design"),
    "community": ("community",),
}
SKILL_CATALOG = {**TECHNICAL_SKILLS_KEYWORDS, **SOFT_SKILL_KEYWORDS}
DATE_PATTERN = re.compile(
    r"\b(?:"
    r"(?P<month>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?[,]?\s+(?P<year>20\d{2})"
    r"|(?P<iso_year>20\d{2})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})"
    r")\b",
    re.IGNORECASE,
)
SHORT_DATE_PATTERN = re.compile(
    r"\b(?P<month>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b(?![:.]\d{2})", re.I
)
URL_PATTERN = re.compile(r"(?:https?://|(?<![\w@./])uoft\.me/)[^\s<>\"')\]]+", re.IGNORECASE)
REGISTRATION_REQUEST_PATTERN = re.compile(
    r"\b(?:register now|register here|registration is open|sign up|apply now|"
    r"applications are open|submit (?:an? )?application|apply by)\b",
    re.IGNORECASE,
)
DEADLINE_LABELS = ("deadline", "due date", "apply by", "applications close", "application closes",
                   "registration closes", "registration close", "registrations close", "register by", "applications will close",
                   "applications close on", "applications closing", "closes on",
                   "registration extended", "registration is extended", "applications extended", "applications are due", "application is due", "submission deadline", "rsvp by", "accepting applications until", "applications accepted until")
LOCATION_PATTERN = re.compile(
    r"(?:(?:location|venue|address|where)\s*:\s*|📍\s*(?:(?:location|venue|address|where)\s*:\s*)?)([^\n\r]+)", re.IGNORECASE
)
TITLE_PREFIXES = ("title:", "event:", "workshop:", "opportunity:")
OPPORTUNITY_TERMS = (
    "workshop", "bootcamp", "competition", "hackathon", "datathon", "study session", "review seminar",
    "register", "registration", "apply", "application", "volunteer", "hiring", "join us",
    "research opportunity", "abstract submissions", "submit your abstract", "join us", "join our team", "event",
    "general meeting", "annual general meeting", "yearly general meeting", "colloquium",
    "review session", "exam review", "networking", "research panel", "student panel", "sign up", "sign-up",
    "lab tour", "graduate school expo", "grad school expo", "game night", "rsvp", "bring your questions",
    "information session", "industry spotlight", "industry exploration", "career exploration",
    "job shadowing", "academic advising", "career advising", "career circle", "connection clubs", "office hours",
    "student support", "study skills support", "career support", "scholarship", "professional connections",
    "poster presentations", "work term presentations", "pursuing further education", "networking opportunity", "in the field", "resource roulette", "experience fair", "schools fair", "learning abroad fair", "learningabroadfair",
    "employer tabling", "webinar", "symposium", "peer mentorship", "repair café", "repair cafe",
    "campus group fair", "club fair", "student organization fair", "volunteer fair", "fundraiser", "donation drive", "launch party", "stop by our booth", "club tabling", "cultural fair", "music festival", "goodie bag", "study supplies", "review materials", "practice questions", "request a recording", "submission deadline", "call for student-created", "de-stressor", "destressor", "town hall", "reflection room", "day in the life", "keychain", "mix & mingle", "mix n’ mingle", "mix n' mingle", "shopping trip", "student connection", "craft", "paint & sip", "chopped up", "kickoff seminars", "professional photoshoot", "headshot", "interest form", "waitlist", "speaker", "devfest", "office tour", "hq tour", "q&a session", "sports day", "social", "career pathways",
)
MEETING_TITLE_PATTERN = re.compile(
    r"\b(?:(?:yearly|annual)\s+)?general\s+meeting\b|\b(?:EDI\s+)?Town\s+Hall(?:\s+meeting)?\b",
    re.IGNORECASE,
)
NAMED_INVITATION = re.compile(r"\bjoin [^\n!?]{1,55}? for (?P<title>[^\n!?]{3,90})(?=[!?\n]|$)", re.I)
EXCLUSION_TERMS = (
    "thank you for joining", "thanks for joining", "event recap",
    "highlights from", "congratulations to", "throwback to",
)
RULE_VERSION = "opportunity_draft_rules_v4"


# "Social Sciences" is a field and "social media" a channel; neither is a social event.
# "Talk to us" and "small talk" are not talks either.
NOT_AN_ACTIVITY = re.compile(
    r"\bsocial (?:scien\w+|media|work\w*|impact|justice|entrepreneur\w*)\b"
    r"|\b(?:small talk|(?<!a )(?<!the )talk (?:to|with)|(?:to|we|us|let['’]?s|can) talk|talking)\b", re.I)
# A call for new team members lists its departments ("Finance", "Events", "Workshops"), not its activities.
TEAM_RECRUITMENT = re.compile(
    r"\b(?:is|are|we['’]?re|now) hiring\b|\bhiring (?:associates|directors?|executives?)\b|\bjoin our team\b"
    r"|\bbrand ambassadors?\b|\bapplications? for (?:a few of )?our [^\n.!?]{0,30}\broles?\b", re.I)


def _activity_values(parts: list[dict]) -> dict:
    values = _classified_values(
        [{**part, "text": NOT_AN_ACTIVITY.sub(" ", part["text"])} for part in parts], ACTIVITY_RULES)
    caption = "\n".join(part["text"] for part in parts if part["source_part"] == "caption")
    if "recruitment" in values and TEAM_RECRUITMENT.search(caption):
        return {"recruitment": values["recruitment"]}
    # "Free food" at a workshop does not make it a social event; a party on its own is one.
    if not values:
        return (_classified_values(parts, {"recruitment": ()}, lambda text, _: JOB_OPENING.search(text) is not None)
                or _classified_values(parts, {"social": ()}, lambda text, _: SOCIAL_EVENT.search(text) is not None)
                or _classified_values(parts, {"other": ()}, lambda text, _: OTHER_ACTIVITY.search(text) is not None))
    return values


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    lowered = f" {' '.join(text.casefold().split())} "
    return any(term in lowered for term in terms)


NAMELESS_TITLE = re.compile(
    r"^\W*(?:(?:early bird|regular|last|final|our)\s+)?(?:tickets?|registrations?|applications?|sign[ -]?ups?)\b.{0,30}\b(?:live|open|available|closing)\W*$|"
    r"^\W*(?:don['’]?t miss|last chance|final call|reminder|save the date)\b.{0,20}$|^\W*apply (?:by|now|today)\b", re.I)
EVENT_NAME = (r"(?:[A-Z][\w’'&-]*[ \t]+){1,5}(?:Competition|Conference|Workshop|Hackathon|Summit|Symposium|Gala|Night|Fair|Panel|"
              r"Social|Party|Challenge|Festival|Tournament|Bootcamp|Seminar)(?:[ \t]+20\d{2})?\b")
INTRODUCED_NAME = re.compile(rf"\b(?:[Ii]ntroducing|[Jj]oin us (?:at|for)|[Ww]elcome to)[ \t]+(?:(?:the|our|an?)[ \t]+)?(?P<name>{EVENT_NAME})")
NOT_A_NAME = re.compile(r"\b(?:term|semester|year|class|season|enrolment|enrollment)\b|^(?:happy|new|fall|winter|spring|summer|january|february|march|april|may|june|july|august|september|october|november|december|\s)+20\d{2}$", re.I)
# What a call with only a deadline must offer before it counts as recruitment.
CALL_SUBJECT = re.compile(
    r"\b(?:projects?|program(?:me)?s?|teams?|mentor\w*|mentees?|cohorts?|intern\w*|fellow\w*|research|roles?|positions?|scholarships?|bursar(?:y|ies)|"
    r"awards?|grants?|ambassadors?|volunteers?|executives?|committee|co-?op)\b", re.I)
YEARLY_NAME = re.compile(r"\b(?P<name>(?:[A-Z][\w’'&-]*[ \t]+){1,5}20\d{2}) is (?:back|here|coming|an?|the|our|one|two|three)\b")
JOIN_TO_DO = re.compile(r"\bJoin [A-Z][\w’'& -]{1,50}? to (?P<name>(?:build|make|create|design|learn|explore|meet|paint|code|program) [^.!?\n]{5,80})(?=[.!?\n])")


def _named_in_caption(caption: str) -> str | None:
    """The activity's own name, only when the caption states exactly one."""
    for pattern in (INTRODUCED_NAME, YEARLY_NAME, JOIN_TO_DO):
        names = {" ".join(match["name"].casefold().split()): match["name"] for match in pattern.finditer(caption)
                 if not NOT_A_NAME.search(match["name"])}
        if len(names) == 1:
            return next(iter(names.values())).strip()
        if names:
            return None
    return None


ACTIVITY_NOUN = re.compile(
    r"\b(?:workshops?|bootcamp|summit|conference|panel|competition|hackathon|datathon|seminar|symposium|webinar|lecture|talk|fair|expo|gala|"
    r"night|social|party|mixer|trip|tour|festival|tournament|showcase|exhibition|challenge|celebration|formal|banquet|meeting|agm|"
    r"(?:info|information|study|training|networking) session|(?:coffee|fireside) chat|clinic|screening|mentorship|kickoff|orientation)\b", re.I)
NOT_A_HEADING = re.compile(
    r"\d{1,2}\s?[ap]\.?m\b|https?:|www\.|\.com\b|@|\b(?:register|sign[ -]?up|rsvp|deadline|tickets?|join|location|room|where|when|date|time|"
    r"follow|scan|free|sponsor\w*|presented|hosted|our|your|this|we)\b", re.I)


def _clearly_read(line: str, boxes: list[dict]) -> bool:
    """Every word of a poster line was read with high confidence wherever it appears."""
    scores = {}
    for box in boxes:
        for word in re.findall(r"\w+", box["text"].casefold()):
            scores[word] = min(scores.get(word, 1.0), box["confidence"])
    return all(scores.get(word, 0) >= 0.9 for word in re.findall(r"\w+", line.casefold()))


def _poster_heading(parts: list[dict]) -> tuple[str, dict] | None:
    """The activity named on the poster, only when the poster names exactly one."""
    found = {}
    for part in parts:
        if part["source_part"] != "image_ocr":
            continue
        for line in part["text"].splitlines():
            line = line.strip(" \t|•*-–—:!")
            if (ACTIVITY_NOUN.search(line) and 2 <= len(line.split()) <= 8 and len(line) <= 70
                    and not NOT_A_HEADING.search(line) and not HAS_DATE.search(line)):
                found.setdefault(" ".join(line.casefold().split()), (line, part))
    if len(found) != 1:
        return None
    line, part = next(iter(found.values()))
    return (line, part) if _clearly_read(line, part.get("boxes", [])) else None


NUMBERED_DAY = re.compile(r"^\W*day\s*(\d)\b", re.I)


def _numbered_days(parts: list[dict], posted_at: str | None):
    """First and last day of "DAY 1 ... Feb 6 / DAY 2 ... Feb 7"; None unless every day is clear and in order."""
    part = next((part for part in parts if part["source_part"] == "caption"), None)
    if not part:
        return None
    days = []
    for line in part["text"].splitlines():
        number = NUMBERED_DAY.match(line)
        if not number:
            continue
        dates = _date_candidates([{**part, "text": line}], "start", (), posted_at)
        if len(dates) != 1 or int(number[1]) != len(days) + 1:
            return None
        days.append((dates[0][0], part, line.strip(), dates[0][3]))
    if len(days) < 2:
        return None
    values = [datetime.fromisoformat(day[0]) for day in days]
    if any(not 0 < (after - before).days <= 7 for before, after in zip(values, values[1:])):
        return None
    return days


def _names_opportunity(text: str) -> bool:
    from src.opportunities.scan import ACTION_TERMS, EVENT_TERMS
    # Whatever the collector keeps must not be dropped here unseen.
    return (_contains_any(text, (*OPPORTUNITY_TERMS, *ACTION_TERMS, "seminar", "conference", "lecture", "panel"))
            or HAS_DATE.search(text) is not None and _contains_any(text, EVENT_TERMS)
            or bool(JOB_OPENING.search(text) or SOCIAL_EVENT.search(text) or OTHER_ACTIVITY.search(text) or has_time_and_place(text)))


def _contains_word(text: str, terms: tuple[str, ...]) -> bool:
    """Match whole words, so that "digital" is not Git and "designed" is not design."""
    lowered = " ".join(text.casefold().split())
    return any(re.search(rf"(?<!\w){re.escape(term.strip())}(?:s|ship|ial)?(?!\w)", lowered) for term in terms)


_OCR_FILES: dict[str, tuple[int, int, dict]] = {}


def _ocr_results(ocr_dir: Path, image_hash: str) -> list[dict]:
    """Return the saved results of one image, reading each result file once until it changes."""
    results = []
    if not ocr_dir.is_dir():
        return results
    for entry in os.scandir(ocr_dir):
        if not entry.name.endswith(".json"):
            continue
        state = entry.stat()
        saved = _OCR_FILES.get(entry.path)
        if saved is None or saved[:2] != (state.st_mtime_ns, state.st_size):
            result = json.loads(Path(entry.path).read_text(encoding="utf-8"))
            saved = _OCR_FILES[entry.path] = (state.st_mtime_ns, state.st_size, result)
        if saved[2].get("image_hash") == image_hash:
            results.append(saved[2])
    return results


def _source_parts(raw_post: dict, ocr_dir: Path) -> list[dict]:
    parts = []
    caption = raw_post.get("caption_raw")
    if raw_post.get("caption_status") == "available" and isinstance(caption, str):
        parts.append({"source_part": "caption", "media_position": None, "text": caption})

    for media in raw_post.get("media", []):
        if media.get("type") not in {"image", "video"} or media.get("download_status") != "downloaded":
            continue
        image_hash = media.get("sha256")
        if not image_hash:
            continue
        results = _ocr_results(ocr_dir, image_hash)
        if not results:
            continue
        result = max(results, key=lambda item: item.get("processed_at", ""))
        if media.get("type") == "video":
            seen = set()
            for frame in result.get("frames", []):
                text = frame.get("text")
                if frame.get("status") == "success" and text and text not in seen:
                    seen.add(text)
                    parts.append({"source_part": "video_ocr", "media_position": media["position"], "text": text})
        elif result.get("status") == "success" and result.get("text"):
            parts.append({
                "source_part": "image_ocr",
                "media_position": media["position"],
                "text": result["text"],
                "qr_urls": result.get("qr_urls", []),
                "boxes": result.get("boxes", []),
            })
        elif result.get("status") == "low_confidence" and result.get("verified_critical_text"):
            parts.append({"source_part": "image_ocr", "media_position": media["position"],
                          "text": result["verified_critical_text"]})
        if media.get("type") == "image" and result.get("status") != "success" and result.get("qr_urls"):
            parts.append({"source_part": "image_ocr", "media_position": media["position"], "text": "", "qr_urls": result["qr_urls"]})
        if media.get("type") == "video":
            urls = sorted({url for frame in result.get("frames", []) for url in frame.get("qr_urls", [])})
            if urls:
                parts.append({"source_part": "video_ocr", "media_position": media["position"], "text": "", "qr_urls": urls})
    return parts


def _evidence(
    parts: list[dict],
    matcher,
    field: str,
    candidate_value,
    rule_id: str,
) -> list[dict]:
    evidence = []
    for part in parts:
        for line in part["text"].splitlines():
            if matcher(line):
                text = line.strip()
                if text:
                    evidence.append({
                        "field": field,
                        "candidate_value": candidate_value,
                        "evidence_text": text,
                        "source_part": part["source_part"],
                        "media_position": part["media_position"],
                        "rule_id": rule_id,
                    })
    return evidence


def _date_candidates(parts: list[dict], field_name: str, labels: tuple[str, ...], posted_at: str | None = None):
    candidates = []
    relative_starts = []
    for part in parts:
        date_text = part["text"]
        if part["source_part"] in {"image_ocr", "video_ocr"}:
            date_text = normalize_date_spacing(date_text)
            date_text = re.sub(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*\n\s*(\d{1,2})\b", r"\1 \2", date_text, flags=re.I)
        lines = date_text.splitlines()
        for index, line in enumerate(lines):
            lowered = line.casefold()
            context = " ".join(lines[max(0, index - 2):index + 1]).casefold() if part["source_part"] in {"image_ocr", "video_ocr"} else lowered
            standalone_by = bool(re.search(r"^\W*by\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|20\d{2})", lowered, re.I))
            price_window = bool(re.search(r"\bearly[ -]bird\b|\bdiscount(?:ed)? price\b", lowered)) and not re.search(r"\b(?:final|regular|standard) (?:registration|application) deadline\b", lowered)
            if price_window:
                continue
            deadline_line = standalone_by or any(marker in lowered for marker in DEADLINE_LABELS) or bool(re.search(
                r"\b(?:apply|register|registration|sign[ -]?up|applications?|rsvp|submissions?)\b.*\b(?:by|before|until|clos\w*|deadline)\b", lowered
            )) or bool(re.search(r"\b(?:registration|applications?)\s+closes?\b|\baccepting applications\b.{0,60}\buntil\b", context)) or bool(re.search(r"\b\d+ days? left\b.*(?:sign[ -]?up|apply|register)", lowered))
            if field_name == "start" and deadline_line:
                continue
            if field_name != "start" and not deadline_line:
                continue
            if field_name == "deadline" and posted_at and not SHORT_DATE_PATTERN.search(line) and not DATE_PATTERN.search(line):
                relative = relative_deadline(line, posted_at)
                if relative:
                    candidates.append((relative, part, line.strip(), "relative_to_posted_at"))
            if (field_name == "start" and posted_at and part["source_part"] == "caption"
                    and not (SHORT_DATE_PATTERN.search(line) or DATE_PATTERN.search(line))
                    and (re.search(r"\b(?:join us|takes place|happening|starts?|held|hosting|scheduled|presentations? (?:are|is))\b", line, re.I) or re.match(r"^\W*(?:today|tomorrow|(?:date|when)\s*:)", line, re.I))):
                relative = relative_deadline(line, posted_at) if re.search(r"\b(?:today|tomorrow)\b", line, re.I) else None
                weekday = re.search(r"\bthis (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", line, re.I)
                if relative is None and weekday:
                    anchor = datetime.fromisoformat(posted_at.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Toronto")).date()
                    day = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday").index(weekday[1].lower())
                    relative = (anchor + timedelta(days=(day - anchor.weekday()) % 7)).isoformat()
                if relative:
                    relative_starts.append((relative, part, line.strip(), "relative_to_posted_at"))
            # Numeric day before month, with an explicit year, is common on conference posters.
            for reverse in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan\w*|Feb\w*|Mar\w*|Apr\w*|May|Jun\w*|Jul\w*|Aug\w*|Sep\w*|Oct\w*|Nov\w*|Dec\w*)[,]?\s+(20\d{2})\b", line, re.I):
                try:
                    day = datetime(int(reverse[3]), datetime.strptime(reverse[2][:3].title(), "%b").month, int(reverse[1])).date().isoformat()
                except ValueError:
                    continue
                candidates.append((day, part, line.strip(), reverse.group(0)))
            for match in DATE_PATTERN.finditer(line):
                try:
                    if match.group("iso_year"):
                        date_value = datetime(
                            int(match.group("iso_year")),
                            int(match.group("iso_month")),
                            int(match.group("iso_day")),
                        ).date().isoformat()
                    else:
                        month = datetime.strptime(match.group('month')[:3].title(), "%b").month
                        date_value = datetime(int(match.group('year')), month, int(match.group('day'))).date().isoformat()
                except ValueError:
                    continue
                candidates.append((date_value, part, line.strip(), match.group(0)))
            if posted_at:
                anchor = datetime.fromisoformat(posted_at.replace("Z", "+00:00")).date()
                full_spans = [match.span() for match in DATE_PATTERN.finditer(line)]
                for match in SHORT_DATE_PATTERN.finditer(line):
                    if any(start <= match.start() < end for start, end in full_spans):
                        continue
                    # Inference is anchored to publication, never the wall-clock
                    # year. It is explicitly flagged for human confirmation.
                    month = datetime.strptime(match.group("month")[:3].title(), "%b").month
                    dates = []
                    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
                        try:
                            value = datetime(year, month, int(match.group("day"))).date()
                        except ValueError:
                            continue
                        if abs((value - anchor).days) <= 120:
                            dates.append(value)
                    if len(dates) == 1:
                        candidates.append((dates[0].isoformat(), part, line.strip(), match.group(0)))
    candidates = candidates or relative_starts
    unique = {}
    # Prefer the explicit caption's event dates over pricing windows or
    # unrelated dates on secondary carousel slides.
    caption_candidates = [item for item in candidates if item[1]["source_part"] == "caption"]
    if caption_candidates:
        candidates = caption_candidates
    if field_name == "deadline":
        updated = [item for item in candidates if re.search(r"\b(?:extend\w*|new deadline|updated deadline)\b", item[2], re.I)]
        if len({item[0] for item in updated}) == 1:
            candidates = updated
    if field_name == "start":
        # A stated main event date takes precedence over required preparation sessions.
        main = [item for item in candidates if re.search(
            r"\b(?:join us for .{0,90} on|to attend .{0,90} on|(?:event|experience) on)\b", item[2], re.I)
            and len({m.group(0) for m in SHORT_DATE_PATTERN.finditer(item[2])}) == 1]
        main += [item for item in candidates if re.search(
            r"\bbefore the\s+" + re.escape(item[3]) + r"\s+(?:experience|event)\b", item[2], re.I)]
        if main and len({item[0] for item in main}) == 1:
            candidates = main
        labeled = [item for item in candidates if re.search(r"(?:\bdate\s*:|📅|📆|final round|join.{0,25}\bon\b|takes place)", item[2], re.I)]
        if labeled:
            candidates = labeled
    for candidate in candidates:
        unique.setdefault(candidate[0], candidate)
    return list(unique.values())


COURSE_SESSION_LINE = re.compile(r"^[^\w\n]*(?P<course>[A-Z]{3}[A-Z0-9]\d{2})\s*:\s*(?P<schedule>.+)$")
COURSE_SESSION_HEADING = re.compile(r"^[^\w\n]*(?P<course>[A-Z]{3}[A-Z0-9]\d{2})\s*[-–—]\s+\S")
COURSE_PIPE_SESSION = re.compile(r"^[^|]*?\b(?P<course>[A-Z]{3}[A-Z0-9]\d{2})\b[^|]*\|\s*(?P<schedule>.+)$")
DATE_NAMED_SESSION = re.compile(r"^[^\w\n]*(?P<date>[^:]+):\s*(?P<title>[^\n]+)$")
DATE_FIRST_SESSION = re.compile(r"^[^\w\n]*(?P<date>[^|]+?)\s*\|\s*(?P<clock>.+?)\s*:\s+(?P<title>\S.*)$")


def verified_official_activity(raw: dict) -> dict:
    """Use independently checked official facts only for the matching source version."""
    path = ROOT / "resources" / "verified_instagram_official_activity.json"
    if not path.exists():
        return {}
    record = json.loads(path.read_text(encoding="utf-8")).get(raw.get("source_post_id"), {})
    return record if record.get("content_hash") == raw.get("content_hash") else {}


def verified_open_enrollment(raw: dict, opportunity: dict, now: datetime) -> bool:
    record = verified_official_activity(raw)
    if not record.get("open_enrollment") or not record.get("registration_url") or opportunity.get("registration_url") != record["registration_url"]:
        return False
    checked = datetime.fromisoformat(record["checked_at"].replace("Z", "+00:00"))
    return timedelta(0) <= now - checked <= timedelta(days=3)


def split_timed_schedule_draft(draft: dict, raw: dict) -> list[dict]:
    """Expand explicitly named and timed sessions from the original caption."""
    caption = raw.get("caption_raw") or ""
    parent = draft["opportunity"]
    is_review = re.search(r"\b(?:exam review|study sessions?|review sessions?|review seminars?)\b", caption, re.I)
    is_workshop = re.search(r"\b(?:(?:upcoming|following) workshops|professional development series)\b", caption, re.I)
    is_series = re.search(r"\b(?:week|schedule|programme|program|poster presentations|session dates|connection club offerings)\b", caption, re.I)
    if parent["kind"] == "event" and not parent.get("start_date") and re.search(r"\b(?:webinar|workshop|review session)\b", caption, re.I):
        for line in re.sub(r"\n(?=\s*from\s+\d)", " ", caption, flags=re.I).splitlines():
            options = re.split(r"\s+or\s+", line, flags=re.I)
            if len(options) != 2 or not all(SHORT_DATE_PATTERN.search(option) for option in options):
                continue
            sessions = []
            for option in options:
                part = {"text": option, "source_part": "caption", "media_position": None}
                dates = _date_candidates([part], "start", (), raw.get("posted_at"))
                if len(dates) != 1:
                    break
                day = dates[0][0]
                try:
                    times = clock_range(option, day)
                except ValueError:
                    break
                if not times:
                    break
                key = hashlib.sha256(f"{parent['opportunity_id']}:{day}:{times[0]}".encode()).hexdigest()[:20]
                opportunity = {**parent, "opportunity_id": f"club_session_{key}",
                               "start_date": day, "end_date": day, "start_at": times[0], "end_at": times[1],
                               "start_precision": "datetime", "end_precision": "datetime", "date_precision": "datetime",
                               "start_date_text": option.strip(), "end_date_text": option.strip()}
                fields = ("start_date", "end_date", "start_at", "end_at")
                evidence = [item for item in draft["evidence"] if item["field"] not in fields]
                evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": option.strip(),
                                 "source_part": "caption", "media_position": None, "rule_id": "event.alternative_session"} for field in fields)
                sessions.append({**draft, "opportunity": opportunity, "evidence": evidence,
                                 "conflicts": [item for item in draft["conflicts"] if item != "Multiple distinct event dates were found; start date left unset."],
                                 "missing_fields": [field for field in draft["missing_fields"] if field != "start_date"]})
            if len(sessions) == 2 and sessions[0]["opportunity"]["opportunity_id"] != sessions[1]["opportunity"]["opportunity_id"]:
                return sessions
    if (parent["kind"] != "event" or parent.get("start_date") or parent.get("deadline_date")
            or not (is_review or is_workshop or is_series)):
        return []
    sessions = []
    # A named sequential series is one enrolment spanning its stated sessions.
    series = re.search(r"\bSession dates\s*:\s*([^\n]+)", caption, re.I)
    if series and re.search(r"\b(?:interactive series|part series|part interactive series)\b", caption, re.I):
        part = {"text": series[1], "source_part": "caption", "media_position": None}
        dates = _date_candidates([part], "start", (), raw.get("posted_at"))
        if len(dates) >= 2 and [item[0] for item in dates] == sorted(item[0] for item in dates):
            start, end = dates[0][0], dates[-1][0]
            opportunity = {**parent, "start_date": start, "end_date": end,
                           "start_at": None, "end_at": None, "date_precision": "date",
                           "start_precision": "date", "end_precision": "date",
                           "start_date_text": series[0], "end_date_text": series[0]}
            fields = ("start_date", "end_date", "start_at", "end_at")
            evidence = [item for item in draft["evidence"] if item["field"] not in fields]
            evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": series[0],
                             "source_part": "caption", "media_position": None, "rule_id": "event.series_schedule"}
                            for field in ("start_date", "end_date"))
            return [{**draft, "opportunity": opportunity, "evidence": evidence,
                     "conflicts": [item for item in draft["conflicts"] if item != "Multiple distinct event dates were found; start date left unset."],
                     "missing_fields": [field for field in draft["missing_fields"] if field != "start_date"]}]
    if re.search(r"\bconnection club offerings\s*:", caption, re.I):
        for line in caption.splitlines():
            match = re.match(r"^\s*(January|February|March|April|May|June|July|August|September|October|November|December)\s*\((.+)\)\s*$", line, re.I)
            if not match:
                continue
            # Anchor the start to publication; a clearly printed range end
            # belongs to that cohort even if its end exceeds the post window.
            date_matches = list(SHORT_DATE_PATTERN.finditer(match[2]))
            if len(date_matches) < 2 or not re.fullmatch(r"\s*[-–—]\s*", match[2][date_matches[0].end():date_matches[1].start()]):
                return []
            start_part = {"text": date_matches[0].group(0), "source_part": "caption", "media_position": None}
            starts = _date_candidates([start_part], "start", (), raw.get("posted_at"))
            if len(starts) != 1:
                return []
            start = starts[0][0]
            end_part = {**start_part, "text": date_matches[1].group(0)}
            ends = _date_candidates([end_part], "start", (), start + "T12:00:00Z")
            if len(ends) != 1:
                return []
            end = ends[0][0]
            if not 0 < (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days <= 62:
                return []
            original_start = start
            official = verified_official_activity(raw)
            correction = official.get("cohort_corrections", {}).get(match[1].title())
            if correction:
                start, end = correction["start_date"], correction["end_date"]
            title = f"Connection Club — {match[1]}"
            key = hashlib.sha256(f"{parent['opportunity_id']}:{original_start}".encode()).hexdigest()[:20]
            opportunity = {**parent, "opportunity_id": f"club_session_{key}", "title": title,
                           "start_date": start, "end_date": end, "start_at": None, "end_at": None,
                           "date_precision": "date", "start_precision": "date", "end_precision": "date",
                           "start_date_text": line.strip(), "end_date_text": line.strip()}
            fields = ("title", "start_date", "end_date", "start_at", "end_at")
            evidence = [item for item in draft["evidence"] if item["field"] not in fields]
            evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": line.strip(),
                             "source_part": "caption", "media_position": None, "rule_id": "event.cohort_schedule"}
                            for field in fields if opportunity[field] is not None)
            if correction:
                opportunity.update(start_date_text=correction["evidence_text"], end_date_text=correction["evidence_text"],
                                   registration_url=official["source_url"])
                evidence = [item for item in evidence if item["field"] not in {"start_date", "end_date", "registration_url"}]
                evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": correction["evidence_text"],
                                 "source_part": "official_web", "source_url": official["source_url"], "media_position": None,
                                 "rule_id": "event.official_cohort_correction"} for field in ("start_date", "end_date", "registration_url"))
            sessions.append({**draft, "opportunity": opportunity, "evidence": evidence,
                             "conflicts": [item for item in draft["conflicts"] if item != "Multiple distinct event dates were found; start date left unset."],
                             "missing_fields": [field for field in draft["missing_fields"] if field != "start_date"]})
        return sessions if len(sessions) > 1 else []
    lines = [line.strip() for line in caption.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        match = (COURSE_SESSION_LINE.match(line) or COURSE_PIPE_SESSION.match(line)) if is_review else None
        heading = COURSE_SESSION_HEADING.match(line) if is_review else None
        date_first = DATE_FIRST_SESSION.match(line) if is_series else None
        date_named = DATE_NAMED_SESSION.match(line) if is_series and re.search(r"\bposter presentations\b", caption, re.I) else None
        next_line_is_date = index + 1 < len(lines) and (re.match(r"^(?:📅|📆|Date:)", lines[index + 1], re.I) or (is_workshop and SHORT_DATE_PATTERN.search(lines[index + 1]) and "|" in lines[index + 1]))
        if match or heading:
            course = (match or heading)["course"]
            title = f"{course} Final Exam Review" if "final exam" in caption.casefold() else f"{course} Review Session"
            if match:
                date_line, clock_line = line, match["schedule"]
            elif next_line_is_date and index + 2 < len(lines):
                date_line, clock_line = lines[index + 1], lines[index + 2]
            else:
                return []
        elif date_first and (DATE_PATTERN.fullmatch(date_first["date"]) or SHORT_DATE_PATTERN.fullmatch(date_first["date"])):
            title, date_line, clock_line = date_first["title"], date_first["date"], date_first["clock"]
        elif date_named and (DATE_PATTERN.fullmatch(date_named["date"]) or SHORT_DATE_PATTERN.fullmatch(date_named["date"])):
            title = f"Work Term Poster Presentations — {date_named['title']}"
            date_line = clock_line = date_named["date"]
        elif is_workshop and next_line_is_date:
            title = re.sub(r"^[^\w]+", "", line)
            if not 2 <= len(title.split()) <= 12 or re.search(r"[.!?]$|\b(?:register|apply|sign up|deadline)\b", title, re.I):
                continue
            date_line = clock_line = lines[index + 1]
        else:
            continue
        part = {"text": date_line, "source_part": "caption", "media_position": None}
        dates = _date_candidates([part], "start", (), raw.get("posted_at"))
        if len(dates) != 1:
            return []
        day = dates[0][0]
        try:
            times = clock_range(clock_line, day)
        except ValueError:
            return []
        all_day = bool(date_named or (date_first and re.fullmatch(r"all[ -]day", clock_line, re.I)))
        if not times and not all_day:
            return []
        label = course if match or heading else f"{title.casefold()}:{day}" if date_named else f"{title.casefold()}:{day}"
        key = hashlib.sha256(f"{parent['opportunity_id']}:{label}".encode()).hexdigest()[:20]
        opportunity = {
            **parent, "opportunity_id": f"club_session_{key}", "title": title,
            "start_date": day, "end_date": day, "start_at": times[0] if times else None,
            "end_at": times[1] if times else None,
            "date_precision": "date" if all_day else "datetime",
            "start_precision": "date" if all_day else "datetime",
            "end_precision": "date" if all_day else "datetime",
            "start_date_text": date_line, "end_date_text": date_line if date_named else clock_line,
        }
        fields = ("title", "start_date", "end_date", "start_at", "end_at")
        if is_workshop and "|" in date_line:
            venue = date_line.rsplit("|", 1)[1].strip()
            if venue and not clock_range(venue, day):
                opportunity["format"] = "online" if re.fullmatch(r"virtual|online|zoom", venue, re.I) else "in_person"
                opportunity["location"] = venue
                fields += ("format", "location")
        evidence = [item for item in draft["evidence"] if item["field"] not in fields]
        source_lines = {"title": line, "start_date": date_line, "end_date": date_line,
                        "start_at": clock_line, "end_at": clock_line, "format": date_line, "location": date_line}
        evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": source_lines[field],
                         "source_part": "caption", "media_position": None, "rule_id": "event.schedule"}
                        for field in fields if opportunity[field] is not None)
        conflicts = [item for item in draft["conflicts"] if item != "Multiple distinct event dates were found; start date left unset."]
        sessions.append({**draft, "opportunity": opportunity, "evidence": evidence, "conflicts": conflicts,
                         "missing_fields": [field for field in draft["missing_fields"] if field != "start_date"]})
    distinct = {item["opportunity"]["opportunity_id"] for item in sessions}
    return sessions if len(sessions) > 1 and len(distinct) == len(sessions) else []


def split_poster_schedule_draft(draft: dict, raw: dict, ocr_dir: Path) -> list[dict]:
    """Extract separately dated sessions from schedule slides for individual review."""
    parent = draft["opportunity"]
    if parent["kind"] != "event" or draft.get("exclusion_reason"):
        return []
    sessions = []
    heading_pattern = re.compile(r"\b(?:Kickoff Seminars?|Student 2 Student\s*:\s*Networking Breakfast Prep Session)\b", re.I)
    for part in _source_parts(raw, ocr_dir):
        if part["source_part"] not in {"image_ocr", "video_ocr"}:
            continue
        heading = heading_pattern.search(" ".join(part["text"].split()))
        course_review = bool(re.search(r"\b(?:finals? (?:exam )?review|review sessions?|review seminars?)\b", (raw.get("caption_raw") or "") + " " + part["text"], re.I))
        if not heading and not course_review:
            continue
        title = heading.group(0) if heading else None
        lines = [line.strip() for line in part["text"].splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if not SHORT_DATE_PATTERN.search(line):
                continue
            dates = _date_candidates([{**part, "text": line}], "start", (), raw.get("posted_at"))
            if len(dates) != 1:
                continue
            day = dates[0][0]
            if course_review and not heading:
                course = re.match(r"^\W*([A-Z]{3}[A-Z0-9][0-9OI]{2})\b", line)
                if not course:
                    continue
                code = course[1][:4] + course[1][4:].translate(str.maketrans({"O": "0", "I": "1"}))
                title = f"{code} Final Exam Review"
            row = " ".join(lines[index:index + 2]) if index + 1 < len(lines) and not SHORT_DATE_PATTERN.search(lines[index + 1]) else line
            try:
                times = clock_range(normalize_date_spacing(row), day)
            except ValueError:
                continue
            if not times:
                continue
            room = re.search(r"\b[A-Z]{2}\s*\d{3}\b", row)
            key = hashlib.sha256(f"{parent['opportunity_id']}:{title.casefold()}:{day}:{times[0]}".encode()).hexdigest()[:20]
            opportunity = {**parent, "opportunity_id": f"club_session_{key}", "title": title,
                           "start_date": day, "end_date": day, "start_at": times[0], "end_at": times[1],
                           "start_precision": "datetime", "end_precision": "datetime", "date_precision": "datetime",
                           "start_date_text": row, "end_date_text": row,
                           "format": "in_person" if room else parent.get("format", "unknown"), "location": room.group(0) if room else parent.get("location")}
            fields = ("title", "start_date", "end_date", "start_at", "end_at", "format", "location")
            evidence = [item for item in draft["evidence"] if item["field"] not in fields]
            evidence.extend({"field": field, "candidate_value": opportunity[field], "evidence_text": (line.strip() if course_review and not heading else title) if field == "title" else row,
                             "source_part": part["source_part"], "media_position": part["media_position"], "rule_id": "event.poster_schedule"}
                            for field in fields if opportunity[field] is not None)
            sessions.append({**draft, "opportunity": opportunity, "evidence": evidence,
                             "conflicts": [item for item in draft["conflicts"] if item not in {"Multiple distinct event dates were found; start date left unset.", "Multiple distinct event time ranges were found.", "Conflicting event formats were found.", "Different labeled locations were found; location left unset."}],
                             "missing_fields": [field for field in draft["missing_fields"] if field != "start_date"]})
    distinct = list({item["opportunity"]["opportunity_id"]: item for item in sessions}.values())
    if len(distinct) == 1 and distinct[0]["opportunity"]["title"].endswith("Final Exam Review"):
        return []
    return distinct


def study_resource_draft(draft: dict, raw: dict) -> dict | None:
    """Retain an explicitly accessible resource independently of the live session."""
    parent = draft["opportunity"]
    caption = raw.get("caption_raw") or ""
    if parent["kind"] != "event" or draft.get("exclusion_reason"):
        return None
    resource = re.search(r"\b(?:review materials|practice questions|recordings?)\b", caption, re.I)
    access = re.search(r"\b(?:join|access|request|download|available)\b[^.!?\n]{0,90}\b(?:discord|recording|link in (?:our |the )?bio)\b|\b(?:discord server|request a recording)\b", caption, re.I)
    if not resource or not access:
        return None
    title = "Exam Review Materials and Recordings" if re.search(r"\brecordings?\b", caption, re.I) else "Exam Review Materials"
    key = hashlib.sha256(f"{parent['opportunity_id']}:study_resources".encode()).hexdigest()[:20]
    opportunity = {**parent, "opportunity_id": f"club_session_{key}", "title": title,
                   "kind": "ongoing_opportunity", "format": "online", "location": None}
    temporal_fields = [f"{prefix}_{suffix}" for prefix in ("start", "end", "deadline") for suffix in ("date", "at", "date_text")]
    opportunity.update(dict.fromkeys(temporal_fields))
    opportunity.update(date_precision="unknown", start_precision="unknown", end_precision="unknown", deadline_precision="unknown")
    evidence = [item for item in draft["evidence"] if item["field"] not in {*temporal_fields, "title", "kind", "location", "format"}]
    for field in ("title", "kind", "format"):
        evidence.append({"field": field, "candidate_value": opportunity[field], "evidence_text": resource.group(0) if field != "format" else access.group(0),
                         "source_part": "caption", "media_position": None, "rule_id": "resource.independent_access"})
    return {**draft, "opportunity": opportunity, "evidence": evidence, "conflicts": [],
            "missing_fields": ["deadline_date"]}


def opportunity_variants(draft: dict, raw: dict, ocr_dir: Path) -> list[dict]:
    sessions = (verified_poster_sessions(draft, raw) or split_timed_schedule_draft(draft, raw)
                or split_poster_schedule_draft(draft, raw, ocr_dir) or split_exchange_deadline_draft(draft, raw))
    resource = study_resource_draft(draft, raw)
    if resource:
        return [*(sessions or [draft]), resource]
    return sessions


def verified_poster_sessions(draft: dict, raw: dict) -> list[dict]:
    """Read visually checked rows only while their source snapshot is unchanged."""
    path = ROOT / "resources" / "verified_instagram_poster_schedules.json"
    verified = json.loads(path.read_text(encoding="utf-8")).get(raw.get("source_post_id"))
    if not verified or raw.get("content_hash") != verified["content_hash"]:
        return []
    parent = draft["opportunity"]
    sessions = []
    for course, day, clock, format_, location, position in verified["sessions"]:
        start, end = clock_range(clock, day)
        key = hashlib.sha256(f"{parent['opportunity_id']}:{course}".encode()).hexdigest()[:20]
        opportunity = {
            **parent, "opportunity_id": f"club_session_{key}", "title": f"{course} Final Exam Review",
            "start_date": day, "end_date": day, "start_at": start, "end_at": end,
            "date_precision": "datetime", "start_precision": "datetime", "end_precision": "datetime",
            "format": format_, "location": location, "registration_url": None,
            "start_date_text": day, "end_date_text": clock,
        }
        fields = ("title", "start_date", "end_date", "start_at", "end_at", "location", "format")
        evidence = [item for item in draft["evidence"] if item["field"] not in (*fields, "registration_url")]
        for field in fields:
            if opportunity[field] is not None:
                evidence.append({
                    "field": field, "candidate_value": opportunity[field],
                    "evidence_text": course if field == "title" else f"{course} {day} {clock}",
                    "source_part": "caption" if field == "title" else "image_ocr",
                    "media_position": None if field == "title" else position, "rule_id": "event.verified_poster",
                })
        sessions.append({**draft, "opportunity": opportunity, "evidence": evidence,
                         "conflicts": [], "missing_fields": []})
    return sessions


def split_exchange_deadline_draft(draft: dict, raw: dict) -> list[dict]:
    """Keep each explicit destination group tied to its own posted deadline."""
    caption = raw.get("caption_raw") or ""
    parent = draft["opportunity"]
    if (parent["kind"] != "ongoing_opportunity" or parent.get("deadline_date")
            or not re.search(r"\b(?:student exchange|exchanges)\b", caption, re.I)):
        return []
    section = re.search(r"\bapplication deadlines\s*:\s*\n(?P<rows>[^\n]+(?:\n[^\n]+)*)", caption, re.I)
    if not section:
        return []
    groups = []
    for line in section["rows"].splitlines():
        label, separator, value = line.strip().partition(":")
        date_match = DATE_PATTERN.fullmatch(value.strip())
        if not separator or not date_match or not re.fullmatch(r"[\w ,&/’'-]{2,60}", label):
            return []
        part = {"text": value.strip(), "source_part": "caption", "media_position": None}
        dates = _date_candidates([part], "start", ())
        if len(dates) != 1:
            return []
        key = hashlib.sha256(f"{parent['opportunity_id']}:{label.casefold()}".encode()).hexdigest()[:20]
        opportunity = {**parent, "opportunity_id": f"club_session_{key}",
                       "title": f"UTSC Student Exchange — {label}", "deadline_date": dates[0][0],
                       "deadline_at": None, "deadline_precision": "date", "deadline_date_text": line.strip()}
        fields = ("title", "deadline_date")
        evidence = [item for item in draft["evidence"] if item["field"] not in fields]
        evidence.extend({"field": field, "candidate_value": opportunity[field],
                         "evidence_text": line.strip(), "source_part": "caption",
                         "media_position": None, "rule_id": "exchange.destination_deadline"} for field in fields)
        groups.append({**draft, "opportunity": opportunity, "evidence": evidence,
                       "conflicts": [item for item in draft["conflicts"]
                                     if item != "Multiple distinct deadline dates were found; deadline left unset."],
                       "missing_fields": [field for field in draft["missing_fields"] if field != "deadline_date"]})
    distinct = {item["opportunity"]["opportunity_id"] for item in groups}
    if len(groups) < 2 or len(distinct) != len(groups):
        return []
    caption_part = {"text": caption, "source_part": "caption", "media_position": None}
    caption_dates = {row[0] for row in _date_candidates([caption_part], "start", (), raw.get("posted_at"))}
    group_dates = {item["opportunity"]["deadline_date"] for item in groups}
    if caption_dates == group_dates:
        for item in groups:
            item["conflicts"] = [conflict for conflict in item["conflicts"]
                                 if conflict != "Multiple distinct event dates were found; start date left unset."]
    return groups


def _url_candidates(parts: list[dict]) -> list[tuple[str, dict, str]]:
    candidates = []
    for part in parts:
        for match in URL_PATTERN.finditer(part["text"]):
            source_url = match.group(0).rstrip(".,;:!?")
            url = source_url if "://" in source_url else f"https://{source_url}"
            host = (urlparse(url).hostname or "").casefold()
            if host in {"instagram.com", "www.instagram.com"}:
                continue
            line = part["text"].splitlines()
            source = next((item.strip() for item in line if source_url in item), source_url)
            candidates.append((url, part, source))
    if not candidates and any(re.search(r"\b(?:register|sign[ -]?up|apply|rsvp|submit)\b", part["text"], re.I) for part in parts):
        for part in parts:
            for url in part.get("qr_urls", []):
                parsed = urlparse(url)
                if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password and parsed.hostname not in {"instagram.com", "www.instagram.com"}:
                    candidates.append((url, part, f"Decoded QR code: {url}"))
    return candidates


ONLINE_PART = re.compile(r"^\W*[A-Za-z][\w '&-]{2,40}:\s*(?:online|virtual|zoom)\b", re.I)
VENUE_PART = re.compile(
    r"^\W*(?!location|where|venue|address|meet)[A-Za-z][\w '&-]{2,40}:\s*(?!.*(?:online|virtual|zoom|https?:))[^:\n]{0,60}"
    r"\b(?:Hall|Building|Room|Centre|Center|Campus|Library|Theatre|Auditorium)\b", re.I)

# Statements about who may take part. Prices, disclaimers and other notes stay private.
PUBLIC_ELIGIBILITY = re.compile(
    r"\beligibility\s*:|\bopen (?:exclusively |only )?to (?:all|any|every|current|students?|undergrad|graduate|first|second|third"
    r"|upper|members?|delegates|u ?of ?t|utsc|the public)|\bexclusively for\b|\bonly (?:open to|for)\b|\brestricted to\b"
    r"|\bmembers only\b|\bexclusive to\b|\bdesigned specifically for students\b", re.I)


# "To attend on February 11, students must attend one preparation session in advance."
PREREQUISITE_SESSION = re.compile(
    r"[^.!?•\n]*\bmust (?:first )?(?:attend|complete)\b[^.!?\n]{0,60}"
    r"\b(?:prep(?:aration)?|orientation|information|info|training) (?:sessions?|workshops?)\b[^.!?\n]*[.!?]?", re.I)


def _prerequisite_session(parts: list[dict]) -> tuple | None:
    """A session people must attend first; posters often break the sentence across lines."""
    for part in sorted(parts, key=lambda item: item["source_part"] != "caption"):
        lines = [line.strip() for line in part["text"].splitlines()]
        for index, line in enumerate(lines):
            if not re.search(r"\bmust\b", line, re.I):
                continue
            # The sentence may open on an earlier line, after unrelated poster text.
            start = next((at for at in range(index, max(index - 3, -1), -1) if re.match(
                r"\W*(?:in order to|to|students|participants|attendees|all|you|everyone)\b", lines[at], re.I)), index)
            match = PREREQUISITE_SESSION.search(" ".join(lines[start:index + 4]))
            if match:
                return part, " ".join(match[0].split()), line
    return None


def public_eligibility(caption: str, note: str | None) -> str | None:
    """Return the short statements of who may take part, or nothing when a post has none."""
    statements = []
    for line in [*caption.splitlines(), *(note or "").splitlines()]:
        # Emoji separate statements in captions as often as full stops do.
        for part in re.split(r"(?<=[.!?])\s+|[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\uFE0F]+", line):
            part = part.strip(" \t-–—•*·")
            if ((PUBLIC_ELIGIBILITY.search(part) or PREREQUISITE_SESSION.search(part)) and len(part) <= 200
                    and not re.search(r"https?:|www\.|@|\$|\b(?:tickets?|price|discount|disclaimer|discretion|jokes?|offers?|sale)\b", part, re.I)
                    and not any(part.casefold() in seen.casefold() for seen in statements)):
                statements.append(part)
    return "\n".join(statements[:3]) or None


CAMPUS_ROOM = r"(?:BV|IC|IAB|IA[ -]?B|IA|HW|HLB|HL|EV|SW|SY|AA|AC|KW|SL|MW)[ -]*\d{2,4}[A-Z]?"
CAMPUS_PLACE = (
    r"(?:(?:IC|EV|KW|BV|HW|AC) (?:Atrium|Hallway)|Meeting Place|(?:EV )?Catalyst Centre|(?:The )?BRIDGE(?= \(|, IC| on )"
    r"|Student Centre['’]s [A-Z]\w* Lounge|Hart House['’]s [A-Z]\w* Room|Hart House|[A-Z]{3,8} Lounge)")
CAMPUS_BUILDING = r"(?:Instructional Centre|Student Centre|Sam Ibrahim Building|Highland Hall|Harmony Commons|Science Wing|Bladen Wing)"
ONLINE_VENUE = re.compile(r"\b(?:online|virtual(?:ly)?|zoom|microsoft teams|ms teams|google meet|discord|ringcentral|webinar)\b", re.I)
SYMBOL = r"[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\uFE0F]"
NOT_A_VENUE = re.compile(
    r"\b(?:TBA|TBD|to be announced|to be determined|unknown|spots?|register|registration|sign[ -]?up|link in bio|gift cards?"
    r"|prizes?|(?:1st|2nd|3rd) place)\b|^in[ -]person$|^[A-Z]{3}$|^\W*$", re.I)


def _clean_location(value: str) -> str | None:
    """Keep the venue; drop the sign-up, dress-code or prize text that shares its line."""
    value = re.sub(rf"^(?:{SYMBOL}|[\s:)\].,;|–—-])+", "", value)
    value = re.sub(r"^meet (?:us )?at (?:the )?", "", value, flags=re.I)
    value = re.sub(r"^(?:location|venue|address|where)\s*:\s*", "", value, flags=re.I)
    value = re.split(SYMBOL, value, maxsplit=1)[0]
    value = re.sub(r"\s*\((?:register|registration|sign[ -]?up|link|rsvp)\b[^)]*\)?", "", value, flags=re.I)
    held = re.search(r"\btakes place (?:at|in) (?:the )?(.+)$", value, re.I)
    value = re.split(r",? and (?:it|we|you|there)\b", held[1], maxsplit=1)[0] if held else value
    value = value.strip(" \t\u200d\u2028|,;.–—-")
    return None if NOT_A_VENUE.search(value) else value


def _named_places(parts: list[dict]) -> list[tuple]:
    """Campus rooms and places named without a "Location:" label."""
    found = []
    for part in parts:
        for line in part["text"].splitlines():
            line = line.strip()
            if part["source_part"] == "caption":
                match = (re.search(rf"(?:\b(?i:in|at)\s+|@\s*)(?i:the\s+|room\s+)*({CAMPUS_ROOM}|{CAMPUS_PLACE})(?!\w)", line)
                         or re.search(rf"\(({CAMPUS_ROOM}|{CAMPUS_PLACE})\)", line)
                         or re.fullmatch(rf"\W*({CAMPUS_BUILDING}(?:, [\w ]{{2,30}})?)\W*", line)
                         or re.search(rf"\broom change\W+({CAMPUS_ROOM})(?!\w)", line, re.I))
            else:
                # Posters print the room alone on its line; OCR reads a zero as the letter O.
                fixed = re.sub(r"(?<=\d)O(?=\d)", "0", line)
                match = re.fullmatch(rf"\W*(?:room\s+)?({CAMPUS_ROOM}|{CAMPUS_PLACE})\W*", fixed)
            if match:
                found.append((match[1].strip(), part, line))
    # When the caption mentions a poster's room in passing (an information session, say), it is not the venue.
    captions = re.sub(r"[ -]", "", "\n".join(part["text"] for part in parts if part["source_part"] == "caption"))
    in_caption = {id(item) for item in found if item[1]["source_part"] == "caption"}
    return [item for item in found if id(item) in in_caption or re.sub(r"[ -]", "", item[0]) not in captions]


def _classified_values(parts: list[dict], rules: dict[str, tuple[str, ...]], matches=_contains_any):
    results = {}
    for value, keywords in rules.items():
        hits = []
        for part in parts:
            if matches(part["text"], keywords):
                hits.append({
                    "field": "",
                    "candidate_value": value,
                    "evidence_text": part["text"].strip(),
                    "source_part": part["source_part"],
                    "media_position": part["media_position"],
                    "rule_id": "",
                })
        if hits:
            results[value] = hits
    return results


# Club posts use "spark" and "azure" as ordinary words; as tools they are capitalized.
EVERYDAY_WORDS = re.compile(rf"{ORDINARY_TOOL_WORDS}|\b(?:spark|azure)\b")


def _skills(parts: list[dict]) -> dict[str, list[dict]]:
    results = {}
    for skill_id, keywords in SKILL_CATALOG.items():
        for part in parts:
            matching_lines = [
                line.strip()
                for line in part["text"].splitlines()
                if _contains_word(EVERYDAY_WORDS.sub(" ", line), tuple(keywords))
            ]
            if matching_lines:
                results[skill_id] = [{
                    "field": "skill_ids",
                    "candidate_value": [skill_id],
                    "evidence_text": line,
                    "source_part": part["source_part"],
                    "media_position": part["media_position"],
                    "rule_id": f"skill.{skill_id}.keyword",
                } for line in matching_lines]
    return results


def _draft_id(post_id: str) -> str:
    return f"instagram_{post_id}"


def _excluded_draft(raw_post: dict, reason: str) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    post_id = raw_post["source_post_id"]
    return {
        "draft_id": _draft_id(post_id),
        "opportunity": {
            "opportunity_id": f"club_{hashlib.sha256(post_id.encode()).hexdigest()[:16]}",
            "kind": "event",
            "title": "Excluded post",
            "organizer_id": raw_post["organizer_id"],
            "source_url": raw_post["source_url"],
            "source_post_id": post_id,
            "source_post_ids": [post_id],
            "description": raw_post.get("caption_raw"),
            "responsibilities": None,
            "time_commitment": None,
            "compensation_status": "not_stated",
            "ccr_status": "not_stated",
            "activity_type_ids": [],
            "topic_ids": [],
            "skill_ids": [],
            "beginner_level": "unknown",
            "eligibility_note": None,
            "format": "unknown",
            "location": None,
            "start_at": None,
            "end_at": None,
            "deadline_at": None,
            "timezone": "America/Toronto",
            "date_precision": "unknown",
            "start_date": None,
            "end_date": None,
            "deadline_date": None,
            "start_precision": "unknown",
            "end_precision": "unknown",
            "deadline_precision": "unknown",
            "start_date_text": None,
            "end_date_text": None,
            "deadline_date_text": None,
            "verified_at": now,
            "review_status": "draft",
            "classification_reasons": [RULE_VERSION, reason],
            "registration_url": None,
            "source_updated_at": None,
            "content_revision": 1,
            "change_pending": False,
        },
        "evidence": [],
        "missing_fields": [],
        "conflicts": [],
        "exclusion_reason": reason,
        "created_at": now,
    }


def build_draft(raw_post: dict, ocr_dir: Path | None = None) -> dict | None:
    ocr_dir = ocr_dir or DATA_DIR / "ocr"
    parts = _source_parts(raw_post, ocr_dir)
    combined_text = "\n".join(part["text"] for part in parts)
    folded_text = combined_text.casefold()
    caption_exclusion = exclusion_reason(raw_post.get("caption_raw"))
    if caption_exclusion:
        return _excluded_draft(raw_post, caption_exclusion)
    combined_exclusion = exclusion_reason(combined_text)
    if combined_exclusion == "internal_club_meeting":
        excluded = _excluded_draft(raw_post, combined_exclusion)
        match = MEETING_TITLE_PATTERN.search(" ".join(combined_text.split()))
        excluded["opportunity"]["title"] = match.group(0) if match else "Internal club meeting"
        return excluded
    if (_contains_any(folded_text, EXCLUSION_TERMS) and not REGISTRATION_REQUEST_PATTERN.search(combined_text)
            and not DATED_FOLLOWUP.search(raw_post.get("caption_raw") or "")
            and not NEXT_DATE.search(raw_post.get("caption_raw") or "")):
        return _excluded_draft(raw_post, "retrospective_or_congratulatory_content")
    invitation = NAMED_INVITATION.search(raw_post.get("caption_raw") or "")
    dated_invitation = invitation and SHORT_DATE_PATTERN.search(combined_text) and "link in bio" in folded_text
    if not _names_opportunity(folded_text) and not has_time_and_place(combined_text) and not dated_invitation:
        return None

    first_line = next((line.strip() for line in combined_text.splitlines() if line.strip()), "")
    title = first_line
    title_part = parts[0]
    title_evidence_text = first_line
    if not _contains_any(title, OPPORTUNITY_TERMS):
        for part in parts:
            if part["source_part"] != "video_ocr":
                continue
            heading = next((line.strip() for line in part["text"].splitlines()
                            if _contains_any(line, OPPORTUNITY_TERMS) and 3 <= len(line.strip()) <= 140), None)
            if heading:
                title = title_evidence_text = heading
                title_part = part
                break
    meeting_title = None
    for part in parts:
        normalized_text = " ".join(part["text"].split())
        match = MEETING_TITLE_PATTERN.search(normalized_text)
        if match:
            meeting_title = match.group(0)
            title_part = part
            title_evidence_text = match.group(0)
            break
    if meeting_title:
        title = meeting_title
    for prefix in TITLE_PREFIXES:
        if title.casefold().startswith(prefix):
            title = title[len(prefix):].strip()
            break
    poster_title = False
    title_is_candidate = bool(title and len(title) <= 140 and not title.startswith("@"))
    if not title_is_candidate:
        for part in parts:
            match = re.search(
                r"\b(?:[A-Z][\w’'-]*[ \t]+){1,5}(?:Workshop|Bootcamp|Summit|Conference|Panel|Competition|Meeting)\b"
                r"|\b(?:exclusive )?tour of [^,!?\n]{1,95}", part["text"]
            )
            if match:
                title = match.group(0).strip()
                title_part = part
                title_evidence_text = title
                title_is_candidate = True
                break
    if not title_is_candidate:
        title = "Untitled opportunity (needs review)"
    if dated_invitation:
        title = re.sub(r"^(?:our|the|an?)\s+(?=\S)", "", invitation.group("title").strip(), flags=re.I)
        title = title[:1].upper() + title[1:]
        title_part = next(part for part in parts if part["source_part"] == "caption")
        title_evidence_text = invitation.group("title").strip()
        title_is_candidate = True
    # Prefer a named activity in the caption to a promotional question or greeting.
    named_activity = re.compile(
        r"\b(?:[A-Z][\w’'-]*[ \t]+){1,5}(?:Information Session|Networking Night|Student Panel|Office Hours)\b"
        r"|\b(?:High-Yield MCAT\s+Strategies|MCAT Study Workshop|University & Beyond(?: Conference)?|Holiday Exam De-Stressor|Frosh Club Tabling|Reflection Room|Social Sciences & Humanities Grad School Expo|Day in the Life Series featuring [A-Z][\w -]{1,40}(?=\s+[—–-]|[,.!\n]|$)|Asian Music Festival|Mix (?:&|N[’']?|and) Mingle(?: \+ Grad School Workshop)?|DIY Keychain\s+Workshop|Keychain Making\s+Workshop|Glow All The Way|Exam Review & Ugly Sweater Social|Migration Case Competition|DIY Glass Mosaic Coasters?|Caf[eé] Destresso|UHN Co-op Research Panel|Fall Research Conference|Paws for a Break|Campus Group Fair|Volunteer Fair|Industry Spotlight(?::? [A-Z][^.!?\n]{1,55})?|In The Field with [^,.!?\n]{1,70}|"
        r"Alumni Connections|Career Circle|Job Shadowing(?: at UTSC)?|Pursuing Further Education:\s*The Black Experience|"
        r"Find Your Route\s*[-–:]\s*Resource Roulette|Academic(?: & Career)? Advising for Black Students|"
        r"Scarborough Undergraduate Linguistics Conference|(?:20\d{2} )?Chartered for Success|"
        r"Sophia Hilton Storytelling Fellowship|Get Experience Fair|Graduate & Professional Schools Fair|Learning Abroad Fair|Digital Tamil Studies Symposium|Eclipse \d+(?:st|nd|rd|th) Edition|AMACSS Colloquium|Repair Caf[eé]|Chopped Up|Paint & Sip|Exploring Government Careers)\b", re.I)
    caption = raw_post.get("caption_raw") or ""
    named = named_activity.search(caption)
    if named and not meeting_title:
        title = title_evidence_text = named.group(0).strip()
        title_part = next(part for part in parts if part["source_part"] == "caption")
        title_is_candidate = True
    if not named and not meeting_title:
        for part in parts:
            if part["source_part"] == "caption":
                continue
            match = named_activity.search(" ".join(part["text"].split()))
            if match:
                title = title_evidence_text = match.group(0).strip()
                title_part = part
                title_is_candidate = True
                break
    if not named and re.match(r"^\d+\s*/\s*\d+", title):
        for part in parts:
            match = re.search(r"(?im)^\s*(.{0,70}\b(?:launch party|fundraiser|donation drive|club fair))\s*$", part["text"])
            if match:
                title = title_evidence_text = match[1]
                title_part = part
                title_is_candidate = True
                break
    if re.search(r"\b(?:hiring|recruitment|open positions)\b", combined_text, re.I):
        match = re.search(r"\b([A-Z][A-Z0-9]{1,12})\s+(?:is (?:now )?hiring|is recruiting)\b", caption)
        if match:
            title = title_evidence_text = match.group(0)
            title_part = next(part for part in parts if part["source_part"] == "caption")
            title_is_candidate = True
    # Named event identifiers make better titles than promotional first lines.
    if raw_post.get("caption_raw"):
        match = re.search(r"\b[A-Z]{3,12}\s+20\d{2}\b", raw_post["caption_raw"])
        if match and not re.search(r"ambassador|mentorship|hiring|associate", raw_post["caption_raw"], re.I):
            title = match.group(0)
            title_part = next(part for part in parts if part["source_part"] == "caption")
            title_evidence_text = title
            title_is_candidate = True

    # A greeting or "tickets are live" is not a name; use the one the caption gives, word for word.
    if not title_is_candidate or NAMELESS_TITLE.search(title) or (
            title == first_line and not _names_opportunity(title)):
        name = _named_in_caption(caption)
        if name:
            title = name[0].upper() + name[1:]
            title_evidence_text = name
            title_part = next(part for part in parts if part["source_part"] == "caption")
            title_is_candidate = True
    # "We can't wait to see you there!" names nothing, but the poster next to it does.
    if title_part["source_part"] == "caption" and not ACTIVITY_NOUN.search(title) and not TEAM_RECRUITMENT.search(caption):
        heading = _poster_heading(parts)
        if heading:
            title, title_part = heading
            title_evidence_text = title
            poster_title = True
            title_is_candidate = True

    is_ongoing = _contains_any(
        folded_text,
        ("applications open", "apply to join", "join our team", "research assistant position",
         "hiring", "chance to apply", "brand ambassador"),
    )
    if re.search(r"\b(?:(?:interest form|waitlist)\s+(?:(?:is|are)\s+)?(?:now\s+)?opens?|(?:complete|fill out|join|sign up (?:for|to join))\s+(?:the|our|a)\s+(?:interest form|waitlist))\b", folded_text):
        is_ongoing = True
    if re.search(r"\b(?:volunteers needed|looking for volunteers|host lightning talks|featured as a speaker|applications? (?:are )?(?:now )?open|extended our application)\b", folded_text):
        is_ongoing = True
    # "First-Year ML Projects ... Apply by Dec 30": a call with a deadline and no event date.
    dated_call = bool(re.search(r"\bapply by\b", caption, re.I) and CALL_SUBJECT.search(caption) and not _activity_values(parts)
                      and len(_date_candidates(parts, "deadline", DEADLINE_LABELS, raw_post.get("posted_at"))) == 1
                      and not _date_candidates(parts, "start", (), raw_post.get("posted_at")))
    if dated_call:
        is_ongoing = True
    if "mentorship program" in folded_text and (not _date_candidates(parts, "start", (), raw_post.get("posted_at")) or re.search(r"\b(?:apply now|application extension|applications? (?:are )?(?:now )?open)\b", folded_text)):
        is_ongoing = True
    if re.search(r"\bassociate\s+(?:applications?|positions?|roles?)\b", combined_text, re.I):
        is_ongoing = True
    if re.search(r"give (?:a |an? )?(?:five|\d+)[ -]minute talk|speaker applications?|call for speakers", combined_text, re.I):
        is_ongoing = True
    if re.search(r"\b(?:interested in presenting|sign[ -]?up to present)\b", combined_text, re.I):
        is_ongoing = True
    if re.search(r"\b(?:student exchange|exchanges)\b", combined_text, re.I) and re.search(
        r"\bapplications? (?:are )?(?:now )?open\b", combined_text, re.I
    ):
        is_ongoing = True
    funding_call = re.search(
        r"\b(?:scholarships?|fellowships?|startup funding|non-dilutive)\b", combined_text, re.I
    ) and re.search(
        r"\b(?:apply by|applications? (?:are )?(?:now )?open|applications? (?:are )?due|application deadline)\b",
        combined_text, re.I,
    )
    student_support = bool(re.search(r"\b(?:academic(?: & career)? advising|career advising|drop[ -]?in office hours)\b", combined_text, re.I) and re.search(r"\b(?:every (?:monday|tuesday|wednesday|thursday|friday)|book your appointment|no booking required|appointments?)\b", combined_text, re.I))
    if student_support:
        is_ongoing = True
    if re.search(r"\bjob shadowing\b", combined_text, re.I) and re.search(r"\bsign[ -]?up\b.{0,100}\bby\b", combined_text, re.I):
        is_ongoing = True
    # An invitation to a dated tour, panel or workshop is an event even when it describes recruiting timelines.
    if re.search(r"\b(?:hiring timelines|recruitment cycles)\b", folded_text) and re.search(r"\b(?:tour|panel|workshop)\b", folded_text) and not re.search(r"\b(?:we are hiring|we[’']re hiring|is hiring|join our team)\b", folded_text):
        is_ongoing = False
    if funding_call:
        is_ongoing = True
        caption = raw_post.get("caption_raw") or ""
        program = re.search(r"\b(?:20\d{2}\s+)?[A-Z]{2,10}\s+(?i:challenge)\b", caption)
        if program:
            title = title_evidence_text = program.group(0)
            title_part = next(part for part in parts if part["source_part"] == "caption")
            title_is_candidate = True
    if re.search(r"\bjoin (?:the|our) [^.!?\n]{0,60}executive team\b", caption, re.I) and re.search(r"\bapply\b", caption, re.I):
        is_ongoing = True
    if re.search(r"\b(?:register your team|team sign[ -]?up)\b", combined_text, re.I) and not _date_candidates(parts, "start", (), raw_post.get("posted_at")):
        is_ongoing = True
    if re.search(r"\b(?:abstract submissions? (?:are )?(?:now )?open|submit (?:your )?abstracts?|call for student-created|call for submissions)\b", combined_text, re.I):
        is_ongoing = True
    if re.search(r"\b(?:executive team|open positions|accepting applications)\b", combined_text, re.I) and re.search(r"\b(?:apply|hiring|recruitment|applications)\b", combined_text, re.I):
        is_ongoing = True
    # Resources explicitly accessible independently of a live event need review.
    resource_access = re.search(r"\b(?:review materials|practice questions|recordings?)\b", caption, re.I) and re.search(r"\b(?:available|access|request|download|join)\b", caption, re.I) and re.search(r"\b(?:discord|link in (?:our |the )?bio|recording)\b", caption, re.I)
    if resource_access and not _date_candidates(parts, "start", (), raw_post.get("posted_at")) and not re.search(r"\b(?:review sessions?|workshops?|seminars?)\b", caption, re.I):
        is_ongoing = True
    kind = "ongoing_opportunity" if is_ongoing else "event"
    evidence = []

    if title_is_candidate:
        evidence.append({
            "field": "title",
            "candidate_value": title,
            "evidence_text": title_evidence_text,
            "source_part": title_part["source_part"],
            "media_position": title_part["media_position"],
            "rule_id": "title.clear_poster_heading" if poster_title else "title.meeting_heading" if meeting_title else "title.first_line",
        })

    description = raw_post["caption_raw"] if raw_post.get("caption_status") == "available" else None
    if description:
        evidence.append({
            "field": "description",
            "candidate_value": description,
            "evidence_text": description,
            "source_part": "caption",
            "media_position": None,
            "rule_id": "description.caption_verbatim",
        })
    # The wider terms only decide when the older ones are absent, so approved posts keep their evidence.
    kind_part = title_part if dated_invitation else next(
        (part for part in parts if _contains_any(part["text"], OPPORTUNITY_TERMS)), None) or next(
        # The caption can hold the time and the poster the date, so no part need name it alone.
        (part for part in parts if _names_opportunity(part["text"])), title_part)
    evidence.append({
        "field": "kind",
        "candidate_value": kind,
        "evidence_text": kind_part["text"].strip(),
        "source_part": kind_part["source_part"],
        "media_position": kind_part["media_position"],
        "rule_id": "kind.opportunity_keyword",
    })

    activity_values = _activity_values(parts)
    if dated_call:
        activity_values = _classified_values(parts, {"recruitment": ()}, lambda text, _: re.search(r"\bapply by\b", text, re.I) is not None)
    activity_ids = sorted(activity_values)
    for activity_id, hits in activity_values.items():
        evidence.extend({
            **item,
            "field": "activity_type_ids",
            "rule_id": f"activity.{activity_id}.keyword",
        } for item in hits)

    # Department names in a team recruitment call are not what the opportunity is about.
    topic_values = {} if set(activity_values) == {"recruitment"} and TEAM_RECRUITMENT.search(
        "\n".join(part["text"] for part in parts if part["source_part"] == "caption")
    ) else _classified_values(parts, TOPIC_RULES, _contains_word)
    topic_ids = sorted(topic_values)
    for topic_id, hits in topic_values.items():
        evidence.extend({
            **item,
            "field": "topic_ids",
            "rule_id": f"topic.{topic_id}.keyword",
        } for item in hits)

    skill_values = _skills(parts)
    skill_ids = sorted(skill_values)
    for hits in skill_values.values():
        evidence.extend(hits)

    start_candidates = _date_candidates(parts, "start", ("date", "on"), raw_post.get("posted_at"))
    deadline_candidates = _date_candidates(
        parts, "deadline", DEADLINE_LABELS, raw_post.get("posted_at")
    )
    support_end = None
    if kind == "event" and re.search(r"\bworkshop schedule\b", caption, re.I) and re.search(r"\brequired to participate in the competition\b", caption, re.I):
        schedule_dates = []
        for line in caption.splitlines():
            if re.search(r"\bworkshop\s+\d+\b|\bcase competition on\b", line, re.I):
                schedule_dates.extend(_date_candidates([{"text": line, "source_part": "caption", "media_position": None}], "start", (), raw_post.get("posted_at")))
        if len({item[0] for item in schedule_dates}) >= 3:
            ordered = sorted(schedule_dates, key=lambda item: item[0])
            start_candidates = [ordered[0]]
            support_end = ordered[-1]
    numbered_days = _numbered_days(parts, raw_post.get("posted_at")) if kind == "event" and not support_end else None
    if numbered_days and {item[0] for item in start_candidates} <= {day[0] for day in numbered_days}:
        start_candidates, support_end = [numbered_days[0]], numbered_days[-1]
    if kind == "event" and not support_end:
        for part in parts:
            for line in part["text"].splitlines():
                match = re.search(r"\b(Jan\w*|Feb\w*|Mar\w*|Apr\w*|May|Jun\w*|Jul\w*|Aug\w*|Sep\w*|Oct\w*|Nov\w*|Dec\w*)\s+(\d{1,2})(?:st|nd|rd|th)?\s*[-–—]\s*(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2})\b)?", line, re.I)
                if not match or any(label in line.casefold() for label in DEADLINE_LABELS):
                    continue
                try:
                    month = datetime.strptime(match[1][:3].title(), "%b").month
                    year = int(match[4]) if match[4] else next((int(item[0][:4]) for item in start_candidates if item[1] == part and item[0][5:10] == f"{month:02d}-{int(match[2]):02d}"), None)
                    if year is None:
                        continue
                    first = datetime(year, month, int(match[2])).date().isoformat()
                    last = datetime(year, month, int(match[3])).date().isoformat()
                except ValueError:
                    continue
                if first < last and all(item[0] in {first, last} for item in start_candidates):
                    start_candidates = [(first, part, line.strip(), match.group(0))]
                    support_end = (last, part, line.strip(), match.group(0))
                break
            if support_end:
                break
    if student_support:
        support_ends = [item for item in start_candidates if re.search(
            r"\b(?:until|through|ends? on|available (?:until|through)|last (?:session|day))\s+" + re.escape(item[3]), item[2], re.I)]
        if len(support_ends) == 1:
            support_end = support_ends[0]
            start_candidates = [item for item in start_candidates if item[0] != support_end[0]]
    conflicts = []
    if len(start_candidates) > 1:
        conflicts.append("Multiple distinct event dates were found; start date left unset.")
        start_candidate = None
    else:
        start_candidate = start_candidates[0] if start_candidates else None
    if len(deadline_candidates) > 1:
        conflicts.append("Multiple distinct deadline dates were found; deadline left unset.")
        deadline_candidate = None
    else:
        deadline_candidate = deadline_candidates[0] if deadline_candidates else None

    for field, candidate in (
        ("start_date", start_candidate),
        ("end_date", support_end),
        ("deadline_date", deadline_candidate),
    ):
        if candidate:
            value, part, source_text, _date_text = candidate
            evidence.append({
                "field": field,
                "candidate_value": value,
                "evidence_text": source_text,
                "source_part": part["source_part"],
                "media_position": part["media_position"],
                "rule_id": f"date.{field}." + ("relative_to_posted_at" if _date_text == "relative_to_posted_at" else "explicit_full_date" if DATE_PATTERN.search(_date_text) else "year_from_posted_at"),
            })

    prerequisite = _prerequisite_session(parts)
    location_candidates = []
    for part in parts:
        for match in LOCATION_PATTERN.finditer(part["text"]):
            value = re.split(r"\s+(?:📅|📆|\bwhen\s*:|\bdate\s*:|\btime\s*:)", match.group(1), maxsplit=1, flags=re.I)[0].strip().rstrip(".,;")
            value = re.sub(r"^where\s*:\s*", "", value, flags=re.I).strip()
            if SHORT_DATE_PATTERN.search(value) and "|" in value:
                value = value.rsplit("|", 1)[-1].strip()
            value = _clean_location(value)
            if value:
                location_candidates.append((value, part, match.group(0).strip()))
    if not location_candidates:
        for part in parts:
            match = re.search(r"(?im)^\s*(?:location|venue|where)\s*[:📍]*\s*\n\s*([^\n]+)", part["text"])
            if match:
                value = _clean_location(match[1])
                if value and not SHORT_DATE_PATTERN.search(value) and not re.fullmatch(r"\d{1,2}\s+(?:Jan\w*|Feb\w*|Mar\w*|Apr\w*|May|Jun\w*|Jul\w*|Aug\w*|Sep\w*|Oct\w*|Nov\w*|Dec\w*)", value, re.I):
                    location_candidates.append((value, part, match.group(0).strip()))
    if not location_candidates:
        # A room beside a required preparation session is not the venue of the activity.
        location_candidates = [] if prerequisite else _named_places(parts)
    def location_key(value):
        return re.sub(r"\b([A-Z]{2,3})[ -]*(\d{2,4}[A-Z]?)\b", r"\1\2", value, flags=re.I).casefold()
    caption_locations = [item for item in location_candidates if item[1]["source_part"] == "caption"]
    unique_locations = {location_key(item[0]): item for item in (caption_locations or location_candidates)}
    location = None
    if len(unique_locations) == 1:
        location, part, source_text = next(iter(unique_locations.values()))
        evidence.append({
            "field": "location",
            "candidate_value": location,
            "evidence_text": source_text,
            "source_part": part["source_part"],
            "media_position": part["media_position"],
            "rule_id": "location.explicit_label",
        })
    elif len(unique_locations) > 1:
        conflicts.append("Different labeled locations were found; location left unset.")

    format_rules = {
        "online": ("online", "virtual", "zoom", "microsoft teams", "webinar", "discord server", "voice channel"),
        "in_person": ("in person", "on campus", "in-person"),
        "hybrid": ("hybrid",),
    }
    format_parts = [{**part, "text": "\n".join(line for line in part["text"].splitlines() if not re.search(r"\boptional\b[^.!?\n]*\b(?:after[- ]party|reception)\b", line, re.I))} for part in parts]
    # Registering online says nothing about where the activity is held.
    format_parts = [{**part, "text": re.sub(
        r"\b(?:register|sign up|apply|rsvp|tickets?(?: available)?|available) online\b|\bonline (?:form|registration|application|tickets?)\b",
        " ", part["text"], flags=re.I)} for part in format_parts]
    if prerequisite:
        # "In-person or virtual" describes the preparation sessions, not the activity itself.
        format_parts = []
    format_values = _classified_values(format_parts, format_rules)
    format_id = next(iter(format_values)) if len(format_values) == 1 else "unknown"
    hybrid_line = None if prerequisite else next((line for line in combined_text.splitlines() if re.search(r"\bin[ -]person\b", line, re.I) and re.search(r"\b(?:online|virtual|zoom)\b", line, re.I)), None)
    # "Simulation: Online" beside "Networking Gala: Seeley Hall" is one activity held in two ways.
    if not hybrid_line and set(format_values) == {"online"} and any(ONLINE_PART.search(line) for line in combined_text.splitlines()):
        hybrid_line = next((line for line in combined_text.splitlines() if VENUE_PART.search(line)), None)
    if not hybrid_line and set(format_values) == {"online"}:  # "Catalyst Centre or Zoom"
        hybrid_line = next((item[2] for item in unique_locations.values()
                            if re.search(r"\S+ (?:or|/) (?:online|virtual|zoom)\b", item[0], re.I)
                            and not re.match(ONLINE_VENUE.pattern, item[0], re.I)), None)
    if hybrid_line:
        format_id = "hybrid"
        evidence.extend(_evidence(parts, lambda line: line == hybrid_line, "format", "hybrid", "format.explicit_hybrid"))
    elif len(format_values) > 1:
        conflicts.append("Conflicting event formats were found.")
    elif not format_values:
        # A venue already says how people attend, even when no line says "in person".
        venues = [item for item in unique_locations.values()]
        online = [item for item in venues if ONLINE_VENUE.search(item[0])]
        tour = None if venues else next(((None, part, line.strip()) for part in parts for line in part["text"].splitlines()
                                         if re.search(r"\b(?:lab|office|hq) tours?\b|\btour\b.{0,40}\b(?:office|hq|headquarters)\b", line, re.I)
                                         and not ONLINE_VENUE.search(line)), None)
        if venues or tour:
            source = (venues or [tour])[0]
            if not online or tour:
                format_id = "in_person"
            elif all(re.fullmatch(rf"(?:{ONLINE_VENUE.pattern}|via|through|on|link|\W)+", item[0], re.I) for item in venues):
                format_id = "online"
            elif len(online) < len(venues) or any(re.search(r"\b(?:or|and)\b|[/&]", item[0], re.I) for item in online):
                format_id = "hybrid"
            if format_id != "unknown":
                evidence.append({"field": "format", "candidate_value": format_id, "evidence_text": source[2],
                                 "source_part": source[1]["source_part"], "media_position": source[1]["media_position"],
                                 "rule_id": "format.venue"})
    for format_value, hits in format_values.items():
        evidence.extend({
            **item,
            "field": "format",
            "rule_id": f"format.{format_value}.keyword",
        } for item in hits)

    registration_url = None
    url_candidates = _url_candidates(parts)
    # A labelled booking/registration URL is more specific than a general information page.
    action_urls = [item for item in url_candidates if re.search(
        r"\b(?:book (?:your |an? )?appointment|register(?: now| here)?|apply(?: now| here)?|sign[ -]?up)\s*[:–-]",
        item[2], re.I)]
    if action_urls:
        url_candidates = action_urls
    if len({item[0] for item in url_candidates}) == 1:
        registration_url, part, source_text = url_candidates[0]
        evidence.append({
            "field": "registration_url",
            "candidate_value": registration_url,
            "evidence_text": source_text,
            "source_part": part["source_part"],
            "media_position": part["media_position"],
            "rule_id": "registration_url.decoded_qr" if source_text.startswith("Decoded QR code:") else "registration_url.explicit_url",
        })
    elif len({item[0] for item in url_candidates}) > 1:
        conflicts.append("Multiple URLs were found; registration link left unset.")

    eligibility_terms = ("open to", "open exclusively to", "for the undergraduate students in", "designed specifically for students in", "groups of more than", "must submit a proposal", "eligibility", "must be", "only for", "restricted to", "members only", "exclusive to", "get priority", "required to participate", "ticket price", "entry fee", "spots per shift")
    eligibility_note = None
    eligibility_hits = []
    for part in parts:
        for line in part["text"].splitlines():
            if _contains_any(line, eligibility_terms) and not (prerequisite and PREREQUISITE_SESSION.search(line)):
                eligibility_note = line.strip()
                eligibility_hits.append((part, line.strip()))
    if prerequisite:
        eligibility_note = prerequisite[1]
        eligibility_hits.append((prerequisite[0], prerequisite[1]))
    if len({item[1] for item in eligibility_hits}) == 1 and eligibility_hits:
        part, line = eligibility_hits[0]
        evidence.append({
            "field": "eligibility_note",
            "candidate_value": eligibility_note,
            "evidence_text": line,
            "source_part": part["source_part"],
            "media_position": part["media_position"],
            "rule_id": "eligibility.explicit_phrase",
        })
    elif len({item[1] for item in eligibility_hits}) > 1:
        eligibility_note = "\n".join(dict.fromkeys(item[1] for item in eligibility_hits))
        for part, line in eligibility_hits:
            evidence.append({"field": "eligibility_note", "candidate_value": eligibility_note,
                             "evidence_text": line, "source_part": part["source_part"],
                             "media_position": part["media_position"], "rule_id": "eligibility.explicit_statements"})

    beginner_level = "unknown"
    beginner_terms = ("beginner-friendly", "no experience required", "no experience needed", "no prior experience needed", "no prior experience is required", "no coding or advanced math required")
    prerequisite_terms = ("prerequisite", "prior experience required", "experience required")
    if _contains_any(folded_text, beginner_terms):
        beginner_level = "beginner_friendly"
    elif _contains_any(folded_text, prerequisite_terms):
        beginner_level = "prerequisites_required"
    if beginner_level != "unknown":
        matching_line = next(
            line.strip() for line in combined_text.splitlines()
            if _contains_any(line, beginner_terms if beginner_level == "beginner_friendly" else prerequisite_terms)
        )
        part = next(part for part in parts if matching_line in part["text"])
        evidence.append({
            "field": "beginner_level",
            "candidate_value": beginner_level,
            "evidence_text": matching_line,
            "source_part": part["source_part"],
            "media_position": part["media_position"],
            "rule_id": f"beginner_level.explicit_phrase",
        })

    activity_values = sorted(activity_values)
    skills_values = sorted(skill_values)
    start_date = start_candidate[0] if start_candidate else None
    deadline_date = deadline_candidate[0] if deadline_candidate else None
    if start_date:
        start_date_text = start_candidate[2]
    else:
        start_date_text = None
    missing_fields = []
    if not title_is_candidate:
        missing_fields.append("title")
    if kind == "event" and start_date is None:
        missing_fields.append("start_date")
    registration_requested = bool(REGISTRATION_REQUEST_PATTERN.search(combined_text))
    if (
        registration_requested
        and registration_url is None
        and not _contains_any(folded_text, ("link in bio", "link in our bio"))
    ):
        missing_fields.append("registration_url")

    role_lines = []
    if kind == "ongoing_opportunity":
        for part in parts:
            role_section = re.search(r"(?:accepting applications for|recruiting for the following positions|hiring for the following roles|available positions|open positions|recruitment for (?:\w+ )?departments|we are hiring(?: for)?|we[’']re hiring(?: for)?|we[’']re looking for)\s*[:!]\s*\n+([\s\S]+)", part["text"], re.I)
            if not role_section:
                continue
            for line in role_section[1].splitlines():
                clean_line = re.sub(r"^[^\w(]+", "", line).strip()
                if not clean_line:
                    if role_lines:
                        break
                    continue
                if not (re.search(r"\bdepartments\s*:", role_section[0].splitlines()[0], re.I) and re.fullmatch(r"[A-Za-z][A-Za-z &/-]{1,40}", clean_line) or re.fullmatch(r"(?:\(?\s*(?:x\s*\d+|\d+\s*x)\s*\)?\s*[A-Za-z][A-Za-z &/’-]{1,60}|[A-Za-z][A-Za-z &/’-]{1,60}\s*\(\d+\)|(?:VP|Vice President|Director of [A-Za-z &/-]+|[A-Za-z][A-Za-z &/-]{1,50}(?:Analyst|Associate|Coordinator|Representative|Reps|Director|Lead|Secretary|Executive|Manager|Designer|Photographer|Assistant))[^.!?\n]{0,20})", clean_line, re.I)):
                    break
                if clean_line not in role_lines:
                    role_lines.append(clean_line)
    support_schedule = hybrid_line if format_id == "hybrid" and hybrid_line and "|" in hybrid_line else None
    if support_schedule:
        evidence.extend(_evidence(parts, lambda line: line == hybrid_line, "time_commitment", support_schedule, "time.hybrid_schedule"))
    if support_end and start_date and support_end[0] != start_date and start_candidate[2] == support_end[2]:
        for part in parts:
            day_rows = []
            for line in part["text"].splitlines():
                dates = _date_candidates([{**part, "text": line}], "start", (), raw_post.get("posted_at"))
                if len(dates) != 1 or not start_date <= dates[0][0] <= support_end[0]:
                    continue
                try:
                    if clock_range(line, dates[0][0]):
                        day_rows.append(line.strip())
                except ValueError:
                    continue
            if len(day_rows) >= 2:
                support_schedule = "\n".join(day_rows)
                evidence.extend(_evidence(parts, lambda line: line.strip() in day_rows, "time_commitment", support_schedule, "time.multi_day_schedule"))
                break
        line = support_end[2]
        try:
            daily_hours = clock_range(line, start_date)
        except ValueError:
            daily_hours = None
        if daily_hours:
            support_schedule = line
            evidence.extend(_evidence(parts, lambda text: text.strip() == line, "time_commitment", line, "time.multi_day_schedule"))
    if student_support:
        for part in parts:
            for line in part["text"].splitlines():
                match = re.search(r"\b(?:every\s+)?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)s?\s+(?:from\s+)?(\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)\s*(?:[-–—]|to)\s*(\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)", line, re.I)
                if match:
                    support_schedule = f"{match[1].title()}s {match[2].strip()} – {match[3].strip()}"
                    evidence.append({"field": "time_commitment", "candidate_value": support_schedule,
                                     "evidence_text": line.strip(), "source_part": part["source_part"],
                                     "media_position": part["media_position"], "rule_id": "support.weekly_hours"})
                    break
            if support_schedule:
                break
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    opportunity_id = f"club_{hashlib.sha256(raw_post['source_post_id'].encode()).hexdigest()[:16]}"
    ccr_status = "not_stated"
    ccr_match = next(((part, line.strip()) for part in parts for line in part["text"].splitlines()
                      if re.search(r"\b(?:counts? towards? CCR|CCR (?:eligible|recognized|recognised|credit)|CCR[- ]eligible)\b", line, re.I)
                      and not re.search(r"\b(?:not|no)\b.{0,20}\bCCR\b", line, re.I)), None)
    if ccr_match:
        ccr_status = "yes"
        part, line = ccr_match
        evidence.append({"field": "ccr_status", "candidate_value": ccr_status, "evidence_text": line,
                         "source_part": part["source_part"], "media_position": part["media_position"],
                         "rule_id": "ccr.explicit_recognition"})
    opportunity = {
        "opportunity_id": opportunity_id,
        "kind": kind,
        "title": title,
        "organizer_id": raw_post["organizer_id"],
        "source_url": raw_post["source_url"],
        "source_post_id": raw_post["source_post_id"],
        "source_post_ids": [raw_post["source_post_id"]],
        "description": description,
        "responsibilities": "\n".join(role_lines) or None,
        "time_commitment": support_schedule,
        "compensation_status": "not_stated",
        "ccr_status": ccr_status,
        "activity_type_ids": activity_values,
        "topic_ids": topic_ids,
        "skill_ids": skills_values,
        "beginner_level": beginner_level,
        "eligibility_note": eligibility_note,
        "format": format_id,
        "location": location,
        "start_at": None,
        "end_at": None,
        "deadline_at": None,
        "timezone": "America/Toronto",
        "date_precision": "date" if start_date else "unknown",
        "start_date": start_date,
        "end_date": support_end[0] if support_end else None,
        "deadline_date": deadline_date,
        "start_precision": "date" if start_date else "unknown",
        "end_precision": "date" if support_end else "unknown",
        "deadline_precision": "date" if deadline_date else "unknown",
        "start_date_text": start_date_text,
        "end_date_text": support_end[2] if support_end else None,
        "deadline_date_text": deadline_candidate[2] if deadline_date else None,
        "verified_at": now,
        "review_status": "needs_review",
        "classification_reasons": [RULE_VERSION],
        "registration_url": registration_url,
        "source_updated_at": None,
        "content_revision": 1,
        "change_pending": False,
    }

    if role_lines:
        evidence.extend(_evidence(parts, lambda line: any(role in line for role in role_lines), "responsibilities", opportunity["responsibilities"], "recruitment.explicit_roles"))
    # Keep clocks attached to a known local calendar date. No invented midnight
    # is used for date-only records, and deadline clocks are parsed separately.
    if start_date and not (support_end and support_end[0] != start_date):
        ranges = []
        starts = []
        clock_errors = []
        for part in parts:
            for line in part["text"].splitlines():
                if re.search(r"\b(?:check[ -]?in|meetup|commute|arrive)\s+(?:time|at|by)\b", line, re.I) and not SHORT_DATE_PATTERN.search(line):
                    continue
                if re.search(r"\b(?:prep(?:aration)? sessions?|attend one)\b", combined_text, re.I) and line.strip() != (start_date_text or "").strip():
                    continue
                if any(label in line.casefold() for label in DEADLINE_LABELS):
                    continue
                if re.search(r"\boptional\b[^.!?\n]*\b(?:after[- ]party|reception)\b", line, re.I):
                    continue
                try:
                    parsed = clock_range(normalize_date_spacing(line) if part["source_part"] in {"image_ocr", "video_ocr"} else line, start_date)
                    if re.search(r"\bshift\s+1\s*:", line, re.I) and re.search(r"\bshift\s+2\s*:", line, re.I):
                        shifts = [clock_range(segment, start_date) for segment in line.split("|")]
                        if all(shifts):
                            parsed = (min(shift[0] for shift in shifts), max(shift[1] for shift in shifts))
                            opportunity["time_commitment"] = line.strip()
                            evidence.append({"field": "time_commitment", "candidate_value": line.strip(), "evidence_text": line.strip(), "source_part": part["source_part"], "media_position": part["media_position"], "rule_id": "time.shift_schedule"})
                    if format_id == "hybrid" and re.search(r"\bin[ -]person\b", line, re.I) and re.search(r"\b(?:online|virtual)\b", line, re.I):
                        variants = [clock_range(segment, start_date) for segment in line.split("|")]
                        variants = [variant for variant in variants if variant]
                        if len(variants) >= 2:
                            parsed = (min(variant[0] for variant in variants), max(variant[1] for variant in variants))
                except ValueError as error:
                    clock_errors.append((part, line.strip(), str(error)))
                    continue
                if parsed:
                    ranges.append((parsed, part, line.strip()))
                elif re.search(r"\btime\s*:|⏰|🕒|🕑", line, re.I) or line.strip() == (start_date_text or "").strip():
                    try:
                        exact_start = deadline_clock(line, start_date)
                    except ValueError as error:
                        clock_errors.append((part, line.strip(), str(error)))
                    else:
                        if exact_start:
                            starts.append((exact_start, part, line.strip()))
        caption_ranges = [item for item in ranges if item[1]["source_part"] == "caption"]
        caption_starts = [item for item in starts if item[1]["source_part"] == "caption"]
        # An explicit correction supersedes the prior clock even if it is printed in the caption.
        corrected_ranges = [item for item in caption_ranges if re.search(r"\b(?:correction|corrected time|updated time)\b", item[2], re.I)]
        if corrected_ranges and len({item[0] for item in corrected_ranges}) == 1:
            caption_ranges = corrected_ranges
            caption_starts = []
        relevant_errors = [(line, error) for part, line, error in clock_errors
                           if part["source_part"] == "caption" or not (caption_ranges or caption_starts)]
        if relevant_errors:
            conflicts.extend(f"Clock time needs confirmation: {error}" for _, error in relevant_errors)
            opportunity["start_date_text"] = " | ".join(dict.fromkeys(
                [start_date_text] + [line for line, _ in relevant_errors]))
            ranges, starts = [], []
            caption_ranges, caption_starts = [], []
        ranges = caption_ranges or ranges
        if len({item[0] for item in ranges}) == 1:
            (start_at, end_at), part, line = ranges[0]
            opportunity.update(start_at=start_at, end_at=end_at, end_date=start_date,
                               start_precision="datetime", end_precision="datetime", date_precision="datetime",
                               start_date_text=(start_date_text or "") + " | " + line, end_date_text=line)
            for field, value in (("start_at", start_at), ("end_at", end_at)):
                evidence.append({"field": field, "candidate_value": value, "evidence_text": line,
                                 "source_part": part["source_part"], "media_position": part["media_position"],
                                 "rule_id": "time.explicit_range"})
        elif len({item[0] for item in ranges}) > 1:
            component_ranges = [item for item in caption_ranges if re.search(r"\b(?:lab|panel|market|performance night)\s*:", item[2], re.I)]
            if len(component_ranges) >= 2 and len({item[0] for item in component_ranges}) >= 2:
                first = min(component_ranges, key=lambda item: item[0][0])
                last = max(component_ranges, key=lambda item: item[0][1])
                schedule = "\n".join(dict.fromkeys(item[2] for item in component_ranges))
                opportunity.update(start_at=first[0][0], end_at=last[0][1], end_date=start_date,
                                   start_precision="datetime", end_precision="datetime", date_precision="datetime",
                                   start_date_text=first[2], end_date_text=last[2], time_commitment=schedule)
                for field, item in (("start_at", first), ("end_at", last)):
                    evidence.append({"field": field, "candidate_value": opportunity[field], "evidence_text": item[2],
                                     "source_part": "caption", "media_position": None, "rule_id": "time.component_schedule"})
                evidence.extend(_evidence(parts, lambda line: line.strip() in schedule.splitlines(), "time_commitment", schedule, "time.component_schedule"))
            else:
                conflicts.append("Multiple distinct event time ranges were found.")
        elif starts:
            starts = caption_starts or starts
            if len({item[0] for item in starts}) == 1:
                value, part, line = starts[0]
                opportunity.update(start_at=value, start_precision="datetime", date_precision="datetime",
                                   start_date_text=(start_date_text or "") + " | " + line)
                evidence.append({"field": "start_at", "candidate_value": value, "evidence_text": line,
                                 "source_part": part["source_part"], "media_position": part["media_position"],
                                 "rule_id": "time.explicit_start"})
            else:
                conflicts.append("Multiple distinct event start times were found.")
        # The day is on the poster and the hour in the caption, or the other way round.
        if kind == "event" and not opportunity["start_at"] and not conflicts and not relevant_errors:
            clocks = []
            for part in parts:
                for line in part["text"].splitlines():
                    clocks += [(token[0], part, line.strip()) for token in re.finditer(r"\b\d{1,2}(?::\d{2})?\s?[ap]\.?m\b", line, re.I)
                               if not any(label in line.casefold() for label in DEADLINE_LABELS)
                               and not re.search(r"\b(?:check[ -]?in|meetup|arrive|commute|doors|until|before|optional)\b", line, re.I)]
            if len({re.sub(r"[\s.]", "", item[0]).casefold() for item in clocks}) == 1 and all(
                    item[1]["source_part"] != start_candidate[1]["source_part"] for item in clocks):
                token, part, line = clocks[0]
                try:
                    value = deadline_clock(token, start_date)
                except ValueError:
                    value = None
                if value:
                    opportunity.update(start_at=value, start_precision="datetime", date_precision="datetime",
                                       start_date_text=(start_date_text or "") + " | " + line)
                    evidence.append({"field": "start_at", "candidate_value": value, "evidence_text": line,
                                     "source_part": part["source_part"], "media_position": part["media_position"],
                                     "rule_id": "time.combined_with_date"})
    if deadline_candidate:
        value, part, line, _ = deadline_candidate
        try:
            exact = deadline_clock(normalize_date_spacing(line) if part["source_part"] in {"image_ocr", "video_ocr"} else line, value)
        except ValueError as error:
            conflicts.append(f"Deadline time needs confirmation: {error}")
        else:
            if not exact:
                alternate_times = {}
                for alternate in parts:
                    if alternate["source_part"] not in {"image_ocr", "video_ocr"}:
                        continue
                    for date, source, date_line, _ in _date_candidates([alternate], "deadline", DEADLINE_LABELS, raw_post.get("posted_at")):
                        if date != value:
                            continue
                        try:
                            alternate_exact = deadline_clock(normalize_date_spacing(date_line), date)
                        except ValueError:
                            continue
                        if alternate_exact:
                            alternate_times[alternate_exact] = (source, date_line)
                if len(alternate_times) == 1:
                    exact, (part, line) = next(iter(alternate_times.items()))
                elif len(alternate_times) > 1:
                    conflicts.append("Multiple distinct deadline times were found.")
            if exact:
                opportunity.update(deadline_at=exact, deadline_precision="datetime")
                evidence.append({"field": "deadline_at", "candidate_value": exact, "evidence_text": line,
                                 "source_part": part["source_part"], "media_position": part["media_position"],
                                 "rule_id": "time.explicit_deadline"})

    official = verified_official_activity(raw_post)
    if opportunity["kind"] == "ongoing_opportunity" and official.get("open_enrollment") and not opportunity.get("deadline_date"):
        opportunity["registration_url"] = official["registration_url"]
        evidence.append({"field": "registration_url", "candidate_value": official["registration_url"],
                         "evidence_text": official["evidence_text"], "source_part": "official_web",
                         "source_url": official["source_url"], "media_position": None,
                         "rule_id": "registration_url.verified_open_enrollment"})
    return {
        "draft_id": _draft_id(raw_post["source_post_id"]),
        "opportunity": opportunity,
        "evidence": evidence,
        "missing_fields": missing_fields,
        "conflicts": conflicts,
        "exclusion_reason": None,
        "created_at": now,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate an offline opportunity draft.")
    parser.add_argument("--post-id", required=True, help="Collected Instagram post ID")
    arguments = parser.parse_args()
    post_path = DATA_DIR / f"{arguments.post_id}.json"
    raw_post = json.loads(post_path.read_text(encoding="utf-8"))
    from src.opportunities.triage import reprocess
    report = reprocess(DATA_DIR)
    print(json.dumps(next(item for item in report["records"] if item["source_post_id"] == raw_post["source_post_id"]), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
