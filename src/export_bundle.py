"""Offline D7 package assembly, validation, and publication gate."""

import argparse
import hashlib
import json
import logging
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from referencing import Registry, Resource

from src.market_export import _skill_catalog, calculate_market_statistics


ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = ROOT / "contracts"
RESOURCES_DIR = ROOT / "resources"
DATA_DIR = ROOT / "data" / "opportunities"
LOGGER = logging.getLogger("src.export_bundle")
VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
PRODUCTION_SCHEMA = "2.0.0"
ONGOING_REVIEW_AGE = timedelta(days=30)
RELEASE_EVIDENCE = "release_evidence.json"
RELEASE_ATTESTATION = "release_attestation.json"
BUNDLE_SIDECARS = {
    "manifest.json": "manifest",
    "market_jobs.json": "market_jobs",
    "skills.json": "skills",
    "organizers.json": "organizers",
    "courses.json": "courses",
    "learning_resources.json": "resources",
    "opportunities.json": "opportunities",
}
D7_CHECKSUM_FILES = frozenset({
    "bundle.json",
    *BUNDLE_SIDECARS,
    "reference_statistics.json",
    "dataset_provenance.json",
    "release_attestation.template.json",
})
ATTESTATION_CHECKS = (
    "role_classifications",
    "course_evidence",
    "opportunity_dates",
)


class BundleValidationError(ValueError):
    """Raised when a package is malformed or fails the publication gate."""


class ExpiredOpportunityError(BundleValidationError):
    """Raised when a publication candidate contains an expired opportunity."""


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise BundleValidationError(f"Cannot read valid JSON from {path}: {error}") from error


def _schemas(contracts_dir: Path) -> tuple[dict, Registry]:
    schema_files = list((contracts_dir / "schemas").glob("*.schema.json"))
    if not schema_files:
        raise BundleValidationError(f"No contract schemas found under {contracts_dir}.")
    schemas = [_read_json(path) for path in schema_files]
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema))
        for schema in schemas
    )
    return {schema["$id"].rsplit("/", 1)[-1]: schema for schema in schemas}, registry


def _validate_document(value, schema_name: str, contracts_dir: Path) -> None:
    schemas, registry = _schemas(contracts_dir)
    try:
        Draft202012Validator(
            schemas[schema_name], registry=registry, format_checker=FormatChecker()
        ).validate(value)
    except ValidationError as error:
        location = "/".join(map(str, error.absolute_path)) or "<root>"
        raise BundleValidationError(f"{schema_name} validation failed at {location}: {error.message}") from error


def _unique_values(items: list[dict], field: str, dataset: str) -> set[str]:
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise BundleValidationError(f"{dataset} must be a list of objects.")
    values = [item.get(field) for item in items]
    if any(not isinstance(value, str) or not value for value in values):
        raise BundleValidationError(f"{dataset} contains a missing or invalid {field}.")
    if len(values) != len(set(values)):
        raise BundleValidationError(f"{dataset} contains duplicate {field} values.")
    return set(values)


