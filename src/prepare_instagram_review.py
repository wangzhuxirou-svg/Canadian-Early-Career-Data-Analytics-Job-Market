"""Prepare an Instagram-only candidate from the current signed website baseline."""

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tarfile import open as open_tar
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from src.approve_release_candidate import approve_archive
from src.export_bundle import (
    D7_CHECKSUM_FILES,
    ONGOING_REVIEW_AGE,
    CONTRACTS_DIR,
    RELEASE_ATTESTATION,
    RELEASE_EVIDENCE,
    _current_opportunities,
    _provenance,
    _parse_timestamp,
    _public_source_url,
    _validate_release_evidence,
    _write_package_files,
    session_name,
    validate_package,
)
from src.market_export import used_skills
from src.opportunities.cleanup import blocked_posts
from src.opportunities.drafts import TAG_FIELDS
from src.opportunities.temporal import expiration_reason
from src.opportunities.extract import public_eligibility, verified_official_activity, verified_open_enrollment
from src.opportunities.runner import ORGANIZERS_PATH
from src.prepare_market_review import read_json


ORGANIZER_VERIFICATION_SOURCES = ORGANIZERS_PATH.with_name("organizer_verification_sources.json")

# Renew an unchanged ongoing listing well before ONGOING_REVIEW_AGE removes it.
ONGOING_RENEWAL_AGE = timedelta(days=14)


def _activity_date(opportunity):
    if opportunity.get("kind") == "ongoing_opportunity" and opportunity.get("deadline_date"):
        return opportunity["deadline_date"]
    return opportunity.get("start_date")


