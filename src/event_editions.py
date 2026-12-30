"""Seal a fixed event edition from externally verified, immutable live evidence.

Pure reference implementation: no network access, credentials, publication,
or object store binding. The release owner must supply a trusted store adapter.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
from typing import Protocol
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

UTC = timezone.utc
TORONTO = ZoneInfo("America/Toronto")
PIN_FIELDS = ("datasetVersion", "contractCommit", "archiveSha256", "bundleSha256", "inventorySha256")
TARGETS = ("staging", "production")
SEAL_WINDOW = timedelta(minutes=5)
MAX_HISTORY_EDITIONS = 4096
MAX_PUBLICATION_OBSERVATIONS = 20000
MAX_MEMBERS = 20000
MAX_DOCUMENT_BYTES = 1024 * 1024
VERSION = r"[1-9][0-9]*\.[0-9]+\.[0-9]+"
SHA = r"[a-f0-9]{64}"
COMMIT = r"[a-f0-9]{40}"
TIMESTAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"


class EditionError(ValueError):
    """Unsafe or incomplete evidence; do not publish an edition."""


def require(condition, message):
    if not condition:
        raise EditionError(message)


def match(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def valid_id(value):
    """Same ID/ack-key boundary as the website: UTF-8 bytes, no controls."""
    if not isinstance(value, str) or not value or value.strip().strip("\ufeff") != value:
        return False
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        return False
    try:
        return len(value.encode("utf-8")) <= 256
    except UnicodeEncodeError:
        return False


def validate_document_size(document):
    try:
        encoded = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise EditionError("Unserializable edition document") from exc
    require(len(encoded) <= MAX_DOCUMENT_BYTES, "Edition exceeds public endpoint size limit")

def instant(value):
    require(match(value, TIMESTAMP), "Canonical UTC seconds required")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise EditionError("Invalid UTC timestamp") from exc


def utc_seconds(value):
    """Round UP: do not admit an observation whose fractional second is unknown."""
    require(isinstance(value, datetime) and value.tzinfo is not None, "Trusted time must be timezone-aware")
    value = value.astimezone(UTC)
    if value.microsecond:
        value = (value + timedelta(seconds=1)).replace(microsecond=0)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def edition_date(edition_id):
    require(match(edition_id, r"\d{4}-\d{2}-\d{2}"), "Invalid edition ID")
    try:
        parsed = date.fromisoformat(edition_id)
    except ValueError as exc:
        raise EditionError("Invalid edition date") from exc
    require(parsed.weekday() in (0, 3), "Edition must be Monday or Thursday in Toronto")
    return parsed


def cutoff(edition_id):
    return datetime.combine(edition_date(edition_id), time.min, TORONTO).astimezone(UTC)


def edition_dates(start_id, end_id):
    current, end = edition_date(start_id), edition_date(end_id)
    require(current <= end, "Edition predates configured bootstrap")
    require((end - current).days <= MAX_HISTORY_EDITIONS * 3, "History exceeds supported bound; migrate without dropping admissions")
    while current <= end:
        yield current.isoformat()
        current += timedelta(days=3 if current.weekday() == 0 else 4)


def private_key(target, edition_id):
    require(target in TARGETS, "Unknown environment")
    edition_date(edition_id)
    return f"event-editions/v1/{target}/{edition_id}.json"


def public_path(edition_id):
    edition_date(edition_id)
    return f"/event-editions/v1/{edition_id}.json"


def validate_pin(pin):
    require(isinstance(pin, dict) and all(key in pin for key in PIN_FIELDS), "Incomplete source pin")
    minimal = {key: pin[key] for key in PIN_FIELDS}
    require(match(minimal["datasetVersion"], VERSION), "Invalid dataset version")
    require(match(minimal["contractCommit"], COMMIT), "Invalid contract commit")
    for key in PIN_FIELDS[2:]:
        require(match(minimal[key], SHA), "Invalid source digest")
    return minimal


def hash_bytes(raw):
    return sha256(raw).hexdigest()


def approved_ids(pin, receipt, archive_bytes, target, commit):
    """Verify actual receipt-bound approved ZIP and extract reviewed IDs only.

    The adapter must authenticate protected PR/handoff approval and actually
    retrieve receipt from the named target, not accept user-provided JSON.
    This additional digest/target check is independent of that authorization.
    """
    pin = validate_pin(pin)
    require(target in TARGETS and receipt.get("target") == target, "Wrong receipt target")
    require(match(commit, COMMIT) and receipt.get("codeCommit") == commit, "Wrong deployed commit")
    for field in ("datasetVersion", "contractCommit", "bundleSha256", "inventorySha256"):
        require(receipt.get(field) == pin[field], "Receipt differs from source pin")
    require(hash_bytes(archive_bytes) == pin["archiveSha256"], "Approved archive hash mismatch")
    try:
        with ZipFile(BytesIO(archive_bytes)) as archive:
            items = archive.infolist()
            require(len({item.filename for item in items}) == len(items), "Duplicate ZIP members")
            require(sum(item.file_size for item in items) <= 64 * 1024 * 1024, "Oversized release ZIP")
            raw = archive.read("bundle.json")
            inventory = archive.read("SHA256SUMS.txt")
            provenance_raw = archive.read("dataset_provenance.json")
        require(hash_bytes(raw) == pin["bundleSha256"], "Bundle hash mismatch")
        require(hash_bytes(inventory) == pin["inventorySha256"], "Inventory hash mismatch")
        bundle = json.loads(raw)
        require(bundle["manifest"]["dataset_version"] == pin["datasetVersion"], "Bundle version mismatch")
        require(bundle["manifest"]["run_status"] == "complete", "Incomplete bundle")
        expected = {}
        for line in inventory.decode("ascii").splitlines():
            matched = re.fullmatch(r"([a-f0-9]{64})  ([^/\\]+)", line)
            require(matched is not None and matched[2] not in expected, "Invalid approved checksum inventory")
            expected[matched[2]] = matched[1]
        require(expected.get("dataset_provenance.json") == hash_bytes(provenance_raw), "Provenance checksum mismatch")
        require(expected.get("bundle.json") == hash_bytes(raw), "Bundle checksum inventory mismatch")
        provenance = json.loads(provenance_raw)["datasets"]["opportunities"]["records"]
        reviews = {row["opportunity_id"]: row["eligibility"] for row in provenance}
        require(len(reviews) == len(provenance), "Duplicate review provenance IDs")
        opportunities = bundle["opportunities"]
        ids = [row["opportunity_id"] for row in opportunities]
        require(all(valid_id(item) for item in ids), "Invalid opportunity ID")
        require(len(set(ids)) == len(ids) and set(reviews) == set(ids), "Missing or duplicate review IDs")
        approved = set()
        for row in opportunities:
            review = reviews[row["opportunity_id"]]
            if row["review_status"] == "approved" and row["kind"] == "event":
                require(review["decision"] == "human_approved" and review["content_revision"] == row["content_revision"],
                        "Published event lacks current human approval")
                approved.add(row["opportunity_id"])
        return frozenset(approved)
    except (KeyError, TypeError, OSError, ValueError, BadZipFile) as exc:
        if isinstance(exc, EditionError):
            raise
        raise EditionError("Invalid approved release ZIP") from exc


@dataclass(frozen=True)
class StoredPublication:
    """Only a trusted adapter may construct this from protected live evidence.

    observed_at: time of verified public receipt observation (not approval
    time). available_at: independent write-once object creation metadata,
    returned by the storage service, never deserialized from its JSON body.
    The adapter verifies approved handoff, exact target pin, protected PR
    merge, receipt and archive. Store both bytes and metadata immutably.
    """
    pin: dict
    receipt: dict
    archive_bytes: bytes
    target: str
    code_commit: str
    observed_at: datetime
    available_at: datetime

    def validated(self, target):
        require(self.target == target, "Evidence target mismatch")
        observed, available = utc_seconds(self.observed_at), utc_seconds(self.available_at)
        require(instant(observed) <= instant(available), "Evidence existed before observation")
        return (validate_pin(self.pin), approved_ids(self.pin, self.receipt,
                self.archive_bytes, target, self.code_commit), observed, available)


@dataclass(frozen=True)
class StoredEdition:
    document: dict
    # This storage timestamp is authoritative metadata, NOT the JSON cutoff.
    created_at: datetime


class EditionStore(Protocol):
    """Proposed narrow trusted store; intentionally not bound to live services.

    publications returns the immutable target history (complete listing,
    fail on access uncertainty); get_edition returns None only for a confirmed
    absent object. create_once is an atomic insert-if-absent with enforced
    server-side time window. It returns the existing or stored authoritative
    document and creation metadata. No overwrite/delete operation exists.
    """
    def now(self) -> datetime: ...
    def publications(self, target: str) -> list[StoredPublication]: ...
    def get_edition(self, target: str, edition_id: str) -> StoredEdition | None: ...
    def create_once(self, target: str, edition_id: str, document: dict, *,
                    not_before: datetime, expires_before: datetime) -> StoredEdition: ...


def member(ident, admission=None, observed=None, available=None):
    return {"opportunity_id": ident, "first_admitted_edition": admission,
            "first_published_at": observed, "evidence_available_at": available}


def validate_edition(stored, target, edition_id, previous_id, bootstrap):
    doc = stored.document
    boundary = cutoff(edition_id)
    created = stored.created_at
    require(created.tzinfo is not None and boundary <= created < boundary + SEAL_WINDOW,
            "Edition was not sealed in its scheduled window")
    require(isinstance(doc, dict) and set(doc) == {"schema_version", "target", "edition_id", "cutoff_at",
            "previous_edition_id", "bootstrap", "source_pin", "source_code_commit", "members"}
            and type(doc.get("schema_version")) is int and doc["schema_version"] == 1
            and doc.get("target") == target and doc.get("edition_id") == edition_id
            and doc.get("cutoff_at") == utc_seconds(boundary)
            and doc.get("previous_edition_id") == previous_id
            and doc.get("bootstrap") is bootstrap, "Edition linkage or provenance mismatch")
    require(doc.get("source_pin") == validate_pin(doc.get("source_pin")), "Invalid edition source pin")
    require(match(doc.get("source_code_commit"), COMMIT), "Invalid edition source commit")
    members = doc.get("members")
    require(isinstance(members, list) and len(members) <= MAX_MEMBERS, "Invalid or oversized edition membership")
    validate_document_size(doc)
    seen = set()
    for row in members:
        require(isinstance(row, dict) and set(row) == set(member("")), "Invalid edition member")
        ident = row["opportunity_id"]
        require(valid_id(ident) and ident not in seen, "Invalid or duplicate edition ID")
        seen.add(ident)
        admission, observed, available = (row["first_admitted_edition"],
                                           row["first_published_at"], row["evidence_available_at"])
        if admission is None:
            require(observed is None and available is None, "Historical member must not fabricate dates")
        else:
            require(not bootstrap and edition_date(admission) <= edition_date(edition_id),
                    "Invalid first admission edition")
            require(instant(observed) <= instant(available) < cutoff(admission),
                    "Member lacked timely verified live evidence")
    return doc


def seal_edition(store: EditionStore, *, target, edition_id, bootstrap_edition_id):
    """Construct and seal an immutable issue; re-reading an existing seal is safe.

    Select only source receipts recorded by the cutoff, from immutable
    evidence metadata. No late evidence can modify a sealed or missed issue.
    Collect all prior seals from the explicit bootstrap, including gaps.
    Reappearing stable IDs keep the prior admission, not a second alert.
    """
    require(target in TARGETS, "Unknown target")
    boundary = cutoff(edition_id)
    dates = list(edition_dates(bootstrap_edition_id, edition_id))
    known = {}
    previous = None
    for old_id in dates[:-1]:
        old = store.get_edition(target, old_id)
        if old is None:
            require(old_id != bootstrap_edition_id, "Missing bootstrap; explicit operator recovery required")
            continue
        old_doc = validate_edition(old, target, old_id, previous, old_id == bootstrap_edition_id)
        for row in old_doc["members"]:
            ident = row["opportunity_id"]
            require(ident not in known or known[ident] == row, "Historical admission changed")
            # A prior issue must not claim a new ID was admitted in an earlier edition.
            require(ident in known or row["first_admitted_edition"] in (None, old_id), "Unproven historical admission")
            known[ident] = row
        previous = old_id
    bootstrapping = edition_id == bootstrap_edition_id
    existing = store.get_edition(target, edition_id)
    if existing is not None:
        result = validate_edition(existing, target, edition_id, previous, bootstrapping)
        for row in result["members"]:
            ident = row["opportunity_id"]
            require(ident not in known or known[ident] == row, "Historical admission changed")
            require(ident in known or row["first_admitted_edition"] in (None, edition_id), "Unproven historical admission")
        return result
    now = store.now()
    require(now.tzinfo is not None and boundary <= now < boundary + SEAL_WINDOW,
            "Missed or premature seal; do not create a retroactive edition")
    timely = []
    publications = store.publications(target)
    require(len(publications) <= MAX_PUBLICATION_OBSERVATIONS, "Publication history exceeds supported bound; migrate without truncation")
    for evidence in publications:
        require(evidence.target == target, "Evidence target mismatch")
        # Only the trusted storage metadata decides whether an object was
        # available at cutoff. A post-cutoff body cannot disrupt this seal.
        # Exclude equal timestamps: same-second ordering is not established.
        if instant(utc_seconds(evidence.available_at)) >= boundary:
            continue
        pin, ids, observed, available = evidence.validated(target)
        timely.append((evidence, pin, ids, observed, available))
    require(timely, "No verified public source available before cutoff")
    # Most recently observed actual live receipt, not most recently approved
    # or uploaded evidence. Ties with different pins fail closed.
    latest_time = max(item[3] for item in timely)
    latest = [item for item in timely if item[3] == latest_time]
    source, source_pin, active, _, _ = latest[0]
    require(all(item[1] == source_pin and item[0].code_commit == source.code_commit
                for item in latest), "Conflicting latest source observations")
    base_boundary = cutoff(bootstrap_edition_id)
    legacy_ids = set()
    first = {}
    for _, _, ids, observed, available in timely:
        if instant(available) < base_boundary:
            legacy_ids.update(ids)
        for ident in ids:
            proof = (observed, available)
            if ident not in first or proof < first[ident]:
                first[ident] = proof
    rows = []
    for ident in sorted(active):
        if ident in known:
            rows.append(known[ident])
        elif bootstrapping or ident in legacy_ids:
            rows.append(member(ident))
        else:
            observed, available = first[ident]
            rows.append(member(ident, edition_id, observed, available))
    document = {"schema_version": 1, "target": target, "edition_id": edition_id,
                "cutoff_at": utc_seconds(boundary), "previous_edition_id": previous,
                "bootstrap": bootstrapping, "source_pin": source_pin,
                "source_code_commit": source.code_commit, "members": rows}
    validate_edition(StoredEdition(document, now), target, edition_id, previous, bootstrapping)
    stored = store.create_once(target, edition_id, document,
                               not_before=boundary, expires_before=boundary + SEAL_WINDOW)
    require(stored.document == document, "Conflicting immutable edition already exists")
    return validate_edition(stored, target, edition_id, previous, bootstrapping)
