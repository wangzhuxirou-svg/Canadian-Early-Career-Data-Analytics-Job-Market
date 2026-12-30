"""Delete saved Instagram media and text that later steps no longer need."""

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.opportunities.collect import parse_post_url
from src.opportunities.drafts import atomic_json

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "opportunities"
POST_AGE = timedelta(days=45)
AFTER_ACTIVITY = timedelta(days=14)
# The collector re-reads a post while it is recent or its activity is open, and
# downloads missing media again. Media is safe to delete only after it has stopped.
AFTER_LAST_READ = timedelta(days=14)
# An undated ongoing listing leaves the website 30 days after its last check.
ONGOING_AFTER_LAST_READ = timedelta(days=30) + AFTER_ACTIVITY
TEXT_AFTER_MEDIA = timedelta(days=90)
CLEANUP_INTERVAL = timedelta(days=7)
POST_ID = re.compile(r"[A-Za-z0-9_-]+")
DATE_KEYS = tuple(f"{key}_{kind}" for key in ("start", "end", "deadline") for kind in ("at", "date"))


def _read(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def record_path(data_dir: Path) -> Path:
    return data_dir / "retention" / "posts.json"


def load_record(data_dir: Path) -> dict:
    return _read(record_path(data_dir), {"last_cleanup_at": None, "posts": {}})


def blocked_posts(data_dir: Path) -> set[str]:
    """Posts removed on request. They must not be collected or published again."""
    return {post_id for post_id, row in load_record(data_dir)["posts"].items() if row.get("removed_on_request_at")}


def _opportunities(data_dir: Path, post: dict) -> list[dict]:
    """Every version of the activity that may hold a date: draft, sessions, merged event and reviewed values."""
    from src.opportunities.extract import opportunity_variants

    post_id = post["source_post_id"]
    draft = _read(data_dir / "drafts" / f"{post_id}.json")
    if not draft:
        return []
    drafts = [draft]
    if post.get("content_hash") and not draft.get("exclusion_reason"):
        drafts += opportunity_variants(draft, post, data_dir / "ocr")
    rows = [item["opportunity"] for item in drafts]
    group = _read(data_dir / "event_groups" / f"{post_id}.json")
    if group:
        rows.append(group["draft"]["opportunity"])
    for opportunity_id in {row["opportunity_id"] for row in rows}:
        ledger = _read(data_dir / "review_overrides" / f"{opportunity_id}.json")
        if ledger:
            rows.append({"opportunity_id": opportunity_id, **ledger.get("field_overrides", {})})
    return rows


def _last_day(opportunities: list[dict]) -> datetime | None:
    days = []
    for row in opportunities:
        for key in DATE_KEYS:
            if row.get(key):
                # A date without a time lasts until the end of that day in Toronto.
                days.append(_time(row[key]) + (timedelta(days=1, hours=5) if key.endswith("_date") else timedelta()))
    return max(days, default=None)


def _media_expired(data_dir: Path, post: dict, now: datetime) -> bool:
    if not post.get("posted_at") or not post.get("last_fetched_at"):
        return False
    if now - _time(post["posted_at"]) < POST_AGE:
        return False
    since_read = now - _time(post["last_fetched_at"])
    if since_read < AFTER_LAST_READ:
        return False
    opportunities = _opportunities(data_dir, post)
    last_day = _last_day(opportunities)
    if last_day:
        return now - last_day >= AFTER_ACTIVITY
    draft = _read(data_dir / "drafts" / f"{post['source_post_id']}.json", {})
    if any(row.get("kind") == "ongoing_opportunity" for row in opportunities) and not draft.get("exclusion_reason"):
        return since_read >= ONGOING_AFTER_LAST_READ
    return True


def _linked_posts(data_dir: Path, posts: dict) -> list[set[str]]:
    """Posts of one merged event stay together, because each can supply its date."""
    groups = [{post_id} for post_id in posts]
    for path in (data_dir / "event_groups").glob("*.json"):
        members = {row["source_post_id"] for row in _read(path)["members"]} & posts.keys()
        joined = [group for group in groups if group & members]
        if len(joined) > 1:
            groups = [group for group in groups if not group & members] + [set().union(*joined)]
    return groups


def _inside(data_dir: Path, path: Path) -> bool:
    return path.resolve().is_relative_to(data_dir.resolve())


class SavedFiles:
    """Look up snapshots, OCR results and merged events by post without rereading them for each post."""

    def __init__(self, data_dir: Path):
        self.snapshots, self.ocr = {}, {}
        for path in (data_dir / "snapshots").glob("*/*.json"):
            # Repeated snapshots in one run add an underscore and 32 hexadecimal digits.
            self.snapshots.setdefault(re.sub(r"_[0-9a-f]{32}$", "", path.stem), []).append(path)
        for path in (data_dir / "ocr").glob("*.json"):
            result = _read(path)
            frames = [frame["cache_key"] for frame in result.get("frames", []) if frame.get("cache_key")]
            self.ocr.setdefault(result.get("image_hash"), []).append((path, frames))
        self.groups = [(path, _read(path)) for folder in ("event_groups", "event_group_history")
                       for path in (data_dir / folder).rglob("*.json")]


def _media_files(data_dir: Path, versions: list[dict]) -> set[Path]:
    root = data_dir.parents[1]
    paths = {(root / item["local_path"]).resolve() for version in versions
             for item in version.get("media", []) if item.get("local_path")}
    return {path for path in paths if _inside(data_dir, path)}


def _text_files(data_dir: Path, post: dict, versions: list[dict], kept_images: set[str], saved: SavedFiles) -> set[Path]:
    post_id = post["source_post_id"]
    ocr, reviews = data_dir / "ocr", data_dir / "review_overrides"
    files = {data_dir / f"{post_id}.json", *saved.snapshots.get(post_id, [])}
    files |= {data_dir / folder / f"{post_id}.json"
              for folder in ("drafts", "draft_versions", "triage", "api-observations")}
    files |= set((data_dir / "draft_history" / post_id).glob("*.json"))
    for image in {item.get("sha256") for version in versions for item in version.get("media", [])} - {None} - kept_images:
        for path, frames in saved.ocr.get(image, []):
            files |= {path, ocr / "attempts" / path.name}
            for key in frames:
                files |= {ocr / "video_frames" / f"{key}.json", ocr / "video_frames" / "attempts" / f"{key}.json"}
    files |= {reviews / f"{row['opportunity_id']}.json" for row in _opportunities(data_dir, post)}
    # A merged event repeats the evidence of every member, so it goes too and is built again from the rest.
    for path, group in saved.groups:
        if post_id in {row["source_post_id"] for row in group["members"]}:
            files.add(path)
            if path.parent.name == "event_groups":
                files.add(reviews / f"{group['draft']['opportunity']['opportunity_id']}.json")
    # Review files exported on a computer list many posts in one file.
    files |= {path for path in (data_dir / "review").rglob("*") if path.suffix in {".csv", ".html", ".json"}
              and post_id.encode() in path.read_bytes()}
    return {path for path in files if path.is_file() and _inside(data_dir, path)}


def _decision(data_dir: Path, post: dict) -> dict:
    """The conclusion that stays after the text is gone."""
    triage = _read(data_dir / "triage" / f"{post['source_post_id']}.json", {})
    reviews = {row["opportunity_id"]: _read(data_dir / "review_overrides" / f"{row['opportunity_id']}.json")
               for row in _opportunities(data_dir, post)}
    return {"decision": triage.get("decision"), "reasons": triage.get("reasons", []),
            "reviews": {key: {name: row.get(name) for name in ("review_status", "content_revision", "updated_at")}
                        for key, row in sorted(reviews.items()) if row}}


def _delete(files: set[Path]) -> None:
    for path in files:
        path.unlink(missing_ok=True)
    for folder in {path.parent for path in files}:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def _load_posts(data_dir: Path) -> dict:
    posts = {}
    for path in sorted(data_dir.glob("*.json")):
        post = _read(path)
        if post.get("source") == "instagram" and post.get("source_post_id"):
            posts[post["source_post_id"]] = post
    return posts


def cleanup(data_dir: Path = DATA_DIR, now: datetime | None = None, *, apply: bool = False,
            remove_posts: tuple[str, ...] = ()) -> dict:
    """List what the retention rules delete, and delete it only when apply is set.

    With remove_posts, delete everything saved about those posts at once and leave
    the other posts alone.
    """
    now = now or datetime.now(timezone.utc)
    if any(not POST_ID.fullmatch(post_id) for post_id in remove_posts):
        raise ValueError("Give Instagram post IDs, such as DhV1v7WkhpD.")
    record = load_record(data_dir)
    posts = _load_posts(data_dir)
    media, text = set(), set()
    if remove_posts:
        media = text = set(remove_posts)
    else:
        for group in _linked_posts(data_dir, posts):
            if not all(_media_expired(data_dir, posts[post_id], now) for post_id in group):
                continue
            started = {post_id: record["posts"].get(post_id, {}).get("media_removed_at") for post_id in group}
            if all(value and now - _time(value) >= TEXT_AFTER_MEDIA for value in started.values()):
                text |= group
            else:
                media |= {post_id for post_id, value in started.items() if not value}

    kept = [post for post_id, post in posts.items() if post_id not in media | text]
    kept_media = _media_files(data_dir, kept)
    kept_images = {item.get("sha256") for post_id, post in posts.items() if post_id not in text
                   for item in post.get("media", [])}
    media_files, text_files, listed, decisions = set(), set(), [], {}
    saved = SavedFiles(data_dir)
    for post_id in sorted(media | text):
        # A removal request can name a post that was never saved or is already gone.
        post = posts.get(post_id, {"source_post_id": post_id})
        versions = [post, *(_read(path) for path in saved.snapshots.get(post_id, []))]
        found = {path for path in _media_files(data_dir, versions) - kept_media if path.is_file()}
        media_files |= found
        if post_id in text:
            text_files |= _text_files(data_dir, post, versions, kept_images, saved)
            decisions[post_id] = _decision(data_dir, post)
        if not remove_posts:
            listed.append({
                "source_post_id": post_id, "organizer_id": post["organizer_id"], "source_url": post["source_url"],
                "posted_at": post["posted_at"], "delete": "text" if post_id in text else "media",
                "files": len(found)})
    report = {
        "applied": apply, "saved_posts": len(posts),
        "media_posts": len(media - text), "text_posts": len(text),
        "media_files": len(media_files), "media_bytes": sum(path.stat().st_size for path in media_files),
        "text_files": len(text_files), "posts": listed,
    }
    if not apply:
        return report

    for post_id in media | text:
        post = posts.get(post_id, {})
        row = record["posts"].setdefault(post_id, {})
        if remove_posts:
            row.clear()
            row["removed_on_request_at"] = _stamp(now)
            continue
        row.update({key: post.get(key) for key in ("organizer_id", "source_url", "posted_at", "content_hash")})
        row.setdefault("media_removed_at", _stamp(now))
        if post_id in text:
            row.update(decisions[post_id], text_removed_at=_stamp(now))
    if not remove_posts:
        record["last_cleanup_at"] = _stamp(now)
    _delete(media_files | text_files)
    atomic_json(record_path(data_dir), record)
    if text:
        for path in (data_dir / "feed-inventory").glob("*.json"):
            inventory = _read(path)
            rows = [row for row in inventory["posts"] if row["source_post_id"] not in text]
            if len(rows) != len(inventory["posts"]):
                atomic_json(path, {**inventory, "posts": rows})
        # The saved reports repeat titles and captions, so build them again.
        from src.opportunities.triage import reprocess
        reprocess(data_dir)
    return report


def is_due(data_dir: Path, now: datetime | None = None) -> bool:
    last = load_record(data_dir)["last_cleanup_at"]
    # Allow for a run that starts a few hours earlier than last week's.
    return not last or (now or datetime.now(timezone.utc)) - _time(last) >= CLEANUP_INTERVAL - timedelta(hours=6)


def summary(report: dict, removed_on_request: bool = False) -> str:
    """Markdown for the run page. Removal requests are not listed there."""
    done = "Deleted" if report["applied"] else "Would delete"
    lines = ["### Instagram data cleanup", "",
             f"- Saved posts checked: {report['saved_posts']}",
             f"- {done} media of {report['media_posts']} posts and text of {report['text_posts']} posts",
             f"- Media files: {report['media_files']} ({report['media_bytes'] / 1_000_000:.1f} MB)",
             f"- Text and result files: {report['text_files']}"]
    if removed_on_request:
        lines.append("- Requested posts are blocked from collection and release")
    elif report["posts"]:
        lines += ["", "| Post | Club | Posted | Delete | Media files |", "|---|---|---|---|---:|"]
        lines += [f"| [{row['source_post_id']}]({row['source_url']}) | {row['organizer_id']} | {row['posted_at'][:10]} "
                  f"| {row['delete']} | {row['files']} |" for row in report["posts"][:500]]
        if len(report["posts"]) > 500:
            lines.append(f"\n{len(report['posts']) - 500} more posts are not listed.")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Delete. Without this, only list what would go.")
    parser.add_argument("--if-due", action="store_true", help="Do nothing when the last cleanup is less than a week old.")
    parser.add_argument("--remove-posts", nargs="+", default=[], metavar="POST",
                        help="Post links or IDs. Delete everything saved about them and never collect them again.")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    arguments = parser.parse_args()
    if arguments.if_due and not is_due(arguments.data_dir):
        return
    try:
        remove = tuple(parse_post_url(value)[0] if "/" in value else value for value in arguments.remove_posts)
        report = cleanup(arguments.data_dir, apply=arguments.apply, remove_posts=remove)
    except ValueError as error:
        parser.error(str(error))
    print(summary(report, bool(arguments.remove_posts)), end="")


if __name__ == "__main__":
    main()
