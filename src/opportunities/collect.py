"""Canonical Instagram post identifiers and revision-safe snapshots."""

import json
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse

from src.opportunities.drafts import atomic_json

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "opportunities"
POST_PATH_PATTERN = re.compile(
    r"^/(?:[A-Za-z0-9._]+/)?(p|reel|tv)/([A-Za-z0-9_-]+)/?$"
)


def parse_post_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.casefold() not in {
        "instagram.com",
        "www.instagram.com",
    }:
        raise ValueError("Post URL must use https://www.instagram.com.")
    match = POST_PATH_PATTERN.fullmatch(parsed.path)
    if not match:
        raise ValueError("URL must point directly to an Instagram post, reel, or video.")
    post_type, post_id = match.groups()
    return post_id, f"https://www.instagram.com/{post_type}/{post_id}/"


def save_post_snapshot(
    post: dict,
    snapshot_dir: Path | None = None,
    replace_current: bool = True,
) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current_path = DATA_DIR / f"{post['source_post_id']}.json"
    if current_path.exists():
        previous = json.loads(current_path.read_text(encoding="utf-8"))
        post["first_seen_at"] = previous.get("first_seen_at", post["first_seen_at"])
        if (
            post["collection_status"] != "complete"
            and previous.get("collection_status") == "complete"
        ):
            replace_current = False
    snapshot_path = current_path
    if snapshot_dir is not None:
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = snapshot_dir / f"{post['source_post_id']}.json"
        if snapshot_path.exists():
            snapshot_path = snapshot_dir / f"{post['source_post_id']}_{uuid.uuid4().hex}.json"
        atomic_json(snapshot_path, post)
    if replace_current:
        atomic_json(current_path, post)
    return snapshot_path