def _parse_timestamp(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as error:
        raise BundleValidationError(f"{field} is not a valid timestamp: {value!r}.") from error
    if parsed.tzinfo is None:
        raise BundleValidationError(f"{field} must include a timezone.")
    return parsed.astimezone(timezone.utc)


def _ensure_disjoint_paths(source: Path, destination: Path, message: str) -> None:
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    try:
        destination.relative_to(source)
        overlaps = True
    except ValueError:
        try:
            source.relative_to(destination)
            overlaps = True
        except ValueError:
            overlaps = False
    if overlaps:
        raise ValueError(message)


def _check_date_order(bundle: dict) -> None:
    manifest = bundle["manifest"]
    collected_from, collected_to = manifest["collected_from"], manifest["collected_to"]
    if collected_from and collected_to:
        if _parse_timestamp(collected_from, "manifest.collected_from") > _parse_timestamp(
            collected_to, "manifest.collected_to"
        ):
            raise BundleValidationError("Market collection start is later than its end.")
    posting_from, posting_to = manifest["posting_from"], manifest["posting_to"]
    if posting_from and posting_to and date.fromisoformat(posting_from) > date.fromisoformat(posting_to):
        raise BundleValidationError("Market posting start is later than its end.")

    for job in bundle["market_jobs"]:
        first_seen = _parse_timestamp(job["first_seen_at"], "market job first_seen_at")
        last_seen = _parse_timestamp(job["last_seen_at"], "market job last_seen_at")
        if last_seen < first_seen:
            raise BundleValidationError(f"Market job {job['job_key']} has reversed seen dates.")
        if job["posted_at"] and job["posted_date"]:
            posted_at = _parse_timestamp(job["posted_at"], "market job posted_at")
            if posted_at.date() != date.fromisoformat(job["posted_date"]):
                raise BundleValidationError(
                    f"Market job {job['job_key']} posted_at does not match posted_date."
                )

    for opportunity in bundle["opportunities"]:
        for start_key, end_key in (("start_date", "end_date"), ("start_at", "end_at")):
            start, end = opportunity[start_key], opportunity[end_key]
            if not start or not end:
                continue
            if start_key.endswith("_at"):
                ordered = _parse_timestamp(start, start_key) <= _parse_timestamp(end, end_key)
            else:
                ordered = date.fromisoformat(start) <= date.fromisoformat(end)
            if not ordered:
                raise BundleValidationError(
                    f"Opportunity {opportunity['opportunity_id']} has an end before its start."
                )


def validate_bundle(
    bundle: dict,
    contracts_dir: Path = CONTRACTS_DIR,
    *,
    for_publication: bool = False,
) -> None:
    """Validate shared JSON Schemas plus package-wide uniqueness and references."""
    contracts_dir = Path(contracts_dir)
    schemas, registry = _schemas(contracts_dir)
    manifest = bundle.get("manifest") if isinstance(bundle, dict) else None
    if isinstance(manifest, dict) and manifest.get("schema_version") == PRODUCTION_SCHEMA:
        overlays = contracts_dir / "production" / PRODUCTION_SCHEMA
        if not (overlays / "manifest.schema.json").is_file():
            raise BundleValidationError("Production manifest schema is missing.")
        for path in overlays.glob("*.schema.json"):
            schema = _read_json(path)
            schemas[path.name] = schema
            registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(
        schemas["bundle.schema.json"],
        registry=registry,
        format_checker=FormatChecker(),
    )
    errors = sorted(
        validator.iter_errors(bundle),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        details = "; ".join(
            f"{'/'.join(str(part) for part in error.absolute_path) or '<root>'}: "
            f"{error.message}"
            for error in errors[:10]
        )
        raise BundleValidationError(f"Bundle contract validation failed: {details}")

    manifest = bundle["manifest"]
    if not VERSION_PATTERN.fullmatch(manifest["dataset_version"]):
        raise BundleValidationError("dataset_version must use semantic version format.")
    if manifest["run_status"] == "failed":
        raise BundleValidationError("Failed market runs cannot be packaged.")
    if manifest["sample_count"] != len(bundle["market_jobs"]):
        raise BundleValidationError("manifest.sample_count does not match market_jobs.")

    job_keys = _unique_values(bundle["market_jobs"], "job_key", "market_jobs")
    if len(job_keys) != len(bundle["market_jobs"]):
        raise BundleValidationError("market_jobs contains duplicate IDs.")
    for job in bundle["market_jobs"]:
        if job["source_job_id"] is None or job["job_key"] != (
            f"{job['source']}:{job['source_job_id']}"
        ):
            raise BundleValidationError(f"Market job key does not match its source ID: {job['job_key']}.")
    skill_ids = _unique_values(bundle["skills"], "skill_id", "skills")
    organizer_ids = _unique_values(bundle["organizers"], "organizer_id", "organizers")
    _unique_values(bundle["courses"], "course_id", "courses")
    _unique_values(bundle["resources"], "resource_id", "resources")
    _unique_values(bundle["opportunities"], "opportunity_id", "opportunities")

    referenced_skills = {
        skill_id
        for job in bundle["market_jobs"]
        for skill_id in job["technical_skill_ids"] + job["soft_skill_ids"]
    }
    referenced_skills.update(
        skill_id
        for course in bundle["courses"]
        for skill_id in course["candidate_skill_ids"]
    )
    referenced_skills.update(
        skill_id
        for resource in bundle["resources"] + bundle["opportunities"]
        for skill_id in resource["skill_ids"]
    )
    if not referenced_skills <= skill_ids:
        missing = sorted(referenced_skills - skill_ids)
        raise BundleValidationError(f"Bundle references unknown skill IDs: {missing[:10]}.")
    if any(item["organizer_id"] not in organizer_ids for item in bundle["opportunities"]):
        raise BundleValidationError("An opportunity references an unknown organizer.")

    assigned_posts = {}
    assigned_titles = {}
    for item in bundle["opportunities"]:
        for post_id in item["source_post_ids"]:
            previous = assigned_posts.setdefault(post_id, item)
            # The website rejects the whole release when two sessions of one post
            # share a title, whatever their dates. Keep this rule identical to its
            # checkCrossRecords so a mismatch stops here, before approval.
            if previous is not item and not (
                previous["opportunity_id"].startswith("club_session_")
                and item["opportunity_id"].startswith("club_session_")
                and item["source_post_ids"] == previous["source_post_ids"] == [post_id]
                and item["source_url"] == previous["source_url"]
                and item["organizer_id"] == previous["organizer_id"]
                and item["title"].lower() not in assigned_titles[post_id]
            ):
                raise BundleValidationError("A source post is assigned to multiple opportunities.")
            assigned_titles.setdefault(post_id, set()).add(item["title"].lower())
    for opportunity in bundle["opportunities"]:
        if opportunity["review_status"] != "approved" or opportunity["change_pending"]:
            raise BundleValidationError(
                f"Opportunity {opportunity['opportunity_id']} is not currently approved."
            )

    _check_date_order(bundle)
    if for_publication and manifest["run_status"] != "complete":
        raise BundleValidationError(
            "Publication is blocked because the reused market dataset is not complete."
        )
    if for_publication:
        organizer_by_id = {
            organizer["organizer_id"]: organizer for organizer in bundle["organizers"]
        }
        for opportunity in bundle["opportunities"]:
            organizer = organizer_by_id[opportunity["organizer_id"]]
            if not organizer["enabled"] or organizer["last_verified_at"] is None:
                raise BundleValidationError(
                    f"Opportunity {opportunity['opportunity_id']} has an unverified organizer."
                )


def _verify_checksums(
    package_dir: Path, required_files: frozenset[str] = frozenset({"bundle.json"}),
    *, exact: bool = False,
) -> dict[str, str]:
    checksum_path = package_dir / "SHA256SUMS.txt"
    if checksum_path.is_symlink() or not checksum_path.is_file():
        raise BundleValidationError(f"Package checksum file is missing or unsafe: {checksum_path}.")
    try:
        lines = checksum_path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError) as error:
        raise BundleValidationError(f"Cannot read package checksums: {error}") from error
    entries = {}
    for line in lines:
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_][A-Za-z0-9_.-]*)", line)
        if not match:
            raise BundleValidationError("Package checksum file has an invalid entry.")
        digest, filename = match.groups()
        if filename.endswith(".") or re.fullmatch(
            r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?", filename, re.IGNORECASE
        ):
            raise BundleValidationError(f"Unsafe checksum filename: {filename}.")
        if filename.casefold() in entries:
            raise BundleValidationError(f"Duplicate checksum entry for {filename}.")
        entries[filename.casefold()] = (filename, digest)
    missing = required_files - {filename for filename, _ in entries.values()}
    if missing:
        raise BundleValidationError(f"Package checksums do not cover: {', '.join(sorted(missing))}.")
    if exact and (
        {filename for filename, _ in entries.values()} != required_files
        or {path.name for path in package_dir.iterdir()} != required_files | {"SHA256SUMS.txt"}
    ):
        raise BundleValidationError("Formal package contains unexpected files or checksum entries.")
    for filename, expected in entries.values():
        path = package_dir / filename
        if path.is_symlink() or path.resolve().parent != package_dir.resolve() or not path.is_file():
            raise BundleValidationError(f"Checksum entry references a missing or unsafe file: {filename}.")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise BundleValidationError(f"Package checksum mismatch: {filename}.")
    return {filename: digest for filename, digest in entries.values()}


