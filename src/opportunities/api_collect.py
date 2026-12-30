"""Collect Instagram opportunities from Meta Business Discovery only."""

import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image

from src.opportunities.collect import DATA_DIR, parse_post_url, save_post_snapshot
from src.opportunities.drafts import atomic_json, track_source
from src.opportunities.runner import AccountCollectorUnavailable, run_account_checks
from src.opportunities.cleanup import blocked_posts
from src.opportunities.scan import opportunity_relevance, PROMOTION_TERMS, RETROSPECTIVE_TERMS
from src.opportunities.content import exclusion_reason
from src.opportunities.temporal import expiration_reason
from src.opportunities.triage import VIDEO_GAP_WARNINGS, VIDEO_URL_MISSING, process_local_post, reprocess

ROOT = DATA_DIR.parents[1]
OCR_PYTHON = ROOT / ".venv-ocr" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
OCR_MODEL_DIR = ROOT / ".local" / "easyocr-models"
DEFAULT_LOOKBACK_DAYS = 30
DEFAULT_MAX_POSTS = 30
MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 50 * 1024 * 1024
OCR_PIPELINE_VERSION = "critical_rows_v11"
OCR_TIMEOUT_SECONDS = 900
# Re-reading old posters after an OCR version change is spread over several runs.
OCR_UPGRADE_BUDGET_SECONDS = 40 * 60
POST_FIELDS = "id,caption,timestamp,permalink,media_type"
MEDIA_FIELDS = "media_url,children.limit(25){media_type,media_url}"
RATE_LIMIT_CODES = {4, 17, 32, 613, 80002}


class MetaRequestError(RuntimeError):
    def __init__(self, status, code=None, subcode=None):
        super().__init__(f"Meta Graph API HTTP {status}, code {code}, subcode {subcode}.")
        self.requires_auth = code in {102, 190} or status == 401
        self.rate_limited = code in RATE_LIMIT_CODES or status == 429


def _download_media(url, position, session, kind):
    record = {
        "position": position, "type": kind, "source_url": None, "local_path": None,
        "sha256": None, "width": None, "height": None, "download_status": "failed",
    }
    parsed = urlparse(url or "")
    host = parsed.hostname or ""
    if parsed.scheme != "https" or parsed.username or parsed.password or not (
        host.endswith((".cdninstagram.com", ".fbcdn.net")) or host in {"cdninstagram.com", "fbcdn.net"}
    ):
        return record
    try:
        with session.get(url, timeout=(5, 20), stream=True, allow_redirects=False) as response:
            if response.status_code != 200 or not response.headers.get("Content-Type", "").lower().startswith(kind + "/"):
                return record
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > (MAX_VIDEO_BYTES if kind == "video" else MAX_MEDIA_BYTES):
                    return record
        if not content:
            return record
        width = height = None
        if kind == "image":
            with Image.open(BytesIO(content)) as image:
                width, height = image.size
                image.verify()
        digest = hashlib.sha256(content).hexdigest()
        path = DATA_DIR / "media" / (digest + ".mp4" if kind == "video" else digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            path.write_bytes(content)
        record.update(local_path=path.relative_to(ROOT).as_posix(), sha256=digest,
                      width=width, height=height, download_status="downloaded")
    except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError):
        pass
    return record


def _download_image(url, position, session):
    return _download_media(url, position, session, "image")


def _download_video(url, position, session):
    return _download_media(url, position, session, "video")


