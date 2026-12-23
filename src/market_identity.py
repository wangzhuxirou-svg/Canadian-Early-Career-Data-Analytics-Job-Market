"""Recognize one posting across JSearch IDs and correct its public location."""

import base64
import binascii
import re
import unicodedata
from datetime import datetime

from config.settings import MONTREAL_METRO_CITIES, TORONTO_GTA_CITIES

POSTING_ID = re.compile(rb'([A-Za-z0-9+/_-]{22}==):')
# Match a place only where a title states a location, so that "French Speakers",
# "Paris, Ontario" or "US Equities" remain in the Canadian sample.
FOREIGN_PLACE = re.compile(
    r'\bNYC\b|\bNew York City\b|\bNew York,\s*(?:NY|USA?)\b'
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


def outside_canada(title: object) -> bool:
    return isinstance(title, str) and bool(FOREIGN_PLACE.search(title)) and not CANADIAN_PLACE.search(title)


def market_area(province: str | None, city: str | None) -> str:
    """Return a region only when the source location supports it."""
    if city in MONTREAL_METRO_CITIES:
        return 'Montreal Metro'
    if city in TORONTO_GTA_CITIES:
        return 'Toronto GTA'
    if city is None and province in {None, 'ON', 'QC'}:
        return 'Unknown'
    return 'Other Canada'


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


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def merge_postings(published: list[dict], latest: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Keep one row per posting and map every source job ID to the row that represents it.

    The earliest published row keeps its job_key and first_seen_at, so saved
    jobs survive later releases. Later sightings only advance last_seen_at.
    """
    def order(row):
        return _time(row['first_seen_at']), row['job_key']

    rows, known, represented_by = [], {}, {}
    for row in [*sorted(published, key=order), *sorted(latest, key=order)]:
        identities = _identities(row)
        kept = next((known[key] for key in identities if key in known), None)
        if kept is None:
            kept = dict(row)
            rows.append(kept)
        else:
            kept['last_seen_at'] = max(kept['last_seen_at'], row['last_seen_at'], key=_time)
            if kept['market_area'] in {'unknown', 'other_canada'} and row['market_area'] != 'unknown':
                kept['market_area'] = row['market_area']
        for key in identities:
            known.setdefault(key, kept)
        represented_by[row['source_job_id']] = kept['source_job_id']
    return rows, represented_by