def _candidate_digest(checksums: dict[str, str]) -> str:
    ledger = "".join(
        f"{checksums[name]}  {name}\n"
        for name in sorted(checksums)
        if name != RELEASE_ATTESTATION
    )
    return hashlib.sha256(ledger.encode("ascii")).hexdigest()


def _public_source_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        host = url.hostname.removesuffix(".") if url.hostname else None
        if host and re.fullmatch(r"[.0-9]+|[0-9a-f:]+", host):
            return False  # Release evidence uses named source operators, never IP literals.
    except ValueError:
        return False
    return bool(
        url.scheme == "https"
        and host
        and "." in host
        and not url.username
        and not url.password
        and not host.endswith((".example", ".test", ".invalid", ".localhost"))
        and not any(host == reserved or host.endswith("." + reserved)
                    for reserved in ("example.com", "example.org", "example.net"))
    )


def _validate_release_evidence(
    bundle: dict, evidence: dict, contracts_dir: Path, *, for_publication: bool,
) -> None:
    from config.settings import QUERY_MATRICES, SEARCH_QUERIES

    _validate_document(evidence, "release-evidence.schema.json", contracts_dir)
    manifest = bundle["manifest"]
    market = evidence["market"]
    history = evidence.get("market_history")
    for key in ("query_config_version", "collected_to"):
        if market[key] != manifest[key]:
            raise BundleValidationError(f"Market release evidence {key} differs from the manifest.")
    latest_job_count = manifest["sample_count"]
    if history is None:
        if market["collected_from"] != manifest["collected_from"]:
            raise BundleValidationError("Market release evidence collected_from differs from the manifest.")
    else:
        historical_ids = set(history["historical_job_ids"])
        latest_ids = set(history["latest_job_ids"])
        latest_job_count = len(latest_ids)
        bundled_ids = {row["source_job_id"] for row in bundle["market_jobs"]}
        if historical_ids | latest_ids != bundled_ids:
            raise BundleValidationError("Historical and latest market IDs do not reconcile to the bundle.")
        if not market["collected_from"] or not market["collected_to"]:
            raise BundleValidationError("Cumulative market evidence requires a dated latest run.")
        historical_start = _parse_timestamp(history["collected_from"], "market_history.collected_from")
        historical_end = _parse_timestamp(history["collected_to"], "market_history.collected_to")
        latest_start = _parse_timestamp(market["collected_from"], "market.collected_from")
        latest_end = _parse_timestamp(market["collected_to"], "market.collected_to")
        if not historical_start <= historical_end <= latest_start <= latest_end or (
            history["collected_from"] != manifest["collected_from"]
        ):
            raise BundleValidationError("Historical and latest market collection windows do not reconcile.")
    matrix = {(task["role_family"], task["search_level"])
              for task in QUERY_MATRICES.get(market["query_config_version"], SEARCH_QUERIES)}
    queries = market["queries"]
    observed = {(row["role_id"], row["career_level"]) for row in queries}
    if len(observed) != len(queries) or not observed <= matrix:
        raise BundleValidationError("Market release evidence repeats or adds query matrix entries.")
    for row in queries:
        status, attempts, count = row["status"], row["attempts"], row["result_count"]
        if status == "verified_publishable":
            valid = attempts > 0 and count is not None and count > 0
        elif status == "checked_no_valid_results":
            valid = attempts > 0 and count == 0
        elif status == "collection_failed":
            valid = count is None
        else:
            valid = attempts == 0 and count is None
        if not valid:
            raise BundleValidationError("Market release evidence has inconsistent query status and counts.")
    if (
        market["raw_rows"] != sum(row["result_count"] or 0 for row in queries)
        or market["unique_source_jobs"] > market["raw_rows"]
    ):
        raise BundleValidationError("Market release evidence has inconsistent raw or deduplicated counts.")

    expected_ids = {
        dataset: {row[id_field] for row in bundle[dataset]}
        for dataset, id_field in (
            ("courses", "course_id"), ("resources", "resource_id"),
            ("organizers", "organizer_id"), ("opportunities", "opportunity_id"),
        )
    }
    covered = {dataset: set() for dataset in expected_ids}
    inspected_opportunity_sources = False
    latest = _parse_timestamp(manifest["generated_at"], "manifest.generated_at")
    sources = evidence["sources"]
    _unique_values(sources, "source_id", "Release sources")
    for row in sources:
        dataset, status = row["dataset"], row["status"]
        checked_at, record_ids = row["checked_at"], set(row["record_ids"])
        if (status == "not_checked") != (checked_at is None):
            raise BundleValidationError("Release source check time does not match its status.")
        if checked_at and _parse_timestamp(checked_at, "source.checked_at") > latest:
            raise BundleValidationError("Release source check time falls after candidate build.")
        if (status == "verified_publishable") != bool(record_ids) or not record_ids <= expected_ids[dataset]:
            raise BundleValidationError("Release source lists invalid or missing published record IDs.")
        if row["usage_ref"] and _public_source_url(row["source_url"]):
            covered[dataset].update(record_ids)
        if dataset == "opportunities" and status in {"verified_publishable", "checked_no_valid_results"}:
            inspected_opportunity_sources |= _public_source_url(row["source_url"])
    if not for_publication:
        return
    if evidence["data_mode"] != "real":
        raise BundleValidationError("Synthetic data cannot be published.")
    if (
        observed != matrix
        or any(row["result_count"] is None for row in queries)
        or market["query_config_version"] not in QUERY_MATRICES
        or not market["collected_from"] or not market["collected_to"]
        or _parse_timestamp(market["collected_to"], "market.collected_to") > latest
        or not market["usage_ref"]
        or not 0 < latest_job_count <= market["unique_source_jobs"]
        or (history is not None and not history["usage_ref"])
    ):
        raise BundleValidationError("Market release evidence is incomplete for publication.")
    if not expected_ids["courses"] or not expected_ids["resources"] or not inspected_opportunity_sources:
        raise BundleValidationError("Publication requires course, resource, and checked opportunity sources.")
    if any(covered[dataset] != ids for dataset, ids in expected_ids.items()):
        raise BundleValidationError("Publication requires a verified source and usage reference for every public record.")
    if any(row["source"] != "jsearch" for row in bundle["market_jobs"]):
        raise BundleValidationError("Market records must match the JSearch collection source.")
    for dataset, field in (
        ("market_jobs", "source_url"), ("courses", "official_url"),
        ("resources", "source_url"), ("organizers", "profile_url"), ("opportunities", "source_url"),
        ("opportunities", "registration_url"),
    ):
        if any(
            not _public_source_url(row[field] or "")
            for row in bundle[dataset]
            if field not in {"registration_url", "source_url"} or row[field] is not None
        ):
            raise BundleValidationError(f"Publication requires real HTTPS source URLs for {dataset}.")