def _carry_first_publication(record, live_records, published_ids):
    """Keep the time an activity first went public. None waits for this release's approval.

    Activities published before this was recorded have no time. The website treats
    them as already public, so the field stays absent instead of getting a made-up date.
    """
    record.pop("first_published_at", None)
    if not published_ids:
        record["first_published_at"] = None
        return
    times = [live_records.get(key, {}).get("first_published_at") for key in published_ids]
    if all(times):
        record["first_published_at"] = min(times)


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
    data_dir = output / "data" / "opportunities"
    if data_dir.is_dir():
        from src.opportunities.triage import reprocess
        reprocess(data_dir, now)
    organizers = {row["organizer_id"]: row for row in bundle["organizers"]}
    organizer_sources = read_json(ORGANIZER_VERIFICATION_SOURCES)
    # The project owner confirmed every enabled account as an official UTSC account,
    # so the account list itself is the approval.
    eligible_organizers = {row["organizer_id"]: row for row in read_json(ORGANIZERS_PATH) if row["enabled"]}
    eligible_organizers.update({key: row for key, row in organizers.items() if row.get("last_verified_at")})
    eligible, provenance = _current_opportunities(
        data_dir, list(eligible_organizers.values())
    )
    by_id = {row["opportunity_id"]: row for row in provenance}
    existing = {row["opportunity_id"]: row for row in bundle["opportunities"]}
    live_records = {row["opportunity_id"]: row for row in records}
    changes = []
    changed_ids = set()
    blocked = blocked_posts(data_dir)
    for key in [key for key, row in existing.items() if blocked & set(row.get("source_post_ids") or [])]:
        removed = existing.pop(key)
        changed_ids.add(key)
        changes.append({"change": "removed", "source_url": removed["source_url"],
                        "before": {"title": removed["title"], "start_date": removed.get("start_date")},
                        "after": None, "reason": "removed_on_request"})
        for source in evidence["sources"]:
            if source["dataset"] == "opportunities" and key in source["record_ids"]:
                source["record_ids"] = [item for item in source["record_ids"] if item != key]
                if not source["record_ids"] and source["status"] == "verified_publishable":
                    source["status"] = "checked_no_valid_results"
    dates = ("start_at", "start_date", "end_at", "end_date", "deadline_at", "deadline_date", "timezone")
    facts = ("title", "organizer_id", "location", "format", "registration_url", "time_commitment", "ccr_status", *dates)
    for incoming in eligible:
        key = incoming["opportunity_id"]
        record = by_id[key]
        if record["eligibility"]["decision"] not in {"auto_candidate", "human_approved"} or expiration_reason(incoming, now):
            continue
        organizer_id = incoming["organizer_id"]
        organizer = eligible_organizers.get(organizer_id)
        if organizer and not organizer.get("last_verified_at"):
            # The website needs a time: use when this post was read from the official profile.
            organizer = eligible_organizers[organizer_id] = {**organizer, "last_verified_at": incoming["verified_at"]}
        opportunity_date = _activity_date(incoming)
        raw_path = data_dir / f"{incoming.get('source_post_id', '')}.json"
        raw = read_json(raw_path) if raw_path.is_file() else {}
        caption = raw.get("caption_raw") or ""
        official = verified_official_activity(raw)
        reviewed_walk_in_support = bool(
            re.search(r"\b(?:academic(?: & career)? advising|career advising|student support|office hours)\b", caption, re.I)
            and re.search(r"\b(?:no booking required|no registration (?:is )?required|registration is not required|drop[ -]?ins? (?:are )?welcome)\b", caption, re.I)
        )
        reviewed_open_enrollment = (
            incoming["kind"] == "ongoing_opportunity"
            and record["eligibility"]["decision"] == "human_approved"
            and (_public_source_url(incoming.get("registration_url") or "") or reviewed_walk_in_support or (re.search(r"\b(?:review materials|practice questions|recordings?)\b", caption, re.I) and re.search(r"\b(?:discord server|request a recording)\b", caption, re.I)) or re.search(r"\b(?:apply|sign[ -]?up|interest form|waitlist|registration)\b", caption, re.I) and re.search(r"\blink in (?:our |the )?bio\b", caption, re.I))
        )
        confirmed_open_enrollment = incoming["kind"] == "ongoing_opportunity" and verified_open_enrollment(raw, incoming, now)
        if not organizer or not (opportunity_date or reviewed_open_enrollment or confirmed_open_enrollment):
            continue
        if incoming["kind"] == "ongoing_opportunity" and now - _parse_timestamp(incoming["verified_at"], "opportunity.verified_at") > ONGOING_REVIEW_AGE:
            continue
        # Only a current, reviewed factual weekly schedule may survive the public text projection.
        if not (reviewed_open_enrollment and reviewed_walk_in_support and re.fullmatch(
            r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)s \d{1,2}(?::\d{2})?\s*[ap]\.?m\.? – \d{1,2}(?::\d{2})?\s*[ap]\.?m\.?",
            incoming.get("time_commitment") or "", re.I)):
            incoming["time_commitment"] = None
        url = incoming["source_url"]
        if not url.startswith(("https://www.instagram.com/p/", "https://www.instagram.com/reel/", "https://www.instagram.com/tv/")) or not _public_source_url(url):
            continue
        if incoming.get("registration_url") and not _public_source_url(incoming["registration_url"]):
            continue
        previous = existing.get(key)
        if previous and (previous["source_url"] != url or previous.get("verified_at", "") > incoming["verified_at"]):
            continue
        # A freshly consolidated event may subsume public cards from earlier
        # single-post releases. Only replace them when their entire source
        # lineage is contained in the current group and their date agrees.
        source_ids = set(incoming["source_post_ids"])
        merged_ids = {other_id for other_id, row in existing.items()
                      if other_id != key and len(source_ids) > 1
                      and not key.startswith("club_session_") and not other_id.startswith("club_session_")
                      and row["kind"] == incoming["kind"] == "event"
                      and row["organizer_id"] == organizer_id
                      and row.get("start_date") and row["start_date"] == incoming.get("start_date")
                      and set(row["source_post_ids"]) and set(row["source_post_ids"]) <= source_ids
                      and row.get("verified_at", "") <= incoming["verified_at"]}
        renewal_due = (
            previous and incoming["kind"] == "ongoing_opportunity" and previous.get("verified_at", "") < incoming["verified_at"]
            and now - _parse_timestamp(previous["verified_at"], "opportunity.verified_at") >= ONGOING_RENEWAL_AGE
        )
        incoming["eligibility_note"] = public_eligibility(caption, incoming.get("eligibility_note"))
        if previous and not merged_ids and not renewal_due and all(previous.get(field) == incoming.get(field) for field in (*facts, "source_post_ids", "eligibility_note", *TAG_FIELDS)):
            continue
        if any(other_id != key and other_id not in merged_ids and (
            ((row["source_url"] == url or set(row["source_post_ids"]) & set(incoming["source_post_ids"]))
             and not (row["source_url"] == url and other_id.startswith("club_session_")
                      and key.startswith("club_session_") and (row["title"] != incoming["title"] or row.get("start_date") != incoming.get("start_date")))
             and not (row["source_url"] == url and row["kind"] != incoming["kind"] and (key.startswith("club_session_") or other_id.startswith("club_session_"))))
            or (row["organizer_id"] == incoming["organizer_id"]
                and session_name(row["title"]) == session_name(incoming["title"])
                and _activity_date(row) == opportunity_date)
        ) for other_id, row in existing.items()):
            continue
        for field in ("description", "responsibilities",
                      "start_date_text", "end_date_text", "deadline_date_text"):
            incoming[field] = None
        if not organizers.get(organizer_id, {}).get("last_verified_at"):
            source = organizer_sources.get(organizer_id) or organizer["profile_url"]
            if not _public_source_url(source):
                raise ValueError(f"New organizer {organizer_id} lacks a public source.")
            evidence["sources"].append({
                "source_id": f"organizers-{organizer_id}",
                "dataset": "organizers",
                "source_url": source,
                "status": "verified_publishable",
                "checked_at": organizer["last_verified_at"],
                "record_ids": [organizer_id],
                "usage_ref": review_ref,
            })
        organizers[organizer_id] = organizer
        # A removal on request can rebuild a live event from its other posts, so it is not new.
        _carry_first_publication(record, live_records, [key] if previous or key in live_records else sorted(merged_ids))
        for merged_id in sorted(merged_ids):
            old = existing.pop(merged_id)
            changed_ids.add(merged_id)
            changes.append({"change": "merged", "source_url": old["source_url"], "before": {field: old.get(field) for field in facts},
                            "after": {field: incoming.get(field) for field in facts}, "canonical_opportunity_id": key})
            for source in evidence["sources"]:
                if source["dataset"] == "opportunities" and merged_id in source["record_ids"]:
                    source["record_ids"] = list(dict.fromkeys(key if item == merged_id else item for item in source["record_ids"]))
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
        if official and (confirmed_open_enrollment or any(incoming.get("start_date") == correction["start_date"]
                                                          for correction in official.get("cohort_corrections", {}).values())):
            official_id = source_id + "-official"
            evidence["sources"][:] = [row for row in evidence["sources"] if row["source_id"] != official_id]
            evidence["sources"].append({"source_id": official_id, "dataset": "opportunities",
                                        "source_url": official["source_url"], "status": "verified_publishable",
                                        "checked_at": official["checked_at"], "record_ids": [key], "usage_ref": review_ref})
    bundle["opportunities"] = list(existing.values())
    bundle["organizers"] = list(organizers.values())
    records[:] = [row for row in records if row["opportunity_id"] not in changed_ids]
    records.extend(by_id[key] for key in sorted(changed_ids) if key in existing)
    return changes


