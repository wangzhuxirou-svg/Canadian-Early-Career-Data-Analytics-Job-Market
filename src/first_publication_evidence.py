"""First confirmed public activity publication. No approval-time inference.

This registry is an explicit operator-controlled evidence input, not a new
publisher. Each observation is bound to a protected production handoff and
matching returned live receipt plus the approved immutable ZIP. Never invoke
this module against staging or write the source data/published archive.
"""
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from zipfile import ZipFile

FIELD = "first_published_at"
LEDGER = "first_publication_evidence_v1"
PIN_FIELDS = ("datasetVersion", "contractCommit", "archiveSha256", "bundleSha256", "inventorySha256")


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise ValueError("Expected UTC ISO timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def sha(value):
    return hashlib.sha256(value).hexdigest()


def verify_published_bundle(pin, receipt, archive_bytes, deployed_commit):
    """Return only the IDs in the actual receipt-bound approved archive."""
    if receipt.get("target") != "production" or receipt.get("codeCommit") != deployed_commit:
        raise ValueError("Not the confirmed production deployment")
    if not re.fullmatch("[a-f0-9]{40}", deployed_commit):
        raise ValueError("Invalid deployment commit")
    for key in ("datasetVersion", "contractCommit", "bundleSha256", "inventorySha256"):
        if not pin.get(key) or pin[key] != receipt.get(key):
            raise ValueError("Production receipt does not match pin")
    if sha(archive_bytes) != pin["archiveSha256"]:
        raise ValueError("Approved archive digest differs")
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("Duplicate ZIP members")
        raw = archive.read("bundle.json")
        if sha(raw) != pin["bundleSha256"] or sha(archive.read("SHA256SUMS.txt")) != pin["inventorySha256"]:
            raise ValueError("Bundle or inventory digest differs")
    bundle = json.loads(raw)
    if bundle["manifest"]["dataset_version"] != pin["datasetVersion"] or bundle["manifest"]["run_status"] != "complete":
        raise ValueError("Not the complete pinned dataset")
    ids = [r["opportunity_id"] for r in bundle["opportunities"] if r["review_status"] == "approved"]
    if len(set(ids)) != len(ids) or any(not isinstance(key, str) or not key for key in ids):
        raise ValueError("Invalid opportunity IDs")
    return sorted(ids)


def observe(ledger, *, pin, receipt, archive_bytes, merged_commit, previous_archive_sha, observed_at):
    """Track first confirmed observation, retaining absent historical IDs.

    A first observation establishes an unknown-date baseline. A proof of
    consecutive production handoffs permits first confirmed dates only for
    unseen IDs. A gap conservatively marks newly observed IDs unknown.
    """
    when = utc(observed_at)
    ids = verify_published_bundle(pin, receipt, archive_bytes, merged_commit)
    records = dict(ledger.get("records", {})) if ledger else {}
    last = ledger.get("last") if ledger else None
    if last:
        if when < utc(last["observed_at"]):
            raise ValueError("Observation time cannot go backward")
        if last["archiveSha256"] == pin["archiveSha256"]:
            return ledger
        if tuple(map(int, pin["datasetVersion"].split("."))) <= tuple(map(int, last["datasetVersion"].split("."))):
            raise ValueError("Publication version cannot go backward")
    consecutive = bool(last and last["archiveSha256"] == previous_archive_sha)
    proof = {key: pin[key] for key in PIN_FIELDS}
    proof.update(codeCommit=merged_commit, observed_at=observed_at)
    for key in ids:
        # Existing/unknown dates are never overwritten, including withdrawal/reappearance.
        records.setdefault(key, {"at": observed_at if consecutive else None, "proof": proof})
    return {"version": 1, "last": proof, "records": records}


def apply_publication_evidence(bundle, provenance, ledger):
    """Attach only verified registry values; preserve unknown as null.
    Run before generating a new candidate, never on approved ZIPs.
    """
    if ledger.get("version") != 1:
        raise ValueError("Unsupported publication ledger")
    records = ledger["records"]
    generated = utc(bundle["manifest"]["generated_at"])
    last = ledger.get("last")
    if not last or utc(last["observed_at"]) > generated:
        raise ValueError("Publication observation must predate candidate generation")
    snapshot = {}
    for key, item in records.items():
        at = item["at"]
        proof = item["proof"]
        if utc(proof["observed_at"]) > utc(last["observed_at"]):
            raise ValueError("Record observation exceeds ledger observation")
        if at is not None and utc(at) != utc(proof["observed_at"]):
            raise ValueError("Publication timestamp differs from evidence")
        snapshot[key] = item
    for row in bundle["opportunities"]:
        key = row["opportunity_id"]
        at = records.get(key, {}).get("at")
        if row.get(FIELD) is not None and row[FIELD] != at:
            raise ValueError("Prior published timestamp differs from evidence")
        row[FIELD] = at
    provenance["datasets"]["opportunities"][LEDGER] = {"version": 1, "last": last, "records": snapshot}


def validate_publication_evidence(bundle, provenance):
    """Reject attempted timestamps without matching archived evidence."""
    ledger = provenance["datasets"]["opportunities"].get(LEDGER)
    if ledger is None:
        if any(row.get(FIELD) is not None for row in bundle["opportunities"]):
            raise ValueError("First publication timestamp requires production evidence")
        return
    import copy
    candidate = copy.deepcopy(bundle)
    data = copy.deepcopy(provenance)
    apply_publication_evidence(candidate, data, ledger)
    if candidate != bundle:
        raise ValueError("First publication field differs from production evidence")