def _validate_provenance(bundle: dict, provenance: dict, *, for_publication: bool = False) -> None:
    if not isinstance(provenance, dict):
        raise BundleValidationError("Dataset provenance must be an object.")
    if provenance.get("generated_at") != bundle["manifest"]["generated_at"]:
        raise BundleValidationError("Provenance generated_at does not match the bundle manifest.")
    datasets = provenance.get("datasets")
    if not isinstance(datasets, dict):
        raise BundleValidationError("Dataset provenance has no datasets object.")
    market = datasets.get("market_jobs", {})
    if not isinstance(market, dict):
        raise BundleValidationError("Market provenance must be an object.")
    if (
        market.get("source") != "jsearch"
        or market.get("collected_from") != bundle["manifest"]["collected_from"]
        or market.get("collected_to") != bundle["manifest"]["collected_to"]
    ):
        raise BundleValidationError("Market provenance does not match the reused JSearch data.")

    opportunities = datasets.get("opportunities", {})
    if not isinstance(opportunities, dict):
        raise BundleValidationError("Opportunity provenance must be an object.")
    production = bundle["manifest"]["schema_version"] == PRODUCTION_SCHEMA
    collection_rows = opportunities.get("records")
    if not isinstance(collection_rows, list):
        raise BundleValidationError("Opportunity collection provenance must be a list.")
    by_opportunity = _unique_values(
        collection_rows, "opportunity_id", "opportunity provenance"
    )
    expected_opportunities = {
        item["opportunity_id"]: set(item["source_post_ids"])
        for item in bundle["opportunities"]
    }
    if by_opportunity != set(expected_opportunities):
        raise BundleValidationError("Opportunity provenance does not match approved opportunities.")
    all_first_seen, all_last_seen = [], []
    source_types = set()
    for row in collection_rows:
        if not isinstance(row, dict):
            raise BundleValidationError("Opportunity provenance records must be objects.")
        eligibility = row.get("eligibility")
        if not isinstance(eligibility, dict) or eligibility.get("decision") not in {
            "auto_candidate", "human_approved"
        }:
            raise BundleValidationError("Opportunity provenance must identify automatic or human eligibility.")
        if for_publication and production and eligibility["decision"] != "human_approved":
            raise BundleValidationError("Each production opportunity requires current human approval.")
        opportunity = next(item for item in bundle["opportunities"]
                           if item["opportunity_id"] == row["opportunity_id"])
        source_type = row.get("source", "instagram")
        if source_type != "instagram" and (
            not production or source_type != "official" or eligibility["decision"] != "human_approved"
        ):
            raise BundleValidationError("Official opportunity provenance requires human approval.")
        source_types.add(source_type)
        if eligibility.get("content_revision") != opportunity["content_revision"]:
            raise BundleValidationError("Opportunity eligibility revision does not match the bundle.")
        _parse_timestamp(eligibility.get("evaluated_at"), "eligibility.evaluated_at")
        # Absent for activities published before this was recorded; None until approval.
        if "first_published_at" in row and (row["first_published_at"] is not None or for_publication):
            _parse_timestamp(row["first_published_at"], "opportunity first_published_at")
        post_rows = row.get("source_post_ids")
        if not isinstance(post_rows, list) or any(
            not isinstance(post, dict) for post in post_rows
        ):
            raise BundleValidationError("Opportunity source-post provenance must be a list.")
        post_ids = _unique_values(post_rows, "source_post_id", "opportunity source-post provenance")
        if post_ids != expected_opportunities[row["opportunity_id"]]:
            raise BundleValidationError("Opportunity source-post provenance does not match its bundle record.")
        for post in post_rows:
            first = _parse_timestamp(post.get("first_seen_at"), "opportunity first_seen_at")
            last = _parse_timestamp(post.get("last_seen_at"), "opportunity last_seen_at")
            fetched = _parse_timestamp(post.get("last_fetched_at"), "opportunity last_fetched_at")
            if first > last or fetched < last:
                raise BundleValidationError(
                    f"Opportunity source post {post['source_post_id']} has inconsistent collection times."
                )
            all_first_seen.append(post["first_seen_at"])
            all_last_seen.append(post["last_seen_at"])
    expected_from = min(all_first_seen, default=None)
    expected_to = max(all_last_seen, default=None)
    if opportunities.get("collected_from") != expected_from or opportunities.get("collected_to") != expected_to:
        raise BundleValidationError("Opportunity dataset collection range is incorrect.")
    expected_source = "mixed" if len(source_types) > 1 else next(iter(source_types), "instagram")
    if opportunities.get("source") != expected_source:
        raise BundleValidationError("Opportunity dataset source disagrees with record provenance.")

    for dataset_name, id_field, bundle_key in (
        ("courses", "course_id", "courses"),
        ("resources", "resource_id", "resources"),
        ("organizers", "organizer_id", "organizers"),
    ):
        item = datasets.get(dataset_name, {})
        if not isinstance(item, dict):
            raise BundleValidationError(f"{dataset_name} provenance must be an object.")
        records = item.get("records")
        if item.get("timestamp_field") != "verified_at" and dataset_name != "organizers":
            raise BundleValidationError(f"{dataset_name} must identify verified_at timestamps.")
        if dataset_name == "organizers" and item.get("timestamp_field") != "last_verified_at":
            raise BundleValidationError("Organizers must identify last_verified_at timestamps.")
        if not isinstance(records, list):
            raise BundleValidationError(f"{dataset_name} provenance records must be a list.")
        ids = _unique_values(records, id_field, f"{dataset_name} provenance")
        expected = {
            record[id_field]: record["last_verified_at" if dataset_name == "organizers" else "verified_at"]
            for record in bundle[bundle_key]
        }
        actual = {
            record[id_field]: record.get("last_verified_at" if dataset_name == "organizers" else "verified_at")
            for record in records
        }
        if ids != set(expected) or actual != expected:
            raise BundleValidationError(f"{dataset_name} provenance does not match bundle records.")
        for value in actual.values():
            if value is not None:
                _parse_timestamp(value, f"{dataset_name} verification timestamp")


