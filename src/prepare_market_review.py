"""Build a reviewable release from the completed round and the live signed baseline."""

import argparse
import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from config.settings import MARKET_SKILLS_KEYWORDS
from src.export_bundle import (
    D7_CHECKSUM_FILES, RELEASE_ATTESTATION, RELEASE_EVIDENCE, _provenance,
    _write_package_files, validate_package,
)
from src.feature_engineering import extract_skills
from src.formal_collection import export_completed_round
from src.history import CollectionHistory
from src.market_export import MARKET_AREA_IDS, _skill_catalog
from src.market_identity import market_area, merge_postings, outside_canada
from src.opportunities.temporal import expiration_reason
from src.review_market_changes import _duplicates


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _correct_published(jobs: list[dict], history_path: Path) -> tuple[int, int]:
    """Apply the current region and skill rules to published jobs, using private history."""
    if not history_path.is_file():
        return 0, 0
    published = {job["source_job_id"] for job in jobs}
    locations, skills = {}, {}
    with history_path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                row = json.loads(line)
                if "job_city_clean" in row and "job_province_clean" in row:
                    locations[row["source_job_id"]] = row["job_province_clean"], row["job_city_clean"]
                if row["source_job_id"] in published and row.get("job_description"):
                    skills[row["source_job_id"]] = sorted(
                        extract_skills(row["job_description"], MARKET_SKILLS_KEYWORDS)
                    )
    areas_corrected = skills_corrected = 0
    for job in jobs:
        if job["source_job_id"] in locations:
            area = MARKET_AREA_IDS[market_area(*locations[job["source_job_id"]]).lower()]
            areas_corrected += area != job["market_area"]
            job["market_area"] = area
        found = skills.get(job["source_job_id"])
        if found is not None and found != sorted(job["technical_skill_ids"]):
            skills_corrected += 1
            job["technical_skill_ids"] = found
    return areas_corrected, skills_corrected


def prepare_candidate(baseline_zip: Path, pin_path: Path, history_dir: Path,
                      run_id: str, version: str, output: Path) -> dict:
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
    latest_jobs = read_json(latest / "market" / "market_jobs.json")
    published = bundle["market_jobs"]
    published_ids = {row["source_job_id"] for row in published}

    in_canada = [dict(row) for row in published if not outside_canada(row["job_title"])]
    corrected_areas, corrected_skills = _correct_published(in_canada, history_dir / "market_jobs.jsonl")
    existing, published_as = merge_postings(in_canada, [])
    merged, represented_by = merge_postings(existing, latest_jobs)
    existing_keys = {row["job_key"] for row in existing}
    # Different titles behind one URL stay out, as before.
    seen_urls = {row["source_url"] for row in existing if row["source_url"]}
    additions = []
    duplicate_urls = 0
    for row in merged:
        if row["job_key"] in existing_keys:
            continue
        if row["source_url"] in seen_urls:
            duplicate_urls += 1
            continue
        additions.append(row)
        if row["source_url"]:
            seen_urls.add(row["source_url"])
    if not additions and not corrected_areas and not corrected_skills and len(existing) == len(published):
        return {"added": 0}

    kept = [row for row in merged if row["job_key"] in existing_keys] if additions else existing
    if additions and manifest["collected_to"] != market["collected_to"]:
        evidence["market_history"] = {
            "archive_sha256": pin["archiveSha256"],
            "usage_ref": evidence["market"]["usage_ref"],
            "collected_from": manifest["collected_from"],
            "collected_to": manifest["collected_to"],
            "historical_job_ids": sorted(row["source_job_id"] for row in kept),
            "latest_job_ids": sorted(row["source_job_id"] for row in additions),
        }
        evidence["market"] = market
    else:
        # Corrections keep the evidence of the published round. Postings that changed
        # rules recover from that same round join its latest IDs.
        if additions:
            evidence["market"] = market
        if recorded := evidence.get("market_history"):
            for field in ("historical_job_ids", "latest_job_ids"):
                recorded[field] = sorted({published_as[key] for key in recorded[field] if key in published_as})
            recorded["latest_job_ids"] = sorted(
                {*recorded["latest_job_ids"], *(row["source_job_id"] for row in additions)}
            )
    bundle["market_jobs"] = sorted([*kept, *additions], key=lambda row: row["job_key"])
    skills = {row["skill_id"]: row for row in bundle["skills"]}
    skills.update({row["skill_id"]: row for row in _skill_catalog(bundle["market_jobs"], [], [])})
    bundle["skills"] = sorted(skills.values(), key=lambda row: row["skill_id"])
    dates = [row["posted_date"] for row in bundle["market_jobs"] if row["posted_date"]]
    now = datetime.now(timezone.utc)
    manifest.update(dataset_version=version, generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    collected_to=evidence["market"]["collected_to"], sample_count=len(bundle["market_jobs"]),
                    posting_from=min(dates, default=None), posting_to=max(dates, default=None))
    expired = {row["opportunity_id"] for row in bundle["opportunities"] if expiration_reason(row, now)}
    bundle["opportunities"] = [row for row in bundle["opportunities"] if row["opportunity_id"] not in expired]
    for source in evidence["sources"]:
        if source["dataset"] == "opportunities":
            source["record_ids"] = [key for key in source["record_ids"] if key not in expired]
            if not source["record_ids"] and source["status"] == "verified_publishable":
                source["status"] = "checked_no_valid_results"
    records = read_json(baseline / "dataset_provenance.json")["datasets"]["opportunities"]["records"]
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
        "added": len(additions), "already_present": sum(
            represented_by[row["source_job_id"]] in published_ids for row in latest_jobs
        ),
        "repeated_postings_merged": len(in_canada) - len(existing),
        "locations_corrected": corrected_areas,
        "skills_corrected": corrected_skills,
        "outside_canada_removed": [
            row["job_title"] for row in published if outside_canada(row["job_title"])
        ],
        "duplicate_urls_removed": duplicate_urls,
        "possible_duplicate_groups": _duplicates({row["job_key"]: row for row in bundle["market_jobs"]}),
        "excluded_by_existing_filters": market["unique_source_jobs"] - len(latest_jobs),
        "raw_rows": market["raw_rows"], "unique_source_jobs": market["unique_source_jobs"],
        "expired_activities": len(expired),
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
    args = parser.parse_args()
    report = prepare_candidate(args.baseline_zip, args.pin, args.history, args.run_id, args.version, args.output)
    (args.output / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
