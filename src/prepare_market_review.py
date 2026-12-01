"""Build a reviewable release from the completed round and the live signed baseline."""

import argparse
import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZIP_DEFLATED, ZipFile

from src.export_bundle import (
    D7_CHECKSUM_FILES, RELEASE_ATTESTATION, RELEASE_EVIDENCE, _current_opportunities,
    _provenance, _public_source_url,
    _write_package_files, validate_package,
)
from src.formal_collection import export_completed_round
from src.history import CollectionHistory
from src.opportunities.temporal import expiration_reason
from src.review_market_changes import _duplicates


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def merge_instagram_activities(bundle, records, evidence, archive, output, review_ref, now):
    if not archive:
        return []
    if not review_ref or not _public_source_url(review_ref):
        raise ValueError("Instagram additions require a batch approval reference")
    with open_tar(archive, "r:gz") as state:
        members = []
        for member in state.getmembers():
            path = Path(member.name)
            if path.parts[:2] != ("data", "opportunities") or ".." in path.parts:
                raise ValueError("Unexpected Instagram state archive path")
            if not (member.isfile() or member.isdir()):
                raise ValueError("Unexpected Instagram state archive member")
            # The collector's runtime database is not needed for bundle creation.
            if not member.name.startswith("data/opportunities/state.sqlite3"):
                members.append(member)
        state.extractall(output, members=members, filter="data")
    organizers = {row["organizer_id"] for row in bundle["organizers"] if row.get("last_verified_at")}
    eligible, provenance = _current_opportunities(output / "data" / "opportunities", bundle["organizers"])
    by_id = {row["opportunity_id"]: row for row in provenance}
    existing = {row["opportunity_id"]: row for row in bundle["opportunities"]}
    changes = []
    changed_ids = set()
    dates = ("start_at", "start_date", "end_at", "end_date", "deadline_at", "deadline_date", "timezone")
    facts = ("title", "organizer_id", "location", "format", "registration_url", *dates)
    for incoming in eligible:
        key = incoming["opportunity_id"]
        record = by_id[key]
        if record["eligibility"]["decision"] != "auto_candidate" or expiration_reason(incoming, now):
            continue
        if incoming["organizer_id"] not in organizers or not incoming.get("start_date"):
            continue
        url = incoming["source_url"]
        if not url.startswith("https://www.instagram.com/p/") or not _public_source_url(url):
            continue
        if incoming.get("registration_url") and not _public_source_url(incoming["registration_url"]):
            continue
        previous = existing.get(key)
        if previous and (previous["source_url"] != url or previous.get("verified_at", "") > incoming["verified_at"]):
            continue
        if previous and all(previous.get(field) == incoming.get(field) for field in facts):
            continue
        if any(other_id != key and (
            row["source_url"] == url
            or set(row["source_post_ids"]) & set(incoming["source_post_ids"])
            or (row["organizer_id"] == incoming["organizer_id"]
                and row["title"].strip().casefold() == incoming["title"].strip().casefold()
                and row["start_date"] == incoming["start_date"])
        ) for other_id, row in existing.items()):
            continue
        for field in ("description", "responsibilities", "time_commitment", "eligibility_note",
                      "start_date_text", "end_date_text", "deadline_date_text"):
            incoming[field] = None
        existing[key] = incoming
        changed_ids.add(key)
        changes.append({"change": "updated" if previous else "added", "source_url": url,
                        "before": {field: previous.get(field) for field in facts} if previous else None,
                        "after": {field: incoming.get(field) for field in facts}})
        source_id = "instagram-batch-" + sha256(key.encode()).hexdigest()
        evidence["sources"][:] = [row for row in evidence["sources"] if row["source_id"] != source_id]
        evidence["sources"].append({
            "source_id": source_id,
            "dataset": "opportunities", "source_url": url, "status": "verified_publishable",
            "checked_at": incoming["verified_at"], "record_ids": [key], "usage_ref": review_ref,
        })
    bundle["opportunities"] = list(existing.values())
    records[:] = [row for row in records if row["opportunity_id"] not in changed_ids]
    records.extend(by_id[key] for key in sorted(changed_ids))
    return changes


