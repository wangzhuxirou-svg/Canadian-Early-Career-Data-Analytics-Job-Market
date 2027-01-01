"""Recognize one posting across JSearch IDs and correct its public location."""

import base64
import binascii
import re
import unicodedata
from datetime import datetime
from urllib.parse import unquote, urlsplit

from config.settings import MONTREAL_METRO_CITIES, OLD_POSTING_DAYS, STATED_PLACES, TORONTO_GTA_CITIES

POSTING_ID = re.compile(rb'([A-Za-z0-9+/_-]{22}==):')
# Match a place only where a title states a location, so that "French Speakers",
# "Paris, Ontario" or "US Equities" remain in the Canadian sample.
FOREIGN_PLACE = re.compile(
    r'\bNYC\b|\bParis(?=\s*\(H/F)|\bNew York City\b|\bNew York,\s*(?:NY|USA?)\b'
    r'|(?:\bin\s+|,\s*|\(\s*|\s[-–—|]\s*)'
    r'(?:United States|USA|United Kingdom|UK|Ireland|France|Germany|Spain|Italy|Netherlands|Poland'
    r'|India|Pakistan|Bangladesh|Philippines|Singapore|Hong Kong|China|Japan|Australia|Brazil|Mexico'
    r'|Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho'
    r'|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota'
    r'|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York'
    r'|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina'
    r'|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming)\b',
    re.I,
)
CANADIAN_PLACE = re.compile(
    r'\b(?:Canada|Canadian|Toronto|Montr[eé]al|Vancouver|Ottawa|Calgary|Edmonton|Winnipeg|Halifax'
    r'|Ontario|Qu[eé]bec|British Columbia|Alberta|Manitoba|Saskatchewan|Nova Scotia|New Brunswick)\b',
    re.I,
)
# A text that also speaks of the United States does not prove a Canadian job.
UNITED_STATES = re.compile(r'\bUnited States\b|\bUSA\b|\bU\.S\.|\b(?-i:US)\b|\b401\s?\(?k\b', re.I)


# A labelled work location in a description, such as "Location: Green Campus, Poissy, FR".
LABELLED_LOCATION = re.compile(
    r'^[ \t]*(?:[Jj]ob |[Ww]ork )?(?:L|l)ocation\s*:\s*(.{3,80}?,\s*(?:FR|DE|GB|UK|US|USA|IE|ES|IT|NL|PL|SG|AU|BR|MX'
    r'|France|Germany|United Kingdom|United States|Ireland|Spain|Italy|Netherlands|Poland'
    r'|India|Singapore|Australia|Brazil|Mexico)\b)', re.M | re.S,
)
EMPLOYER_SUFFIX = re.compile(r'\b(?:inc|incorporated|ltd|limited|corp|corporation|llc|llp|lp|co|company)$')
# Share of words that copies of one description have in common; sites reformat the text.
SAME_DESCRIPTION = 0.9
# A long text this similar is the same opening even under another employer spelling or title.
# Sister postings for different languages share about 95%.
IDENTICAL_DESCRIPTION, LONG_DESCRIPTION = 0.97, 100
PAST_SEASON = re.compile(r'\b(?:spring|summer|fall|autumn|winter)\s+(20\d\d)\b', re.I)


def outside_canada(title: object, description: object = None) -> bool:
    if isinstance(title, str) and CANADIAN_PLACE.search(title):
        return False
    if isinstance(title, str) and FOREIGN_PLACE.search(title):
        return True
    location = LABELLED_LOCATION.search(description) if isinstance(description, str) else None
    return bool(location) and not CANADIAN_PLACE.search(location[1])


def in_canada(country: object, title: object, description: object = None) -> bool:
    """Use the stated country, or the posting's own words when the job site left it blank."""
    if isinstance(country, str) and country.strip():
        return country.strip().upper() in {'CA', 'CAN', 'CANADA'}
    if isinstance(title, str) and CANADIAN_PLACE.search(title):
        return True
    return (isinstance(description, str) and bool(CANADIAN_PLACE.search(description))
            and not FOREIGN_PLACE.search(description) and not UNITED_STATES.search(description))


def past_season(title: object, posted: object) -> bool:
    """Tell whether a title names only work terms of a year before the posting date."""
    years = [int(year) for year in PAST_SEASON.findall(title)] if isinstance(title, str) else []
    return bool(years) and str(posted)[:4].isdigit() and max(years) < int(str(posted)[:4])


def clean_employer(name: object) -> str | None:
    """Drop page text that job sites leave in the employer field."""
    if not isinstance(name, str):
        return None
    name = re.split(r'\s*This link will open\b', name)[0].strip()
    return None if not name or re.match(r'Posting Date\b', name, re.I) else name


def _place(name: str) -> str:
    plain = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', plain.casefold()).split())


MONTREAL_PLACES = {_place(city) for city in MONTREAL_METRO_CITIES}
GTA_PLACES = {_place(city) for city in TORONTO_GTA_CITIES}


def market_area(province: str | None, city: str | None) -> str:
    """Return a region only when the source location supports it."""
    if city and province in {None, 'QC'} and _place(city) in MONTREAL_PLACES:
        return 'Montreal Metro'
    if city and province in {None, 'ON'} and _place(city) in GTA_PLACES:
        return 'Toronto GTA'
    if city is None and province in {None, 'ON', 'QC'}:
        return 'Unknown'
    return 'Other Canada'


