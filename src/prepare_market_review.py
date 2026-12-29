"""Build a reviewable release from the completed round and the live signed baseline."""

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd

from config.settings import CORE_CAREER_LEVELS, CORE_ROLE_FAMILIES, MARKET_SKILLS_KEYWORDS
from src.clean import clean_locations
from src.export_bundle import (
    D7_CHECKSUM_FILES, RELEASE_ATTESTATION, RELEASE_EVIDENCE, RESOURCES_DIR, _provenance,
    _write_package_files, validate_package,
)
from src.feature_engineering import classify_one_career_level, classify_role_title_details, extract_skills
from src.formal_collection import export_completed_round
from src.history import CollectionHistory
from src.market_export import MARKET_AREA_IDS, to_market_job, used_skills
from src.market_identity import clean_employer, market_area, merge_postings, outside_canada, past_season, stated_area
from src.new_roles import stored_jobs
from src.opportunities.temporal import expiration_reason
from src.review_market_changes import _duplicates


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_history(history_path: Path, wanted: set[str]) -> tuple[dict, dict]:
    """Return the location of every collected job and the description of the wanted ones."""
    locations, descriptions = {}, {}
    if not history_path.is_file():
        return locations, descriptions
    with history_path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                row = json.loads(line)
                if "job_city_clean" in row and "job_province_clean" in row:
                    locations[row["source_job_id"]] = row["job_province_clean"], row["job_city_clean"]
                if row["source_job_id"] in wanted and row.get("job_description"):
                    descriptions[row["source_job_id"]] = row["job_description"]
    return locations, descriptions