class InstagramApiCollector:
    def __init__(self, state, session, lookback_days, max_posts, post_id=None):
        self.state = state
        self.session = session
        self.lookback = timedelta(days=lookback_days)
        self.max_posts = max_posts
        self.post_id = post_id
        self.token = os.environ.get("UTSC_META_ACCESS_TOKEN", "").strip()
        caller = os.environ.get("UTSC_META_CALLER_IG_ID", "").strip()
        graph_version = os.environ.get("UTSC_META_GRAPH_VERSION", "v27.0").strip()
        if not self.token or not re.fullmatch(r"[0-9]+", caller):
            raise AccountCollectorUnavailable("Set UTSC_META_ACCESS_TOKEN and UTSC_META_CALLER_IG_ID for Business Discovery.")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+", graph_version):
            raise ValueError("UTSC_META_GRAPH_VERSION must look like v27.0.")
        self.endpoint = f"https://graph.facebook.com/{graph_version}/{caller}"
        self.usage = 0
        self.run_id = None
        self.triage_counts = {}
        self.ocr_upgrade_seconds = OCR_UPGRADE_BUDGET_SECONDS
        self.ocr_upgrades_deferred = 0

    def set_run_id(self, run_id):
        self.run_id = run_id

    def finalize(self):
        self.triage_counts = reprocess(DATA_DIR)["counts"]

    def _graph(self, fields):
        if self.usage >= 80:
            raise MetaRequestError(429)
        try:
            response = self.session.get(
                self.endpoint, params={"fields": fields},
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=(5, 20), allow_redirects=False,
            )
        except requests.RequestException:
            raise OSError("Meta Graph API network request failed.") from None
        try:
            usage = json.loads(response.headers.get("X-App-Usage", "{}"))
            self.usage = max(self.usage, *(int(usage.get(key, 0)) for key in ("call_count", "total_cputime", "total_time")))
            payload = response.json()
        except (TypeError, ValueError, AttributeError):
            raise MetaRequestError(response.status_code) from None
        if not isinstance(payload, dict):
            raise MetaRequestError(response.status_code)
        if response.status_code != 200 or "error" in payload:
            error = payload.get("error")
            if not isinstance(error, dict):
                error = {}
            raise MetaRequestError(response.status_code, error.get("code"), error.get("error_subcode"))
        result = payload.get("business_discovery")
        return result if isinstance(result, dict) else {}

    def _media(self, row):
        kind = row.get("media_type")
        if kind in {"IMAGE", "VIDEO"}:
            media_rows = [row]
        elif kind == "CAROUSEL_ALBUM":
            children = row.get("children") or {}
            media_rows = children.get("data") or []
            if children.get("paging", {}).get("next"):
                return [], ["Meta did not return a complete carousel."]
        else:
            return [], ["Meta did not return a supported media type."]
        if not media_rows:
            return [], ["Meta did not return carousel children."]
        media = []
        for position, child in enumerate(media_rows, 1):
            if child.get("media_type") == "VIDEO":
                if child.get("media_url"):
                    media.append(_download_video(child["media_url"], position, self.session))
                else:
                    media.append({
                        "position": position, "type": "video", "source_url": None, "local_path": None,
                        "sha256": None, "width": None, "height": None, "download_status": "metadata_only",
                    })
            else:
                media.append(_download_image(child.get("media_url"), position, self.session))
        errors = [VIDEO_URL_MISSING] if any(item["download_status"] == "metadata_only" for item in media) else []
        if any(item["download_status"] == "failed" for item in media):
            errors.append("One or more API media files could not be downloaded or decoded.")
        return media, errors

    def _collect(self, account):
        username = account["username"]
        if not re.fullmatch(r"[a-z0-9_.]{1,30}", username):
            raise ValueError("Invalid Business Discovery username.")
        selector = f"business_discovery.username({username})"
        result = self._graph(f"{selector}{{username,media.limit({self.max_posts}){{{POST_FIELDS}}}}}")
        feed = result.get("media")
        if str(result.get("username") or "").casefold() != username or not isinstance(feed, dict) or not isinstance(feed.get("data"), list):
            return {"status": "partial", "coverage_status": "partial", "error": "Meta did not return this account's media feed."}
        now = datetime.now(timezone.utc)
        stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
        candidates = []
        upgrades = []
        details = None
        blocked = blocked_posts(DATA_DIR)
        coverage_issues = set()
        inventory = []
        known_boundary = False
        matched_target = False
        for row in feed["data"]:
            try:
                post_id, permalink = parse_post_url(row["permalink"])
                posted_at = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                if posted_at.tzinfo is None:
                    raise ValueError("Missing timestamp timezone")
            except (AttributeError, KeyError, TypeError, ValueError):
                coverage_issues.add("invalid_post_metadata")
                continue
            if self.post_id and post_id != self.post_id:
                continue
            matched_target = bool(self.post_id)
            if post_id in blocked:
                continue
            if not matched_target and posted_at < now - self.lookback:
                known_boundary = True
                if not _still_open(post_id, now):
                    continue
            caption = row.get("caption")
            if not isinstance(caption, str):
                caption = None
            has_image = row.get("media_type") in {"IMAGE", "CAROUSEL_ALBUM"}
            relevance = opportunity_relevance(caption, has_image or row.get("media_type") == "VIDEO")
            if row.get("media_type") in {"VIDEO", "CAROUSEL_ALBUM"} and relevance == "exclude" and not exclusion_reason(caption) and not any(term in (caption or "").casefold() for term in (*PROMOTION_TERMS, *RETROSPECTIVE_TERMS)):
                relevance = "inspect_image"
            inventory.append({
                "source_post_id": post_id, "source_url": permalink, "posted_at": posted_at.isoformat(),
                "caption": caption, "media_type": row.get("media_type"), "relevance": relevance,
            })
            current_path = DATA_DIR / f"{post_id}.json"
            current = json.loads(current_path.read_text(encoding="utf-8")) if current_path.is_file() else None
            if current and current["organizer_id"] != account["organizer_id"]:
                coverage_issues.add("incomplete_source")
                continue
            receipt = DATA_DIR / "api-observations" / f"{post_id}.json"
            observed = json.loads(receipt.read_text(encoding="utf-8")) if receipt.is_file() else {}
            ready = DATA_DIR / "draft_versions" / f"{post_id}.json"
            processed = json.loads(ready.read_text(encoding="utf-8")) if ready.is_file() else {}
            reusable = current and observed.get("graph_id") == row.get("id") and (
                observed.get("content_hash") == current["content_hash"] and current["caption_raw"] == caption
                and current["collection_status"] == "complete" and processed.get("reason") != "awaiting_extraction"
                and set(processed.get("processing_issues", [])) <= {"ocr_empty", "ocr_low_confidence"}
                and all(item["local_path"] and (ROOT / item["local_path"]).is_file() for item in current["media"])
            )
            if not matched_target and not current and relevance == "exclude":
                continue
            if reusable:
                post = {**current, "last_seen_at": stamp, "last_fetched_at": stamp}
            else:
                if has_image or row.get("media_type") == "VIDEO":
                    if details is None:
                        detail = self._graph(f"{selector}{{media.limit({self.max_posts}){{id,{MEDIA_FIELDS}}}}}")
                        details = {item.get("id"): item for item in detail.get("media", {}).get("data", [])}
                    row = {**row, **details.get(row.get("id"), {})}
                media, errors = self._media(row)
                digest = hashlib.sha256(json.dumps(
                    {"caption_raw": caption, "media": [item["sha256"] for item in media]}, sort_keys=True
                ).encode("utf-8")).hexdigest()
                post = {
                    "source": "instagram", "source_post_id": post_id, "organizer_id": account["organizer_id"],
                    "source_url": permalink,
                    "posted_at": posted_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "caption_raw": caption, "caption_status": "unavailable" if caption is None else "available" if caption else "empty",
                    "media": media, "media_completeness": "partial" if errors else "complete",
                    "first_seen_at": stamp, "last_seen_at": stamp, "last_fetched_at": stamp,
                    "content_hash": digest, "collection_status": "partial" if errors or caption is None else "complete",
                    "errors": errors,
                }
            path = save_post_snapshot(post, DATA_DIR / "snapshots" / self.run_id)
            revision = self.state.record_snapshot(self.run_id, post, path)["content_revision"]
            if current and current["collection_status"] == "complete" and post["collection_status"] != "complete":
                coverage_issues.add("incomplete_source")
                continue
            version = track_source(DATA_DIR, post, revision)
            if not reusable:
                candidates.append((post, path, version, receipt, row.get("id")))
            elif observed.get("ocr_pipeline_version") != OCR_PIPELINE_VERSION:
                upgrades.append((post, path, version, receipt, row.get("id")))
            elif observed.get("ocr_status") in {"empty", "low_confidence"}:
                issue = "ocr_" + observed["ocr_status"]
                if issue not in version.get("processing_issues", []):
                    version["processing_issues"] = [issue]
                    process_local_post(DATA_DIR, post, version=version)
            if post["caption_status"] == "unavailable" or any(error not in VIDEO_GAP_WARNINGS for error in post["errors"]):
                coverage_issues.add("incomplete_source")
        paths = {path for post, path, *_ in candidates if any(item["download_status"] == "downloaded" for item in post["media"])}
        ocr = _run_local_ocr(sorted(paths)) if paths else {}
        for post, path, version, receipt, graph_id in candidates:
            status = None
            if path in paths:
                status = ocr.get(str(path), {}).get("status") if isinstance(ocr, dict) else None
                if status in {"empty", "low_confidence"}:
                    version["processing_issues"] = ["ocr_" + status]
                elif status == "complete":
                    version["processing_issues"] = []
                else:
                    version["processing_issues"] = ["ocr_failed_this_run"]
                    coverage_issues.add("ocr_failed")
            process_local_post(DATA_DIR, post, version=version)
            if post["collection_status"] == "complete" and "ocr_failed_this_run" not in version.get("processing_issues", []):
                atomic_json(receipt, {"graph_id": graph_id, "content_hash": post["content_hash"], "ocr_status": status, "ocr_pipeline_version": OCR_PIPELINE_VERSION})
        self._upgrade_ocr(upgrades)
        if self.post_id and not matched_target:
            return {"status": "partial", "coverage_status": "partial", "discovered_count": len(feed["data"]),
                    "collected_count": 0, "error": "Requested post was absent from the returned API page."}
        if (feed.get("paging") or {}).get("next") and not known_boundary and not matched_target:
            coverage_issues.add("feed_boundary_unverified")
        if not self.post_id:
            atomic_json(DATA_DIR / "feed-inventory" / f"{account['organizer_id']}.json", {
                "username": username, "checked_at": stamp,
                "window_start": (now - self.lookback).isoformat(),
                "page_size": self.max_posts, "coverage_issues": sorted(coverage_issues), "posts": inventory,
            })
        return {
            "status": "partial" if coverage_issues else "success",
            "coverage_status": "partial" if coverage_issues or self.post_id else "complete",
            "discovered_count": len(feed["data"]), "collected_count": len(candidates) + len(upgrades),
            **({"error": ", ".join(sorted(coverage_issues))} if coverage_issues else {}),
        }

    def _upgrade_ocr(self, upgrades):
        """Re-read known posts within the run's budget; the rest keep their saved text."""
        paths = {path for post, path, *_ in upgrades if any(item["download_status"] == "downloaded" for item in post["media"])}
        ocr = {}
        if paths and self.ocr_upgrade_seconds > 0:
            started = time.monotonic()
            ocr = _run_local_ocr(sorted(paths), timeout=min(OCR_TIMEOUT_SECONDS, self.ocr_upgrade_seconds))
            self.ocr_upgrade_seconds -= time.monotonic() - started
        for post, path, version, receipt, graph_id in upgrades:
            status = None
            if path in paths:
                status = ocr.get(str(path), {}).get("status") if isinstance(ocr, dict) else None
                if status not in {"complete", "empty", "low_confidence"}:
                    # Images read before a timeout are cached, so the next run continues from there.
                    self.ocr_upgrades_deferred += 1
                    continue
                version["processing_issues"] = [] if status == "complete" else ["ocr_" + status]
            process_local_post(DATA_DIR, post, version=version)
            atomic_json(receipt, {"graph_id": graph_id, "content_hash": post["content_hash"], "ocr_status": status, "ocr_pipeline_version": OCR_PIPELINE_VERSION})

    def __call__(self, account):
        try:
            return self._collect(account)
        except MetaRequestError as error:
            return {
                "status": "requires_auth" if error.requires_auth else "blocked" if error.rate_limited else "partial",
                "coverage_status": "partial", "stop_run": error.requires_auth or error.rate_limited,
                "error": str(error),
            }


