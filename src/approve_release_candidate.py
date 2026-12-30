"""Validate a reviewed candidate ZIP and record explicit release approval."""

import argparse
import hashlib
import hmac
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile

from src.export_bundle import (
    D7_CHECKSUM_FILES,
    ExpiredOpportunityError,
    RELEASE_ATTESTATION,
    RELEASE_EVIDENCE,
    _candidate_digest,
    _verify_checksums,
    _write_checksums,
    publish_package,
    validate_package,
)


def _apply_instagram_batch_approval(package, digest, approval_ref):
    provenance_path = package / "dataset_provenance.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    records = provenance["datasets"]["opportunities"]["records"]
    evidence = json.loads((package / RELEASE_EVIDENCE).read_text(encoding="utf-8"))
    reviewed_ids = {
        opportunity_id
        for source in evidence["sources"]
        if source["dataset"] == "opportunities"
        and source["status"] == "verified_publishable"
        and source["usage_ref"] == approval_ref
        for opportunity_id in source["record_ids"]
    }
    changed = False
    for record in records:
        eligibility = record["eligibility"]
        if eligibility["decision"] != "auto_candidate":
            continue
        if record.get("source", "instagram") != "instagram" or record["opportunity_id"] not in reviewed_ids:
            raise ValueError("Automatic opportunity lacks evidence for this Instagram review run.")
        eligibility.update(
            decision="human_approved",
            batch_approval={"archive_sha256": digest, "approval_ref": approval_ref},
        )
        changed = True
    if changed:
        provenance_path.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _write_checksums(package)


def _stamp_first_publication(package, approved_at):
    provenance_path = package / "dataset_provenance.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    waiting = [record for record in provenance["datasets"]["opportunities"]["records"]
               if "first_published_at" in record and record["first_published_at"] is None]
    if not waiting:
        return
    for record in waiting:
        record["first_published_at"] = approved_at
    provenance_path.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_checksums(package)


def approve_archive(archive_path, digest, version, output, *, already_signed=False,
                    reviewer=None, approved_at=None, approval_ref=None, approve_instagram_batch=False):
    with archive_path.open("rb") as stream:
        actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if not hmac.compare_digest(actual_digest, digest):
        raise ValueError("Archive differs from the reviewed ZIP")
    required = D7_CHECKSUM_FILES | {RELEASE_EVIDENCE, "SHA256SUMS.txt"}
    if already_signed:
        required |= {RELEASE_ATTESTATION}
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        root = Path(temporary)
        package = root / "candidate"
        with ZipFile(archive_path) as archive:
            entries = archive.infolist()
            if (len(entries) != len(required) or {entry.filename for entry in entries} != required
                    or sum(entry.file_size for entry in entries) > 64 * 1024 * 1024):
                raise ValueError("Unexpected files or size in release ZIP")
            archive.extractall(package)
        bundle = validate_package(package, for_publication=already_signed)
        if bundle["manifest"]["dataset_version"] != version:
            raise ValueError("Release version differs from the reviewed version")
        if already_signed:
            if output.exists():
                raise FileExistsError(output)
            package.rename(output)
            return
        if not all((reviewer, approved_at, approval_ref)):
            raise ValueError("Approval requires a reviewer, time and run reference")
        if approve_instagram_batch:
            _apply_instagram_batch_approval(package, actual_digest, approval_ref)
        _stamp_first_publication(package, approved_at)
        attestation = json.loads((package / "release_attestation.template.json").read_text(encoding="utf-8"))
        attestation.update(
            reviewer=reviewer,
            confirmed_at=approved_at,
            approval_ref=approval_ref,
            candidate_sha256=_candidate_digest(_verify_checksums(package)),
            confirmations=dict.fromkeys(attestation["confirmations"], True),
        )
        attestation_path = root / RELEASE_ATTESTATION
        attestation_path.write_text(json.dumps(attestation, indent=2) + "\n", encoding="utf-8")
        publish_package(package, output, attestation_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("digest")
    parser.add_argument("version")
    parser.add_argument("output", type=Path)
    parser.add_argument("--already-signed", action="store_true")
    parser.add_argument("--approve-instagram-batch", action="store_true")
    parser.add_argument("--reviewer")
    parser.add_argument("--approved-at")
    parser.add_argument("--approval-ref")
    args = parser.parse_args()
    try:
        approve_archive(args.archive, args.digest, args.version, args.output,
                        already_signed=args.already_signed, reviewer=args.reviewer,
                        approved_at=args.approved_at, approval_ref=args.approval_ref,
                        approve_instagram_batch=args.approve_instagram_batch)
    except ExpiredOpportunityError as error:
        if not args.approve_instagram_batch:
            raise
        print(error)
        raise SystemExit(42) from error


if __name__ == "__main__":
    main()