def _validate_statistics(statistics: dict, market_jobs: list[dict], contracts_dir: Path) -> None:
    schemas, registry = _schemas(Path(contracts_dir))
    validator = Draft202012Validator(schemas["market-statistics.schema.json"], registry=registry)
    try:
        validator.validate(statistics)
    except ValidationError as error:
        raise BundleValidationError(f"Reference statistics contract validation failed: {error.message}") from error

    expected = calculate_market_statistics(market_jobs)
    for field in ("job_count", "analyzable_description_count"):
        if statistics[field] != expected[field]:
            raise BundleValidationError(f"Reference statistics {field} does not match market_jobs.")
    _unique_values(statistics["skills"], "skill_id", "Reference statistics")
    actual_rows = {row["skill_id"]: row for row in statistics["skills"]}
    expected_rows = {row["skill_id"]: row for row in expected["skills"]}
    if actual_rows != expected_rows:
        raise BundleValidationError("Reference statistics skill rows do not match market_jobs.")


def validate_package(
    package_dir: Path,
    contracts_dir: Path = CONTRACTS_DIR,
    *,
    for_publication: bool = False,
    require_provenance: bool = True,
    attestation_path: Path | None = None,
) -> dict:
    """Validate a D7 package. The legacy keyword is retained for callers."""
    package_dir = Path(package_dir)
    required_files = D7_CHECKSUM_FILES
    attestation = package_dir / RELEASE_ATTESTATION
    if attestation.exists() or attestation.is_symlink():
        required_files = required_files | {attestation.name}
    _verify_checksums(package_dir, required_files)
    bundle = _read_json(package_dir / "bundle.json")
    validate_bundle(bundle, contracts_dir, for_publication=for_publication)
    production = bundle["manifest"]["schema_version"] == PRODUCTION_SCHEMA
    if production:
        required_files |= {RELEASE_EVIDENCE}
        checksums = _verify_checksums(package_dir, required_files, exact=True)
        _validate_release_evidence(
            bundle, _read_json(package_dir / RELEASE_EVIDENCE), contracts_dir,
            for_publication=for_publication,
        )
    for filename, key in BUNDLE_SIDECARS.items():
        if _read_json(package_dir / filename) != bundle[key]:
            raise BundleValidationError(f"{filename} does not match bundle.json.")
    _validate_statistics(
        _read_json(package_dir / "reference_statistics.json"), bundle["market_jobs"], contracts_dir
    )
    _validate_provenance(
        bundle, _read_json(package_dir / "dataset_provenance.json"), for_publication=for_publication,
    )
    if for_publication:
        from src.opportunities.temporal import expiration_reason
        now = datetime.now(timezone.utc)
        for opportunity in bundle["opportunities"]:
            expired = expiration_reason(opportunity, now)
            if expired:
                raise ExpiredOpportunityError(
                    f"Opportunity {opportunity['opportunity_id']} contains an expired date: {expired}."
                )
            if production:
                verified = _parse_timestamp(opportunity["verified_at"], "opportunity.verified_at")
                updated_at = opportunity["source_updated_at"]
                if (
                    verified > now
                    or (updated_at and _parse_timestamp(updated_at, "opportunity.source_updated_at") > verified)
                    or (opportunity["kind"] == "ongoing_opportunity" and now - verified > ONGOING_REVIEW_AGE)
                ):
                    raise BundleValidationError(
                        f"Opportunity {opportunity['opportunity_id']} does not have a current verification."
                    )
        if not production:
            raise BundleValidationError("Publication requires the formal schema version 2.0.0.")
    if production and (for_publication or attestation.exists()):
        if attestation.exists() and attestation_path is not None:
            raise BundleValidationError("Validate an embedded attestation without an external replacement.")
        _validate_attestation(
            attestation_path or attestation, bundle["manifest"], _candidate_digest(checksums),
            contracts_dir,
        )
    return bundle


def _publishable_instagram_drafts(data_dir: Path):
    from src.opportunities.review import effective_publishable_opportunity
    from src.opportunities.extract import opportunity_variants

    for draft_path in sorted((data_dir / "drafts").glob("*.json")):
        draft = _read_json(draft_path)
        parent = draft["opportunity"]
        raw_path = data_dir / f"{parent['source_post_id']}.json"
        override_path = data_dir / "review_overrides" / f"{parent['opportunity_id']}.json"
        sessions = []
        if raw_path.is_file() and not override_path.is_file() and not draft.get("exclusion_reason"):
            raw = _read_json(raw_path)
            sessions = opportunity_variants(draft, raw, data_dir / "ocr")
        for session in sessions or [draft]:
            candidate = effective_publishable_opportunity(session, data_dir)
            if candidate is not None:
                yield candidate


def session_name(title: str) -> str:
    """The activity name without the date label added by _separate_session_titles."""
    return re.sub(r" — [A-Z][a-z]{2} \d{1,2}(?:, \d{2}:\d{2})?$", "", title.strip()).casefold()