def _still_open(post_id: str, now: datetime) -> bool:
    """Keep re-reading an older post while its activity is ahead, to catch changes."""
    path = DATA_DIR / "drafts" / f"{post_id}.json"
    if not path.is_file() or not (DATA_DIR / f"{post_id}.json").is_file():
        return False
    draft = json.loads(path.read_text(encoding="utf-8"))
    opportunity = draft["opportunity"]
    dated = any(opportunity.get(f"{key}_{kind}") for key in ("start", "end", "deadline") for kind in ("date", "at"))
    return (not draft.get("exclusion_reason") and expiration_reason(opportunity, now) is None
            and (dated or opportunity["kind"] == "ongoing_opportunity"))


def run_api_collection(accounts, state, lookback_days=DEFAULT_LOOKBACK_DAYS, max_posts=DEFAULT_MAX_POSTS, post_id=None):
    if lookback_days < 1 or not 1 <= max_posts <= 50:
        raise ValueError("Lookback must be positive and max posts must be between 1 and 50.")
    with requests.Session() as session:
        collector = InstagramApiCollector(state, session, lookback_days, max_posts, post_id=post_id)
        result = run_account_checks(checker=collector, accounts=accounts, state=state)
        result["opportunity_triage_counts"] = collector.triage_counts
        result["ocr_upgrades_deferred"] = collector.ocr_upgrades_deferred
        return result


def _run_local_ocr(snapshot_paths: list[Path], timeout: float = OCR_TIMEOUT_SECONDS) -> dict | str:
    expected_models = (
        OCR_MODEL_DIR / "craft_mlt_25k.pth",
        OCR_MODEL_DIR / "english_g2.pth",
    )
    if not OCR_PYTHON.is_file() or not all(path.is_file() for path in expected_models):
        return (
            "OCR was not run: the isolated OCR Python environment or cached models "
            "are missing; no model download was attempted."
        )
    try:
        completed = subprocess.run(
            [
                str(OCR_PYTHON),
                "-m",
                "src.opportunities.ocr",
                "--offline",
                "--json",
                "--snapshots",
                *[str(path) for path in snapshot_paths],
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "Local OCR exceeded its time limit."
    try:
        report = json.loads(completed.stdout.strip().splitlines()[-1])["snapshots"]
        if not isinstance(report, dict) or any(
            not isinstance(item, dict) or item.get("status") not in
            {"complete", "failed", "empty", "low_confidence"} for item in report.values()
        ):
            raise ValueError("Invalid per-snapshot OCR report")
        return report
    except (ValueError, KeyError, IndexError):
        return (completed.stderr or completed.stdout or "OCR produced no status report")[-1000:]