# Organizations named after a place say nothing about where the job is.
PLACE_IN_NAME = re.compile(
    r'\b(?:bank of montreal|banque de montreal|toronto dominion|toronto metropolitan university'
    r'|(?:university|universite|city|ville) (?:of|de) \w+|universite laval|\w+ university(?! of\b))\b'
)


def stated_area(title: object, url: object, employer: object = None, province: str | None = None) -> str:
    """Return the one region that a title and job link name, for a job without a usable location."""
    text = ' '.join([
        _place(title) if isinstance(title, str) else '',
        _place(unquote(urlsplit(url).path)) if isinstance(url, str) else '',
    ])
    if isinstance(employer, str) and (name := _place(employer)):
        text = re.sub(rf'\b{re.escape(name)}\b', ' ', text)
    text = PLACE_IN_NAME.sub(' ', text)
    found = {area for area, places in STATED_PLACES.items()
             if any(re.search(rf'\b{_place(place)}\b', text) for place in places)}
    if len(found) != 1:
        return 'Unknown'
    area = found.pop()
    return 'Unknown' if (province, area) in {('ON', 'Montreal Metro'), ('QC', 'Toronto GTA')} else area


def posting_id(source_job_id: str | None) -> str | None:
    """Return the stable part of a JSearch ID; the remainder changes with each search."""
    try:
        decoded = base64.b64decode(
            (source_job_id or '') + '=' * (-len(source_job_id or '') % 4), altchars=b'-_', validate=True,
        )
    except (binascii.Error, ValueError):
        return None
    match = POSTING_ID.match(decoded)
    return match[1].decode('ascii') if match else None


def _title(row: dict) -> str:
    return ' '.join(unicodedata.normalize('NFKC', row['job_title']).casefold().split())


def _identities(row: dict) -> list[tuple]:
    title = _title(row)
    identities = [('key', row['job_key'])]
    if stable_id := posting_id(row['source_job_id']):
        identities.append(('posting', stable_id, title))
    if row['source_url']:
        identities.append(('url', row['source_url'], title))
    return identities


def _opening(row: dict) -> tuple | None:
    """Return the title and employer that copies on several job sites share."""
    employer = _place(row['employer_name'] or '')
    while (shorter := EMPLOYER_SUFFIX.sub('', employer).strip()) != employer:
        employer = shorter
    return (re.sub(r'[\W_]+', ' ', _title(row)).strip(), employer) if employer else None


class _Copies:
    """One published opening with the cities and descriptions seen for it."""

    def __init__(self, kept: dict):
        self.kept, self.places, self.texts = kept, set(), []

    def add(self, place: str | None, words: frozenset) -> None:
        self.places |= {place} if place else set()
        self.texts += [words] if words else []

    def include(self, row: dict, place: str | None, words: frozenset, same_name: bool) -> bool:
        if _days_apart(self.kept, row) > OLD_POSTING_DAYS:
            return False
        if place and self.places:  # The same job in another city is another opening.
            if place not in self.places:
                return False
            if same_name:
                return True
        if not same_name and len(words) < LONG_DESCRIPTION:
            return False
        needed = SAME_DESCRIPTION if same_name else IDENTICAL_DESCRIPTION
        return any(len(words & text) >= needed * len(words | text) for text in self.texts if words)


def _days_apart(first: dict, second: dict) -> int:
    dates = [datetime.fromisoformat(row['posted_date'] or row['first_seen_at'][:10]) for row in (first, second)]
    return abs((dates[0] - dates[1]).days)


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def merge_postings(published: list[dict], latest: list[dict],
                   details: dict[str, tuple[str | None, str | None]] | None = None) -> tuple[list[dict], dict[str, str]]:
    """Keep one row per posting and map every source job ID to the row that represents it.

    The earliest published row keeps its job_key and first_seen_at, so saved
    jobs survive later releases. Later sightings only advance last_seen_at.
    With details (source job ID to city and description), copies of one opening on
    other job sites join too.
    """
    def order(row):
        return _time(row['first_seen_at']), row['job_key']

    rows, known, represented_by, openings, copies_of = [], {}, {}, {}, {}
    for row in [*sorted(published, key=order), *sorted(latest, key=order)]:
        identities = _identities(row)
        kept = next((known[key] for key in identities if key in known), None)
        city, description = (details or {}).get(row['source_job_id'], (None, None))
        place, words = _place(city) if city else None, frozenset(_place(description or '').split())
        opening = _opening(row)
        if kept is None and opening:
            kept = next((copy.kept for copy in openings.get(opening, ()) if copy.include(row, place, words, True)), None)
        if kept is None and words:
            kept = next((copy.kept for copy in copies_of.values() if copy.include(row, place, words, False)), None)
        if kept is None:
            kept = dict(row)
            rows.append(kept)
        else:
            kept['last_seen_at'] = max(kept['last_seen_at'], row['last_seen_at'], key=_time)
            if kept['market_area'] in {'unknown', 'other_canada'} and row['market_area'] != 'unknown':
                kept['market_area'] = row['market_area']
        for key in identities:
            known.setdefault(key, kept)
        copy = copies_of.setdefault(id(kept), _Copies(kept))
        copy.add(place, words)
        if copy not in openings.setdefault(opening, []):
            openings[opening].append(copy)
        represented_by[row['source_job_id']] = kept['source_job_id']
    return rows, represented_by