def _separate_session_titles(opportunities: list[dict]) -> None:
    """Add the date (and time if needed) to same-named sessions of one post."""

    def day(item):
        return f"{date.fromisoformat(item['start_date']):%b} {int(item['start_date'][8:])}" if item.get("start_date") else None

    def day_and_time(item):
        if not item.get("start_at") or not day(item):
            return None
        local = _parse_timestamp(item["start_at"], "opportunity.start_at").astimezone(ZoneInfo("America/Toronto"))
        return f"{day(item)}, {local:%H:%M}"

    groups = {}
    for item in opportunities:
        if item["opportunity_id"].startswith("club_session_"):
            groups.setdefault((item["source_url"], item["title"].lower()), []).append(item)
    for sessions in groups.values():
        if len(sessions) < 2:
            continue
        for label in (day, day_and_time):
            labels = [label(item) for item in sessions]
            if None not in labels and len(set(labels)) == len(labels):
                for item, text in zip(sessions, labels):
                    item["title"] = f"{item['title']} — {text}"
                break


def _current_opportunities(data_dir: Path, organizers: list[dict]) -> tuple[list[dict], list[dict]]:
    from src.opportunities.drafts import has_usable_evidence

    organizer_by_id = {item["organizer_id"]: item for item in organizers}
    approved, collection_rows = [], []
    for candidate in _publishable_instagram_drafts(data_dir):
        # Shared v1 bundle uses approved for release eligibility, not proof of a
        # human review. Preserve the actual decision in dataset provenance.
        opportunity = {**candidate["opportunity"], "review_status": "approved", "change_pending": False}
        organizer = organizer_by_id.get(opportunity["organizer_id"])
        if not organizer or not organizer.get("enabled"):
            LOGGER.warning(
                "Omitting approved opportunity %s: organizer is missing or disabled.",
                opportunity["opportunity_id"],
            )
            continue
        raw_post_ids = opportunity["source_post_ids"] or [opportunity["source_post_id"]]
        post_collections = []
        for post_id in raw_post_ids:
            raw_path = data_dir / f"{post_id}.json"
            if not raw_path.is_file():
                raise BundleValidationError(
                    f"Approved opportunity {opportunity['opportunity_id']} lacks source snapshot {post_id}."
                )
            raw = _read_json(raw_path)
            if not has_usable_evidence(raw, data_dir):
                raise BundleValidationError(
                    f"Approved opportunity {opportunity['opportunity_id']} has no usable source evidence."
                )
            first_seen = raw.get("first_seen_at")
            last_seen = raw.get("last_seen_at")
            last_fetched = raw.get("last_fetched_at")
            if not first_seen or not last_seen or not last_fetched:
                raise BundleValidationError(f"Source snapshot {post_id} lacks collection timestamps.")
            if _parse_timestamp(first_seen, f"{post_id}.first_seen_at") > _parse_timestamp(
                last_seen, f"{post_id}.last_seen_at"
            ):
                raise BundleValidationError(f"Source snapshot {post_id} has reversed collection timestamps.")
            if _parse_timestamp(last_fetched, f"{post_id}.last_fetched_at") < _parse_timestamp(
                last_seen, f"{post_id}.last_seen_at"
            ):
                raise BundleValidationError(f"Source snapshot {post_id} was fetched before it was last seen.")
            post_collections.append(
                {
                    "source_post_id": post_id,
                    "first_seen_at": first_seen,
                    "last_seen_at": last_seen,
                    "last_fetched_at": raw["last_fetched_at"],
                }
            )
        approved.append(opportunity)
        collection_rows.append(
            {
                "opportunity_id": opportunity["opportunity_id"],
                "source_post_ids": post_collections,
                "eligibility": candidate["eligibility"],
            }
        )
    _separate_session_titles(approved)
    return approved, collection_rows


def _provenance(bundle: dict, opportunity_collections: list[dict]) -> dict:
    manifest = bundle["manifest"]
    posts = [
        post
        for record in opportunity_collections
        for post in record["source_post_ids"]
    ]
    opportunity_sources = {record.get("source", "instagram") for record in opportunity_collections}
    return {
        "generated_at": manifest["generated_at"],
        "datasets": {
            "market_jobs": {
                "source": "jsearch",
                "collected_from": manifest["collected_from"],
                "collected_to": manifest["collected_to"],
            },
            "opportunities": {
                "source": "mixed" if len(opportunity_sources) > 1 else next(iter(opportunity_sources), "instagram"),
                "collected_from": min(
                    (post["first_seen_at"] for post in posts), default=None
                ),
                "collected_to": max(
                    (post["last_seen_at"] for post in posts), default=None
                ),
                "records": opportunity_collections,
            },
            "courses": {
                "timestamp_field": "verified_at",
                "records": [
                    {"course_id": item["course_id"], "verified_at": item["verified_at"]}
                    for item in bundle["courses"]
                ],
            },
            "resources": {
                "timestamp_field": "verified_at",
                "records": [
                    {"resource_id": item["resource_id"], "verified_at": item["verified_at"]}
                    for item in bundle["resources"]
                ],
            },
            "organizers": {
                "timestamp_field": "last_verified_at",
                "records": [
                    {
                        "organizer_id": item["organizer_id"],
                        "last_verified_at": item["last_verified_at"],
                    }
                    for item in bundle["organizers"]
                ],
            },
        },
    }


