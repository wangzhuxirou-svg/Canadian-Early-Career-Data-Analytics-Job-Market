"""Local EasyOCR processing and per-image result caching."""

import argparse
import hashlib
import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from src.opportunities.drafts import atomic_json
from src.opportunities.ocr_quality import CONFIG, critical_date_row, date_signature, improve_boxes, unresolved_critical_rows, verified_critical_rows


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "opportunities"
MODEL_DIR = ROOT / ".local" / "easyocr-models"
LANGUAGES = ["en"]
PREPROCESSING_CONFIG = f"{CONFIG}:qr_v1"
LOW_CONFIDENCE_MEAN_THRESHOLD = 0.5


def _cache_key(
    image_hash: str,
    engine_version: str,
    languages: list[str],
    preprocessing_config: str,
) -> str:
    payload = json.dumps(
        {
            "image_hash": image_hash,
            "engine": "easyocr",
            "engine_version": engine_version,
            "language_config": languages,
            "preprocessing_config": preprocessing_config,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _result_path(cache_dir: Path, cache_key: str) -> Path:
    return cache_dir / f"{cache_key}.json"


def _cached_result(path: Path, image_hash: str, cache_key: str) -> dict | None:
    if not path.exists():
        return None
    result = json.loads(path.read_text(encoding="utf-8"))
    if result.get("image_hash") != image_hash or result.get("cache_key") != cache_key:
        return None
    return result


def _decoded_qr_urls(image: Image.Image) -> list[str]:
    """Read QR payloads locally without opening any encoded URL."""
    try:
        import cv2
    except ImportError:
        return []
    detector = cv2.QRCodeDetector()
    gray = np.asarray(image.convert("L"))
    urls = set()
    for scale in (1.0, 0.5, 1.5):
        pixels = gray if scale == 1.0 else cv2.resize(gray, None, fx=scale, fy=scale)
        try:
            found, values, _, _ = detector.detectAndDecodeMulti(pixels)
            if not found:
                value, _, _ = detector.detectAndDecode(pixels)
                values = [value]
        except (cv2.error, UnicodeError):
            continue
        for value in values:
            try:
                parsed = urlparse(value)
                if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
                    urls.add(value)
            except ValueError:
                continue
        if urls:
            break
    return sorted(urls)


def _reading_order_text(boxes: list[dict]) -> str:
    """Join nearby horizontally adjacent fragments, preserving distinct columns."""
    bounds = []
    for box in boxes:
        xs = [point["x"] for point in box["polygon"]]
        ys = [point["y"] for point in box["polygon"]]
        bounds.append((min(xs), min(ys), max(xs), max(ys), box["text"]))
    rows = []
    for left, top, right, bottom, text in sorted(bounds, key=lambda item: ((item[1] + item[3]) / 2, item[0])):
        height = max(1, bottom - top)
        center = (top + bottom) / 2
        row = next((row for row in rows
                    if abs(center - (row[1] + row[3]) / 2) <= 0.45 * min(height, max(1, row[3] - row[1]))
                    and (max(0, left - row[2], row[0] - right) <= 2 * height
                         or (re.match(r"^[A-Z]{4}[0-9OI]{2}\W*$", row[4][0][1], re.I)
                             and re.match(r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s", text, re.I)))), None)
        if row is None:
            rows.append([left, top, right, bottom, [(left, text)]])
        else:
            row[:4] = [min(row[0], left), min(row[1], top), max(row[2], right), max(row[3], bottom)]
            row[4].append((left, text))
    return "\n".join(" ".join(text for _, text in sorted(row[4]))
                     for row in sorted(rows, key=lambda row: (row[1], row[0])))


def _image_result(
    image_path: Path,
    reader,
    engine_version: str,
    cache_dir: Path,
    languages: list[str],
    preprocessing_config: str,
    processed_at: str,
) -> dict:
    image_bytes = image_path.read_bytes()
    image_hash = hashlib.sha256(image_bytes).hexdigest()
    cache_key = _cache_key(
        image_hash, engine_version, languages, preprocessing_config
    )
    output_path = _result_path(cache_dir, cache_key)
    cached = _cached_result(output_path, image_hash, cache_key)
    if cached is not None:
        return cached

    base = {
        "image_hash": image_hash,
        "cache_key": cache_key,
        "engine": "easyocr",
        "engine_version": engine_version,
        "language_config": languages,
        "preprocessing_config": preprocessing_config,
        "processed_at": processed_at,
    }
    try:
        with Image.open(image_path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        result = {**base, "status": "corrupt", "text": None, "boxes": []}
    else:
        detections = reader.readtext(np.asarray(image), detail=1, paragraph=False)
        boxes = [
            {
                "text": str(text),
                "confidence": float(confidence),
                "polygon": [
                    {"x": float(point[0]), "y": float(point[1])}
                    for point in polygon
                ],
            }
            for polygon, text, confidence in detections
            if str(text).strip()
        ]
        unresolved_critical = False
        verified = []
        if preprocessing_config in {CONFIG, PREPROCESSING_CONFIG}:
            boxes, attempts = improve_boxes(image, boxes, reader)
            unresolved_critical = unresolved_critical_rows(boxes, attempts)
            verified = verified_critical_rows(boxes, attempts)
            attempts_dir = cache_dir / "attempts"
            attempts_dir.mkdir(parents=True, exist_ok=True)
            (attempts_dir / f"{cache_key}.json").write_text(json.dumps({
                "image_hash": image_hash, "cache_key": cache_key, "processed_at": processed_at,
                "preprocessing_config": preprocessing_config, "attempts": attempts,
            }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not boxes:
            status = "empty"
            text = None
        else:
            text = _reading_order_text(boxes) if preprocessing_config == PREPROCESSING_CONFIG else "\n".join(box["text"] for box in boxes)
            mean_confidence = sum(box["confidence"] for box in boxes) / len(boxes)
            weak_critical = any(critical_date_row(box["text"]) and
                                (box["confidence"] < 0.8 or date_signature(box["text"]) is None)
                                and box not in verified for box in boxes)
            status = (
                "low_confidence"
                if mean_confidence < LOW_CONFIDENCE_MEAN_THRESHOLD or weak_critical or unresolved_critical
                else "success"
            )
        result = {**base, "status": status, "text": text, "boxes": boxes}
        if status == "low_confidence" and preprocessing_config in {CONFIG, PREPROCESSING_CONFIG}:
            # Preserve confirmed fields for review without accepting unrelated
            # low-confidence text or inflating the original row confidence.
            verified = []
            for attempt in attempts:
                if attempt["pass"] != "isolated_clock_word":
                    continue
                for recovered in attempt["boxes"]:
                    if recovered in boxes and any(
                        old["polygon"] != recovered["polygon"] and old["confidence"] >= 0.6
                        and critical_date_row(old["text"]) and date_signature(old["text"]) == date_signature(recovered["text"])
                        for old in attempts[0]["boxes"]
                    ):
                        verified.append(recovered["text"])
            if verified:
                result["verified_critical_text"] = "\n".join(dict.fromkeys(verified))
        if preprocessing_config == PREPROCESSING_CONFIG:
            result["qr_urls"] = _decoded_qr_urls(image)

    cache_dir.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


VIDEO_CONFIG = f"video_uniform_12_v2:{PREPROCESSING_CONFIG}"


def _sample_video(path: Path):
    """Sample positions across a clip, including the opening and closing cards."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or not np.isfinite(count) or count < 1 or not np.isfinite(fps) or fps <= 0:
            raise ValueError("Video could not be decoded.")
        count = int(count)
        for index in np.unique(np.linspace(0, count - 1, min(count, 12), dtype=int)):
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            ok, frame = capture.read()
            if not ok:
                raise ValueError("A sampled video frame could not be decoded.")
            yield round(int(index) / fps, 3), Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    finally:
        capture.release()


def _video_result(path, reader, engine_version, cache_dir, processed_at):
    video_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    key = _cache_key(video_hash, engine_version, LANGUAGES, VIDEO_CONFIG)
    output = _result_path(cache_dir, key)
    cached = _cached_result(output, video_hash, key)
    if cached and cached["status"] not in {"corrupt", "failed"}:
        return cached
    frames = []
    results = []
    try:
        with tempfile.TemporaryDirectory() as folder:
            frame_path = Path(folder) / "frame.png"
            for position, image in _sample_video(path):
                image.thumbnail((1080, 1080))
                image.save(frame_path)
                result = _image_result(frame_path, reader, engine_version, cache_dir / "video_frames",
                                       LANGUAGES, PREPROCESSING_CONFIG, processed_at)
                frames.append({"timestamp_seconds": position, "cache_key": result["cache_key"],
                               "status": result["status"], "text": result["text"], "qr_urls": result.get("qr_urls", [])})
                results.append(result)
        if not frames:
            raise ValueError("No video frames decoded.")
    except (OSError, ValueError, ImportError):
        status, boxes, frames = "corrupt", [], []
    else:
        usable = [item for item in results if item["status"] == "success"]
        weak = any(item["status"] == "low_confidence" for item in results)
        status = "low_confidence" if weak else "success" if usable else "empty"
        boxes = [box for item in (usable or results) for box in item["boxes"]]
        unique = {}
        for box in boxes:
            unique.setdefault(box["text"], box)
        boxes = list(unique.values())
    result = {"image_hash": video_hash, "cache_key": key, "engine": "easyocr",
              "engine_version": engine_version, "language_config": LANGUAGES,
              "preprocessing_config": VIDEO_CONFIG, "processed_at": processed_at,
              "status": status, "text": "\n".join(box["text"] for box in boxes) or None,
              "boxes": boxes, "frames": frames}
    atomic_json(output, result)
    return result


def _image_path(local_path: str) -> Path:
    path = (ROOT / local_path).resolve()
    try:
        path.relative_to(ROOT)
    except ValueError as error:
        raise ValueError(f"Image path escapes the repository: {local_path}") from error
    return path


def process_snapshot(
    snapshot_path: Path,
    reader,
    engine_version: str,
    cache_dir: Path | None = None,
) -> list[dict]:
    post_path = Path(snapshot_path).resolve()
    try:
        post_path.relative_to(ROOT)
    except ValueError as error:
        raise ValueError(f"Snapshot path escapes the repository: {snapshot_path}") from error
    post = json.loads(post_path.read_text(encoding="utf-8"))
    output_dir = cache_dir or DATA_DIR / "ocr"
    processed_at = datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    ).replace("+00:00", "Z")
    results = []
    for media in post["media"]:
        if media["type"] not in {"image", "video"} or media["download_status"] != "downloaded":
            continue
        if not media["local_path"]:
            continue
        if media["type"] == "video":
            results.append(_video_result(_image_path(media["local_path"]), reader, engine_version, output_dir, processed_at))
            continue
        results.append(
            _image_result(
                _image_path(media["local_path"]),
                reader,
                engine_version,
                output_dir,
                LANGUAGES,
                PREPROCESSING_CONFIG,
                processed_at,
            )
        )
    return results


def process_post(
    post_id: str,
    reader,
    engine_version: str,
    cache_dir: Path | None = None,
) -> list[dict]:
    return process_snapshot(
        DATA_DIR / f"{post_id}.json",
        reader,
        engine_version,
        cache_dir,
    )


def _load_reader(offline: bool = False):
    try:
        import easyocr
    except ImportError as error:
        raise RuntimeError(
            "EasyOCR is not installed. Install the project requirements in a "
            "supported Python/PyTorch environment before running OCR."
        ) from error
    reader = easyocr.Reader(
        LANGUAGES,
        gpu=False,
        model_storage_directory=str(MODEL_DIR),
        download_enabled=not offline,
    )
    return reader, easyocr.__version__


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local EasyOCR on a collected post.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--post-id", help="Collected Instagram post ID")
    target.add_argument(
        "--snapshots",
        nargs="+",
        type=Path,
        help="One or more immutable raw-post snapshot paths.",
    )
    parser.add_argument("--offline", action="store_true", help="Require cached models; never download.")
    parser.add_argument("--json", action="store_true", help="Emit per-snapshot machine-readable status.")
    arguments = parser.parse_args()
    reader, engine_version = _load_reader(arguments.offline)
    snapshots = [DATA_DIR / f"{arguments.post_id}.json"] if arguments.post_id else arguments.snapshots
    reports = {}
    results = []
    for snapshot in snapshots:
        try:
            items = process_snapshot(snapshot, reader, engine_version)
            results.extend(items)
            statuses = [item["status"] for item in items]
            status = ("failed" if "corrupt" in statuses else
                      "low_confidence" if "low_confidence" in statuses else
                      "empty" if "empty" in statuses or not statuses else "complete")
            reports[str(snapshot)] = {"status": status, "image_statuses": statuses}
        except (OSError, ValueError, RuntimeError) as error:
            reports[str(snapshot)] = {"status": "failed", "error": str(error)}
    counts = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    if arguments.json:
        print(json.dumps({"snapshots": reports, "image_counts": counts}))
    else:
        print(f"OCR processed {len(results)} images: {counts}; snapshots: {reports}")
    return 1 if any(item["status"] != "complete" for item in reports.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