def prepare_candidate(baseline_zip: Path, pin_path: Path, history_dir: Path,
                      run_id: str, version: str, output: Path, *,
                      instagram_state: Path | None = None, review_ref: str | None = None) -> dict:
    pin = read_json(pin_path)
    baseline_bytes = baseline_zip.read_bytes()
    if sha256(baseline_bytes).hexdigest() != pin["archiveSha256"]:
        raise ValueError("Baseline ZIP differs from the production pin")
    output.mkdir()
    baseline = output / "baseline"
    with ZipFile(baseline_zip) as archive:
        expected = D7_CHECKSUM_FILES | {RELEASE_ATTESTATION, RELEASE_EVIDENCE, "SHA256SUMS.txt"}
        names = archive.namelist()
        if set(names) != expected or len(names) != len(expected):
            raise ValueError("Unexpected baseline ZIP inventory")
        archive.extractall(baseline)
    bundle = validate_package(baseline)
    manifest = bundle["manifest"]
    if manifest["dataset_version"] != pin["datasetVersion"]:
        raise ValueError("Baseline version differs from the production pin")

    evidence = read_json(baseline / RELEASE_EVIDENCE)
    history = CollectionHistory(history_dir)
    history.restore_completed_run(run_id)
    latest = export_completed_round(history, evidence["market"]["usage_ref"])
    market = read_json(latest / "market-coverage.json")
    existing = {row["job_key"]: row for row in bundle["market_jobs"]}
    latest_jobs = read_json(latest / "market" / "market_jobs.json")
    seen_urls = {row["source_url"] for row in existing.values() if row["source_url"]}
    additions = []
    duplicate_urls = 0
    for row in latest_jobs:
        if row["job_key"] in existing:
            continue
        if row["source_url"] in seen_urls:
            duplicate_urls += 1
            continue
        additions.append(row)
        if row["source_url"]:
            seen_urls.add(row["source_url"])
    if additions:
        evidence["market_history"] = {
            "archive_sha256": pin["archiveSha256"],
            "usage_ref": evidence["market"]["usage_ref"],
            "collected_from": manifest["collected_from"],
            "collected_to": manifest["collected_to"],
            "historical_job_ids": sorted({row["source_job_id"] for row in existing.values()}),
            "latest_job_ids": sorted({row["source_job_id"] for row in additions}),
        }
        evidence["market"] = market
    bundle["market_jobs"] = sorted([*existing.values(), *additions], key=lambda row: row["job_key"])
    skills = {row["skill_id"]: row for row in bundle["skills"]}
    added_skills = {skill for row in additions
                    for field in ("technical_skill_ids", "soft_skill_ids") for skill in row[field]}
    for skill in read_json(latest / "market" / "skills.json"):
        if skill["skill_id"] in added_skills:
            skills.setdefault(skill["skill_id"], skill)
    bundle["skills"] = sorted(skills.values(), key=lambda row: row["skill_id"])
    dates = [row["posted_date"] for row in bundle["market_jobs"] if row["posted_date"]]
    now = datetime.now(timezone.utc)
    manifest.update(dataset_version=version, generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    collected_to=evidence["market"]["collected_to"], sample_count=len(bundle["market_jobs"]),
                    posting_from=min(dates, default=None), posting_to=max(dates, default=None))
    records = read_json(baseline / "dataset_provenance.json")["datasets"]["opportunities"]["records"]
    activity_changes = merge_instagram_activities(bundle, records, evidence, instagram_state,
                                                 output / "instagram", review_ref, now)
    if not additions and not activity_changes:
        return {"added": 0}
    expired = {row["opportunity_id"] for row in bundle["opportunities"] if expiration_reason(row, now)}
    bundle["opportunities"] = [row for row in bundle["opportunities"] if row["opportunity_id"] not in expired]
    for source in evidence["sources"]:
        if source["dataset"] == "opportunities":
            source["record_ids"] = [key for key in source["record_ids"] if key not in expired]
            if not source["record_ids"] and source["status"] == "verified_publishable":
                source["status"] = "checked_no_valid_results"
    provenance = _provenance(bundle, [row for row in records if row["opportunity_id"] not in expired])
    candidate = output / "candidate"
    candidate.mkdir()
    _write_package_files(candidate, bundle, provenance, evidence)
    validate_package(candidate)
    archive_path = output / "candidate.zip"
    with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
        for path in sorted(candidate.iterdir()):
            archive.write(path, path.name)
    return {
        "version": version, "sha256": sha256(archive_path.read_bytes()).hexdigest(),
        "added": len(additions), "already_present": sum(row["job_key"] in existing for row in latest_jobs),
        "duplicate_urls_removed": duplicate_urls,
        "possible_duplicate_groups": _duplicates({row["job_key"]: row for row in bundle["market_jobs"]}),
        "excluded_by_existing_filters": market["unique_source_jobs"] - len(latest_jobs),
        "raw_rows": market["raw_rows"], "unique_source_jobs": market["unique_source_jobs"],
        "expired_activities": len(expired),
        "instagram_activity_changes": activity_changes,
        "added_jobs": [{"title": row["job_title"], "employer": row["employer_name"]} for row in additions],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_zip", type=Path)
    parser.add_argument("pin", type=Path)
    parser.add_argument("history", type=Path)
    parser.add_argument("run_id")
    parser.add_argument("version")
    parser.add_argument("output", type=Path)
    parser.add_argument("--instagram-state", type=Path)
    parser.add_argument("--review-ref")
    args = parser.parse_args()
    report = prepare_candidate(args.baseline_zip, args.pin, args.history, args.run_id, args.version,
                               args.output, instagram_state=args.instagram_state, review_ref=args.review_ref)
    (args.output / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