def _write_checksums(package_dir: Path) -> None:
    checksums = []
    for path in sorted(package_dir.iterdir()):
        if path.name == "SHA256SUMS.txt":
            continue
        checksums.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")
    (package_dir / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", encoding="ascii")


def _write_package_files(
    package_dir: Path, bundle: dict, provenance: dict, release_evidence: dict | None = None,
) -> None:
    files = {
        "bundle.json": bundle,
        **{filename: bundle[key] for filename, key in BUNDLE_SIDECARS.items()},
        "reference_statistics.json": calculate_market_statistics(bundle["market_jobs"]),
        "dataset_provenance.json": provenance,
        "release_attestation.template.json": {
            "dataset_version": bundle["manifest"]["dataset_version"],
            "reviewer": "",
            "confirmed_at": "",
            "confirmations": {name: False for name in ATTESTATION_CHECKS},
        },
    }
    if release_evidence is not None:
        files[RELEASE_EVIDENCE] = release_evidence
        template = files["release_attestation.template.json"]
        template.update({"candidate_sha256": "", "approval_ref": ""})
        template["confirmations"]["sources_and_usage"] = False
    for filename, value in files.items():
        (package_dir / filename).write_text(
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    _write_checksums(package_dir)


def _load_market_bundle(
    package_dir: Path,
    contracts_dir: Path,
    upgrade_legacy_manifest: bool,
) -> dict:
    package_dir = Path(package_dir)
    _verify_checksums(package_dir)
    bundle = _read_json(package_dir / "bundle.json")
    manifest_schema = _read_json(
        Path(contracts_dir) / "schemas" / "manifest.schema.json"
    )
    current_schema_version = manifest_schema["properties"]["schema_version"]["const"]
    if bundle["manifest"].get("schema_version") != current_schema_version:
        if (
            bundle["manifest"].get("schema_version") != "1.0.0"
            or current_schema_version != "1.1.0"
            or not upgrade_legacy_manifest
        ):
            raise BundleValidationError(
                "Market package schema version is stale or unsupported. "
                "Use the explicit legacy manifest upgrade only for schema 1.0.0."
            )
        LOGGER.warning(
            "Upgrading only the legacy manifest schema version from 1.0.0 to 1.1.0; "
            "all package data will be revalidated."
        )
        bundle["manifest"]["schema_version"] = current_schema_version
    validate_bundle(bundle, contracts_dir)
    for filename, key in BUNDLE_SIDECARS.items():
        if key == "manifest":
            continue
        sidecar = package_dir / filename
        if sidecar.exists() and _read_json(sidecar) != bundle[key]:
            raise BundleValidationError(f"{filename} does not match bundle.json.")
    manifest_path = package_dir / "manifest.json"
    if manifest_path.exists():
        manifest = _read_json(manifest_path)
        if bundle["manifest"]["schema_version"] != manifest.get("schema_version"):
            manifest["schema_version"] = bundle["manifest"]["schema_version"]
        if manifest != bundle["manifest"]:
            raise BundleValidationError("manifest.json does not match bundle.json.")
    return bundle


def build_package(
    market_package: Path,
    output_dir: Path,
    *,
    dataset_version: str,
    data_dir: Path = DATA_DIR,
    contracts_dir: Path = CONTRACTS_DIR,
    resources_dir: Path = RESOURCES_DIR,
    upgrade_legacy_manifest: bool = False,
    release_evidence_path: Path | None = None,
    official_opportunities_path: Path | None = None,
) -> Path:
    """Create an offline release candidate from a validated market package."""
    if not VERSION_PATTERN.fullmatch(dataset_version):
        raise ValueError("dataset_version must use semantic version format.")
    market_package, output_dir = Path(market_package), Path(output_dir)
    _ensure_disjoint_paths(
        market_package,
        output_dir,
        "Package output must not overlap the input market package directory.",
    )
    base = _load_market_bundle(
        market_package,
        contracts_dir,
        upgrade_legacy_manifest,
    )
    bundle = json.loads(json.dumps(base))
    bundle["manifest"]["dataset_version"] = dataset_version
    bundle["manifest"]["generated_at"] = (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )
    release_evidence = None
    if release_evidence_path is not None:
        release_evidence = _read_json(Path(release_evidence_path))
        bundle["manifest"]["schema_version"] = PRODUCTION_SCHEMA
    resources_dir = Path(resources_dir)
    organizers = _read_json(resources_dir / "organizers.json")
    courses = _read_json(resources_dir / "courses.json")
    learning_resources = _read_json(resources_dir / "learning_resources.json")
    opportunities, collection_rows = _current_opportunities(Path(data_dir), organizers)
    if official_opportunities_path is not None:
        if release_evidence_path is None:
            raise BundleValidationError("Official opportunities require formal release evidence.")
        from src.official_opportunities import load_official_opportunities
        official_organizers, official, official_collections = load_official_opportunities(official_opportunities_path)
        organizers.extend(official_organizers)
        opportunities.extend(official)
        collection_rows.extend(official_collections)
    referenced_organizers = {item["organizer_id"] for item in opportunities}
    bundle["organizers"] = [
        organizer
        for organizer in organizers
        if organizer["organizer_id"] in referenced_organizers
    ]
    bundle["opportunities"] = opportunities
    bundle["courses"] = courses
    bundle["resources"] = learning_resources
    bundle["skills"] = _skill_catalog(
        bundle["market_jobs"],
        courses,
        [
            *learning_resources,
            *({"skill_ids": item["skill_ids"]} for item in opportunities),
        ],
    )
    validate_bundle(bundle, contracts_dir)
    provenance = _provenance(bundle, collection_rows)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    if output_dir.exists():
        raise FileExistsError(f"Package output already exists: {output_dir}")
    with tempfile.TemporaryDirectory(prefix=f".{output_dir.name}-", dir=output_dir.parent) as temp:
        staged = Path(temp) / "package"
        staged.mkdir()
        _write_package_files(staged, bundle, provenance, release_evidence)
        validate_package(staged, contracts_dir, require_provenance=True)
        try:
            staged.rename(output_dir)
        except FileExistsError as error:
            raise FileExistsError(f"Package output already exists: {output_dir}") from error
    LOGGER.info(
        "Built offline package %s (market status=%s, market jobs=%d, approved opportunities=%d).",
        output_dir,
        bundle["manifest"]["run_status"],
        len(bundle["market_jobs"]),
        len(opportunities),
    )
    return output_dir


def _validate_attestation(path: Path, manifest: dict, digest: str, contracts_dir: Path) -> None:
    attestation = _read_json(path)
    _validate_document(attestation, "release-attestation.schema.json", contracts_dir)
    if attestation["dataset_version"] != manifest["dataset_version"]:
        raise BundleValidationError("Attestation dataset_version does not match the package.")
    if attestation["candidate_sha256"] != digest:
        raise BundleValidationError("Attestation candidate_sha256 does not match package checksums.")
    confirmed_at = _parse_timestamp(attestation["confirmed_at"], "attestation.confirmed_at")
    if confirmed_at > datetime.now(timezone.utc):
        raise BundleValidationError("Attestation confirmed_at cannot be in the future.")
    if confirmed_at < _parse_timestamp(manifest["generated_at"], "manifest.generated_at"):
        raise BundleValidationError("Attestation must be made after the candidate package was built.")


def publish_package(
    package_dir: Path,
    output_dir: Path,
    attestation_path: Path,
    contracts_dir: Path = CONTRACTS_DIR,
) -> Path:
    validate_package(
        package_dir,
        contracts_dir,
        for_publication=True,
        attestation_path=Path(attestation_path),
    )
    output_dir = Path(output_dir)
    _ensure_disjoint_paths(
        Path(package_dir),
        output_dir,
        "Published output must not overlap the candidate package directory.",
    )
    if output_dir.exists():
        raise FileExistsError(f"Published package output already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output_dir.name}-", dir=output_dir.parent) as temp:
        staged = Path(temp) / "package"
        shutil.copytree(package_dir, staged)
        shutil.copy2(attestation_path, staged / RELEASE_ATTESTATION)
        _write_checksums(staged)
        validate_package(
            staged,
            contracts_dir,
            for_publication=True,
            require_provenance=True,
        )
        try:
            staged.rename(output_dir)
        except FileExistsError as error:
            raise FileExistsError(f"Published package output already exists: {output_dir}") from error
    LOGGER.info("Published verified package to %s.", output_dir)
    return output_dir


def _log_config(path: Path | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build and validate offline D7 data packages.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser = subparsers.add_parser("build", help="Build a validated offline package.")
    build_parser.add_argument("--market-package", type=Path, required=True)
    build_parser.add_argument("--output", type=Path, required=True)
    build_parser.add_argument("--dataset-version", required=True)
    build_parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    build_parser.add_argument("--resources-dir", type=Path, default=RESOURCES_DIR)
    build_parser.add_argument("--release-evidence", type=Path)
    build_parser.add_argument("--official-opportunities", type=Path)
    build_parser.add_argument(
        "--upgrade-legacy-manifest",
        action="store_true",
        help="Explicitly upgrade a validated 1.0.0 manifest to current 1.1.0.",
    )
    build_parser.add_argument("--log-file", type=Path)
    validate_parser = subparsers.add_parser("validate", help="Validate a package without publishing.")
    validate_parser.add_argument("--package", type=Path, required=True)
    validate_parser.add_argument("--for-publication", action="store_true")
    validate_parser.add_argument("--attestation", type=Path)
    validate_parser.add_argument("--log-file", type=Path)
    publish_parser = subparsers.add_parser("publish", help="Copy a package after all release gates pass.")
    publish_parser.add_argument("--package", type=Path, required=True)
    publish_parser.add_argument("--output", type=Path, required=True)
    publish_parser.add_argument("--attestation", type=Path, required=True)
    publish_parser.add_argument("--log-file", type=Path)
    schedule_parser = subparsers.add_parser(
        "schedule", help="Print an offline build command for Windows Task Scheduler."
    )
    schedule_parser.add_argument("--market-package", type=Path, required=True)
    schedule_parser.add_argument("--output", type=Path, required=True)
    schedule_parser.add_argument("--dataset-version", required=True)
    schedule_parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    schedule_parser.add_argument("--upgrade-legacy-manifest", action="store_true")
    arguments = parser.parse_args(argv)
    _log_config(getattr(arguments, "log_file", None))
    try:
        if arguments.command == "build":
            result = build_package(
                arguments.market_package,
                arguments.output,
                dataset_version=arguments.dataset_version,
                data_dir=arguments.data_dir,
                resources_dir=arguments.resources_dir,
                upgrade_legacy_manifest=arguments.upgrade_legacy_manifest,
                release_evidence_path=arguments.release_evidence,
                official_opportunities_path=arguments.official_opportunities,
            )
            bundle = validate_package(result)
            print(
                json.dumps(
                    {
                        "status": "built",
                        "package": str(result),
                        "market_status": bundle["manifest"]["run_status"],
                        "market_complete": bundle["manifest"]["run_status"] == "complete",
                        "publication_requires_attestation": True,
                        "candidate_sha256": _candidate_digest(_verify_checksums(result)),
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if arguments.command == "validate":
            if arguments.attestation and not arguments.for_publication:
                raise BundleValidationError("--attestation requires --for-publication.")
            bundle = validate_package(
                arguments.package, for_publication=arguments.for_publication,
                attestation_path=arguments.attestation,
            )
            print(
                json.dumps(
                    {
                        "status": "valid",
                        "dataset_version": bundle["manifest"]["dataset_version"],
                        "market_status": bundle["manifest"]["run_status"],
                        "candidate_sha256": _candidate_digest(_verify_checksums(arguments.package)),
                    }
                )
            )
            return 0
        if arguments.command == "publish":
            result = publish_package(
                arguments.package, arguments.output, arguments.attestation
            )
            print(json.dumps({"status": "published", "package": str(result)}))
            return 0
        command = (
            f'"{sys.executable}" -m src.export_bundle build '
            f'--market-package "{arguments.market_package}" '
            f'--output "{arguments.output}" '
            f'--dataset-version "{arguments.dataset_version}" '
            f'--data-dir "{arguments.data_dir}"'
        )
        if arguments.upgrade_legacy_manifest:
            command += " --upgrade-legacy-manifest"
        print("Offline D7 build command for a scheduled task (no JSearch/API call):")
        print(command)
        print("Use a unique output path/version for each run; publication still requires manual attestation.")
        return 0
    except (BundleValidationError, ValidationError) as error:
        LOGGER.error("%s", error)
        return 1
    except (OSError, ValueError) as error:
        LOGGER.error("%s", error)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