def _read_raw_batches(raw_dir: Path, wanted: set[str], locations: dict, descriptions: dict) -> None:
    """Fill what the cumulative history lacks; the October 2026 rounds exist only as raw batches."""
    found = {}
    for path in sorted(raw_dir.glob("jobs_*.jsonl")):
        with path.open(encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    row = json.loads(line)
                    if row.get("job_id") in wanted:
                        found[row["job_id"]] = row
    if not found:
        return
    frame = pd.DataFrame([{"job_state": row.get("job_state"), "job_city": row.get("job_city")} for row in found.values()])
    cleaned = clean_locations(frame)[0]
    places = zip(cleaned["job_province_clean"], cleaned["job_city_clean"])
    for (key, row), place in zip(found.items(), places):
        locations.setdefault(key, tuple(None if pd.isna(value) else value for value in place))
        if row.get("job_description"):
            descriptions.setdefault(key, row["job_description"])


def _outside_sample(job: dict, descriptions: dict, roles: set[str]) -> str | None:
    """Return why the current rules no longer accept a published job."""
    description = descriptions.get(job["source_job_id"])
    if outside_canada(job["job_title"], description):
        return "outside_canada"
    if past_season(job["job_title"], job.get("posted_date")):
        return "past_season"
    if description is None:  # The level cannot be checked again without the description.
        return None
    if classify_role_title_details(job["job_title"])[0] not in roles:
        return "role"
    if classify_one_career_level(job["job_title"], description)[0] not in CORE_CAREER_LEVELS:
        return "career_level"
    return None


def _correct_published(jobs: list[dict], locations: dict, descriptions: dict) -> tuple[int, int, int]:
    """Apply the current region, level, role and skill rules to published jobs."""
    areas_corrected = skills_corrected = classes_corrected = 0
    for job in jobs:
        place = locations.get(job["source_job_id"])
        area = MARKET_AREA_IDS[market_area(*place).lower()] if place else job["market_area"]
        if area == "unknown":
            stated = stated_area(job["job_title"], job["source_url"], job["employer_name"], place[0] if place else None)
            area = MARKET_AREA_IDS[stated.lower()]
        areas_corrected += area != job["market_area"]
        job["market_area"] = area
        employer = clean_employer(job["employer_name"])
        if employer != job["employer_name"]:
            classes_corrected += 1
            job["employer_name"] = employer
        description = descriptions.get(job["source_job_id"])
        if description is None:
            continue
        found = sorted(extract_skills(description, MARKET_SKILLS_KEYWORDS))
        if found != sorted(job["technical_skill_ids"]):
            skills_corrected += 1
            job["technical_skill_ids"] = found
        role, subtype = classify_role_title_details(job["job_title"])
        current = {"career_level": classify_one_career_level(job["job_title"], description)[0],
                   "role_id": role, "role_subtype": subtype}
        if any(job[field] != value for field, value in current.items()):
            classes_corrected += 1
            job.update(current)
    return areas_corrected, skills_corrected, classes_corrected


def _refresh_resources(bundle: dict, evidence: dict, jobs: list[dict]) -> tuple[int, int]:
    """Bring published resources up to date and add reviewed ones for skills this release uses."""
    current = {row["resource_id"]: row for row in read_json(RESOURCES_DIR / "learning_resources.json")}
    refreshed = 0
    for index, row in enumerate(bundle["resources"]):
        replacement = current.get(row["resource_id"])
        if replacement and replacement != row and replacement["verified_at"] > row["verified_at"]:
            bundle["resources"][index] = replacement
            refreshed += 1
    used = {skill for row in jobs for skill in [*row["technical_skill_ids"], *row["soft_skill_ids"]]}
    used.update(skill for row in bundle["opportunities"] for skill in row["skill_ids"])
    published = {row["resource_id"] for row in bundle["resources"]}
    # A resource for a skill that nothing else uses would only add an unused label.
    added = [row for key, row in current.items()
             if key not in published and (not row["skill_ids"] or used & set(row["skill_ids"]))]
    if added:
        usage_ref = next(row["usage_ref"] for row in evidence["sources"]
                         if row["dataset"] == "resources" and row["usage_ref"])
        evidence["sources"].extend({
            "source_id": f"resources-{row['resource_id']}", "dataset": "resources", "source_url": row["source_url"],
            "status": "verified_publishable", "checked_at": row["verified_at"], "record_ids": [row["resource_id"]],
            "usage_ref": usage_ref,
        } for row in added)
        # The reviewed file lists university resources first; keep that order.
        order = {key: position for position, key in enumerate(current)}
        bundle["resources"] = sorted([*bundle["resources"], *added],
                                     key=lambda row: order.get(row["resource_id"], len(order)))
    return refreshed, len(added)


def _refresh_courses(bundle: dict, evidence: dict) -> tuple[int, int]:
    """Bring published courses up to date and add the other reviewed calendar courses."""
    current = {row["course_id"]: row for row in read_json(RESOURCES_DIR / "courses.json")}
    refreshed = 0
    for index, row in enumerate(bundle["courses"]):
        replacement = current.get(row["course_id"])
        if replacement and replacement != row and replacement["verified_at"] > row["verified_at"]:
            bundle["courses"][index] = replacement
            refreshed += 1
    published = {row["course_id"] for row in bundle["courses"]}
    added = [row for key, row in current.items() if key not in published]
    if added:
        usage_ref = next(row["usage_ref"] for row in evidence["sources"]
                         if row["dataset"] == "courses" and row["usage_ref"])
        evidence["sources"].extend({
            "source_id": f"courses-{row['course_id']}", "dataset": "courses", "source_url": row["official_url"],
            "status": "verified_publishable", "checked_at": row["verified_at"], "record_ids": [row["course_id"]],
            "usage_ref": usage_ref,
        } for row in added)
        order = {key: position for position, key in enumerate(current)}
        bundle["courses"] = sorted([*bundle["courses"], *added],
                                   key=lambda row: order.get(row["course_id"], len(order)))
    return refreshed, len(added)


def prepare_candidate(baseline_zip: Path, pin_path: Path, history_dir: Path,
                      run_id: str, version: str, output: Path, website_schema: Path) -> dict:
    website_roles = set(read_json(website_schema)["$defs"]["roleId"]["enum"])
    roles = CORE_ROLE_FAMILIES & website_roles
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
    searched = {row["role_id"] for row in market["queries"]}
    if not searched <= website_roles:
        raise ValueError("The production website does not accept the roles of this round yet. Merge its role update, "
                         "then rebuild the candidate from the saved collection.")
    latest_jobs = [row for row in read_json(latest / "market" / "market_jobs.json") if row["role_id"] in roles]
    # Postings stored while the website did not accept these roles join its first release that does.
    stored = json.loads(stored_jobs(history_dir).to_json(orient="records", date_format="iso"))
    stored = [row for row in stored if row["classified_role_family"] in roles]
    stored_ids = {str(row["job_id"]) for row in stored} - {row["source_job_id"] for row in latest_jobs}
    latest_jobs += [to_market_job(row) for row in stored if str(row["job_id"]) in stored_ids]
    published = bundle["market_jobs"]
    published_ids = {row["source_job_id"] for row in published}

    wanted = published_ids | {row["source_job_id"] for row in latest_jobs}
    locations, descriptions = _read_history(history_dir / "market_jobs.jsonl", wanted)
    for row in stored:
        locations.setdefault(str(row["job_id"]), (row["job_province_clean"], row["job_city_clean"]))
        descriptions.setdefault(str(row["job_id"]), row["job_description"])
    _read_raw_batches(history_dir.parent / "raw", wanted, locations, descriptions)
    rejected = {row["job_key"]: reason for row in published if (reason := _outside_sample(row, descriptions, roles))}
    accepted = [dict(row) for row in published if row["job_key"] not in rejected]
    corrected_areas, corrected_skills, corrected_classes = _correct_published(accepted, locations, descriptions)
    refreshed_resources, added_resources = _refresh_resources(bundle, evidence, [*accepted, *latest_jobs])
    refreshed_courses, added_courses = _refresh_courses(bundle, evidence)
    details = {row["source_job_id"]: (locations.get(row["source_job_id"], (None, None))[1],
                                      descriptions.get(row["source_job_id"]))
               for row in [*published, *latest_jobs]}
    existing, published_as = merge_postings(accepted, [], details)
    merged, represented_by = merge_postings(existing, latest_jobs, details)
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
    corrections = (corrected_areas + corrected_skills + corrected_classes + refreshed_resources + added_resources
                   + refreshed_courses + added_courses)
    if not additions and not corrections and len(existing) == len(published):
        return {"added": 0}

    kept = [row for row in merged if row["job_key"] in existing_keys] if additions else existing
    # Stored postings were seen before this round, so they join the historical IDs.
    fresh_ids = {row["source_job_id"] for row in additions} - stored_ids
    added_stored_ids = {row["source_job_id"] for row in additions} & stored_ids
    if fresh_ids and manifest["collected_to"] != market["collected_to"]:
        evidence["market_history"] = {
            "archive_sha256": pin["archiveSha256"],
            "usage_ref": evidence["market"]["usage_ref"],
            "collected_from": manifest["collected_from"],
            "collected_to": manifest["collected_to"],
            "historical_job_ids": sorted({row["source_job_id"] for row in kept} | added_stored_ids),
            "latest_job_ids": sorted(fresh_ids),
        }
        evidence["market"] = market
    else:
        # Corrections keep the evidence of the published round. Postings that changed
        # rules recover from that same round join its latest IDs.
        if fresh_ids:
            evidence["market"] = market
        if recorded := evidence.get("market_history"):
            for field in ("historical_job_ids", "latest_job_ids"):
                recorded[field] = sorted({published_as[key] for key in recorded[field] if key in published_as})
            recorded["historical_job_ids"] = sorted({*recorded["historical_job_ids"], *added_stored_ids})
            recorded["latest_job_ids"] = sorted({*recorded["latest_job_ids"], *fresh_ids})
    bundle["market_jobs"] = sorted([*kept, *additions], key=lambda row: row["job_key"])
    dates = [row["posted_date"] for row in bundle["market_jobs"] if row["posted_date"]]
    now = datetime.now(timezone.utc)
    manifest.update(dataset_version=version, generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    collected_to=evidence["market"]["collected_to"],
                    query_config_version=evidence["market"]["query_config_version"],
                    sample_count=len(bundle["market_jobs"]),
                    posting_from=min(dates, default=None), posting_to=max(dates, default=None))
    expired = {row["opportunity_id"] for row in bundle["opportunities"] if expiration_reason(row, now)}
    bundle["opportunities"] = [row for row in bundle["opportunities"] if row["opportunity_id"] not in expired]
    bundle["skills"] = used_skills(bundle)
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
    counts = Counter(row["role_id"] for row in bundle["market_jobs"])
    return {
        "version": version, "sha256": sha256(archive_path.read_bytes()).hexdigest(),
        "added": len(additions), "already_present": sum(
            represented_by[row["source_job_id"]] in published_ids for row in latest_jobs
        ),
        "repeated_postings_merged": len(accepted) - len(existing),
        "locations_corrected": corrected_areas,
        "skills_corrected": corrected_skills,
        "classifications_corrected": corrected_classes,
        "resources_refreshed": refreshed_resources,
        "resources_added": added_resources,
        "courses_refreshed": refreshed_courses,
        "courses_added": added_courses,
        "outside_canada_removed": [
            row["job_title"] for row in published if rejected.get(row["job_key"]) == "outside_canada"
        ],
        "outside_sample_removed": [
            {"title": row["job_title"], "employer": row["employer_name"], "reason": rejected[row["job_key"]]}
            for row in published if rejected.get(row["job_key"]) in {"role", "career_level", "past_season"}
        ],
        "duplicate_urls_removed": duplicate_urls,
        "possible_duplicate_groups": _duplicates({row["job_key"]: row for row in bundle["market_jobs"]}),
        "excluded_by_existing_filters": market["unique_source_jobs"] - (len(latest_jobs) - len(stored_ids)),
        "jobs_by_role": {role: counts[role] for role in sorted(roles)},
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
    parser.add_argument("website_schema", type=Path, help="common.schema.json of the production website")
    args = parser.parse_args()
    report = prepare_candidate(args.baseline_zip, args.pin, args.history, args.run_id, args.version, args.output,
                               args.website_schema)
    (args.output / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