def prepare_candidate(baseline_zip, pin_path, instagram_state, version, output, review_ref, now=None):
    pin = read_json(pin_path)
    if sha256(baseline_zip.read_bytes()).hexdigest() != pin["archiveSha256"]:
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

    live_clock = now is None
    now = now or datetime.now(timezone.utc)
    evidence = read_json(baseline / RELEASE_EVIDENCE)
    records = read_json(baseline / "dataset_provenance.json")["datasets"]["opportunities"]["records"]
    changes = merge_instagram_activities(bundle, records, evidence, instagram_state,
                                        output / "instagram", review_ref, now)
    # Reprocessing creates fresh verification evidence. Stamp the package after
    # that work and recheck expiry against the actual completion time.
    if live_clock:
        now = datetime.now(timezone.utc)
    expired = {}
    for row in bundle["opportunities"]:
        if not row["source_url"].startswith(("https://www.instagram.com/p/", "https://www.instagram.com/reel/", "https://www.instagram.com/tv/")):
            continue
        reason = expiration_reason(row, now)
        if not reason and row["kind"] == "ongoing_opportunity":
            verified = _parse_timestamp(row["verified_at"], "opportunity.verified_at")
            if now - verified > ONGOING_REVIEW_AGE:
                reason = "verification_expired"
        if reason:
            expired[row["opportunity_id"]] = (row, reason)
    changes.extend({"change": "expired", "source_url": row["source_url"],
                    "before": {"title": row["title"], "start_date": row["start_date"]}, "after": None,
                    "reason": reason}
                   for row, reason in expired.values())
    report = {"version": version, "baseline_version": pin["datasetVersion"],
              "instagram_activity_changes": changes}
    if not changes:
        return report

    manifest.update(dataset_version=version, generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    bundle["opportunities"] = [row for row in bundle["opportunities"] if row["opportunity_id"] not in expired]
    bundle["skills"] = used_skills(bundle)
    for source in evidence["sources"]:
        if source["dataset"] == "opportunities":
            source["record_ids"] = [key for key in source["record_ids"] if key not in expired]
            if not source["record_ids"] and source["status"] == "verified_publishable":
                source["status"] = "checked_no_valid_results"
    provenance = _provenance(bundle, [row for row in records if row["opportunity_id"] not in expired])
    _validate_release_evidence(bundle, evidence, CONTRACTS_DIR, for_publication=True)
    candidate = output / "candidate"
    candidate.mkdir()
    _write_package_files(candidate, bundle, provenance, evidence)
    validate_package(candidate)
    archive_path = output / "candidate.zip"
    with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
        for path in sorted(candidate.iterdir()):
            archive.write(path, path.name)
    digest = sha256(archive_path.read_bytes()).hexdigest()
    # Exercise production validation in temporary storage before requesting approval.
    with TemporaryDirectory(dir=output) as preflight:
        approve_archive(
            archive_path, digest, version, Path(preflight) / "validation-only",
            reviewer="validation-only", approved_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            approval_ref=review_ref, approve_instagram_batch=True,
        )
    return {**report, "sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_zip", type=Path)
    parser.add_argument("pin", type=Path)
    parser.add_argument("instagram_state", type=Path)
    parser.add_argument("version")
    parser.add_argument("output", type=Path)
    parser.add_argument("--review-ref", required=True)
    args = parser.parse_args()
    report = prepare_candidate(args.baseline_zip, args.pin, args.instagram_state, args.version,
                               args.output, args.review_ref)
    (args.output / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
