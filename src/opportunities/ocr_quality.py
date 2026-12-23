"""Bounded OCR retries for weak critical rows, with original-coordinate evidence."""

import math
import re

import numpy as np
from PIL import Image, ImageOps

CONFIG = "exif_rgb_critical_fields_deskew_v11"
MONTH = r"(?:JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|JUL(?:Y)?|AUG(?:UST)?|SEP(?:TEMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)"


def normalize_date_spacing(text: str) -> str:
    """Repair spacing/punctuation only, never substitute guessed digit/letter glyphs."""
    text = re.sub(r"\bBY(?=" + MONTH + r"\d)", "BY ", text, flags=re.I)
    text = re.sub(r"\b(" + MONTH + r")(?=\d)", r"\1 ", text, flags=re.I)
    text = re.sub(r"\b(" + MONTH + r")\s*[:;]\s*(?=\d{1,2}\b|\d{1,2}(?:ST|ND|RD|TH)\b)", r"\1 ", text, flags=re.I)
    text = re.sub(r"(\d(?:ST|ND|RD|TH))(?=AT(?:\d|\b))", r"\1 ", text, flags=re.I)
    text = re.sub(r"(?<=\d)(?=AT\d)", " ", text, flags=re.I)
    text = re.sub(r"\bAT(?=\d)", "AT ", text, flags=re.I)
    text = re.sub(r"(?<![\d.])(\d{1,2})\.(\d{2})(?=\s*(?:[AP]M\b|[-–—]\s*\d{1,2}(?:[.:]\d{2})?\s*[AP]M\b))",r"\1:\2",text,flags=re.I)
    def clock(match):
        digits, meridiem = match.group(1), match.group(2)
        hour, minute = int(digits[:-2]), int(digits[-2:])
        return f"{hour}:{minute:02d}{meridiem}" if 1 <= hour <= 12 and minute <= 59 else match.group(0)
    return re.sub(r"\b(\d{3,4})\s*([AP]M)\b", clock, text, flags=re.I)


def date_signature(text):
    normalized = normalize_date_spacing(text)
    match = re.search(r"\b(" + MONTH + r")\s+(\d{1,2})(?:ST|ND|RD|TH)?\b", normalized, re.I)
    if match and 1 <= int(match.group(2)) <= 31:
        return match.group(1)[:3].upper(), int(match.group(2))
    return None


def critical_row(text):
    return bool(re.search(r"\b(?:BY\s*" + MONTH + r"|DEADLINE|CLOSES?|DUE\b)", text, re.I))


def critical_date_row(text):
    normalized = normalize_date_spacing(text)
    labeled = re.search(r"\b(?:date|deadline|when)\s*:", normalized, re.I)
    date_like = re.search(MONTH + r"\s*(?:\d|[ILHOZSB]{1,2}(?:ST|ND|RD|TH)\b)", normalized, re.I)
    labeled_ambiguous = labeled and re.search(MONTH + r"\s+[0-9ILHOZSB]{1,3}\b", normalized, re.I)
    ambiguous_ordinal = re.search(MONTH + r"\s+[0-9ILHOZSB]{1,2}(?:ST|ND|RD|TH)\b", normalized, re.I)
    return bool(((critical_row(text) or labeled) and (date_like or labeled_ambiguous))
                or (ambiguous_ordinal and date_signature(normalized) is None))


def _bounds(box):
    xs = [point["x"] for point in box["polygon"]]
    ys = [point["y"] for point in box["polygon"]]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a, b):
    ax, ay, ar, ab = _bounds(a)
    bx, by, br, bb = _bounds(b)
    intersection = max(0, min(ar, br) - max(ax, bx)) * max(0, min(ab, bb) - max(ay, by))
    return intersection / max(1, min((ar - ax) * (ab - ay), (br - bx) * (bb - by)))


def verified_critical_rows(boxes, attempts):
    """Accept field-specific evidence while retaining the original OCR scores."""
    verified = []
    for attempt in attempts:
        if attempt["pass"] not in {"isolated_clock_word", "isolated_date_word"}:
            continue
        if len(attempt.get("field_readings", [])) < 2:
            continue
        for recovered in attempt["boxes"]:
            if recovered not in boxes or not date_signature(recovered["text"]):
                continue
            date = date_signature(recovered["text"])
            same_role = critical_row(recovered["text"])
            year = set(re.findall(r"\b20\d{2}\b", recovered["text"]))
            peers = [old for old in boxes if old is not recovered and _overlap(old, recovered) < 0.1
                     and old["confidence"] >= 0.5 and date_signature(old["text"]) == date
                     and critical_row(old["text"]) == same_role
                     and (not year or not re.search(r"\b20\d{2}\b", old["text"]) or year == set(re.findall(r"\b20\d{2}\b", old["text"])))]
            if not peers:
                continue
            if attempt["pass"] == "isolated_clock_word":
                clock_pattern = r"(?<![\w:])((?:1[0-2]|[1-9]):[0-5]\d)\s*([AP]M)?\b"
                target = re.search(clock_pattern, recovered["text"], re.I)
                if not target or not target[2]:
                    continue
                compatible = []
                conflict = False
                for peer in peers:
                    clocks = list(re.finditer(clock_pattern, peer["text"], re.I))
                    if any(clock[1] != target[1] or (clock[2] and clock[2].upper() != target[2].upper()) for clock in clocks):
                        conflict = True
                    elif not re.search(r"[0-9ILOSB]{1,2}:[0-9ILOSB]{2}\s*[AP]M", peer["text"], re.I) or clocks:
                        compatible.append(peer)
                if conflict or not compatible:
                    continue
                verified.extend(compatible)
            verified.append(recovered)
    return verified


def unresolved_critical_rows(boxes, attempts):
    original = attempts[0]["boxes"] if attempts else boxes
    verified = verified_critical_rows(boxes, attempts)
    weak = [box for box in original if critical_date_row(box["text"]) and
            (box["confidence"] < 0.8 or date_signature(box["text"]) is None)]
    return any(not any(_overlap(old, new) > 0.4 and (critical_date_row(new["text"]) or new in verified)
                       and date_signature(new["text"]) and (new["confidence"] >= 0.8 or new in verified)
                       for new in boxes) for old in weak)


def _recover_date_line(image, box, reader):
    """Read month/day separately so a small ordinal cannot become a second digit."""
    if not hasattr(reader, "recognize"):
        return None
    try:
        import cv2
    except ImportError:
        return None
    left, top, right, bottom = _bounds(box)
    region = (max(0, int(left) - 6), max(0, int(top) - 6),
              min(image.width, int(right) + 6), min(image.height, int(bottom) + 6))
    crop = image.crop(region)
    gray = np.asarray(ImageOps.grayscale(crop))
    # This branch is for dark print on a light/color banner. Other layouts
    # retain the general contrast/rotation fallback rather than a guessed mask.
    mask = gray < 50
    if mask.mean() < 0.02 or mask.mean() > 0.45:
        return None
    points = np.column_stack(np.where(mask))[:, ::-1]
    _, vectors = np.linalg.eigh(np.cov(points.T))
    direction = vectors[:, -1]
    angle = (math.degrees(math.atan2(direction[1], direction[0])) + 90) % 180 - 90
    if abs(angle) > 12:
        return None
    rotated = crop.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor="white")
    mask = (np.asarray(ImageOps.grayscale(rotated)) < 50).astype("uint8")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    components = [stat for stat in stats[1:] if stat[4] > 20]
    if len(components) < 4:
        return None
    median_height = float(np.median([stat[3] for stat in components]))
    removed = []
    for label in range(1, count):
        x, y, width, height, area = (int(value) for value in stats[label])
        if 0.35 * median_height < height < 0.8 * median_height:
            mask[labels == label] = 0
            removed.append([x, y, width, height])
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    components = sorted((tuple(int(value) for value in stat) for stat in stats[1:] if stat[4] > 20), key=lambda stat: stat[0])
    words = []
    for x, y, width, height, area in components:
        if not words or x - words[-1][2] > 0.2 * median_height:
            words.append([x, y, x + width, y + height])
        else:
            old = words[-1]
            words[-1] = [old[0], min(old[1], y), max(old[2], x + width), max(old[3], y + height)]
    readings = []
    def read_word(bounds, allowlist):
        x, y, right, bottom = bounds
        pixels = (255 * (1 - mask[max(0, y - 5):bottom + 5, max(0, x - 5):right + 5])).astype("uint8")
        result = reader.recognize(pixels, decoder="beamsearch", beamWidth=10, allowlist=allowlist,
                                  detail=1, paragraph=False)
        best = max(result, key=lambda item: item[2]) if result else (None, "", 0)
        readings.append({"bounds": bounds, "allowlist": allowlist, "text": str(best[1]), "confidence": float(best[2])})
        return str(best[1]).strip(), float(best[2])
    month_index = None
    month, month_confidence = "", 0
    for index, word in enumerate(words[:4]):
        text, confidence = read_word(word, "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        if re.fullmatch(MONTH, text, re.I) and confidence >= 0.85:
            month_index, month, month_confidence = index, text.upper(), confidence
            break
    if month_index is None or month_index + 1 >= len(words):
        return None
    day, day_confidence = read_word(words[month_index + 1], "0123456789")
    if not re.fullmatch(r"\d{1,2}", day) or not 1 <= int(day) <= 31 or day_confidence < 0.85:
        return None
    original = box["text"]
    # A field-only crop cannot reconstruct an explicitly printed year or clock.
    if re.search(r"\b20\d{2}\b|[0-9ILOSB]{1,2}[:.][0-9ILOSB]{2}\s*[AP]M\b", original, re.I):
        return None
    if critical_row(original):
        prefix = "BY "
    else:
        prefix = "DATE: "
    text = f"{prefix}{month} {int(day)}"
    confidence = min(month_confidence, day_confidence)
    if prefix == "BY " and month_index + 2 < len(words) and re.search(r"[AP]M[.!]?$", box["text"].strip(), re.I):
        clock, clock_confidence = read_word(words[-1], "0123456789APM:")
        clock = normalize_date_spacing(clock)
        if re.fullmatch(r"(?:1[0-2]|[1-9])(?::[0-5]\d)?[AP]M", clock, re.I) and clock_confidence >= 0.85:
            text += " AT " + clock
            confidence = min(confidence, clock_confidence)
    recovered = {"text": text, "confidence": confidence, "polygon": box["polygon"]}
    return recovered, {"pass": "critical_fields", "crop": region, "rotation_degrees": angle,
                       "removed_superscript_components": removed, "field_readings": readings, "boxes": [recovered]}


def _reread_clock_word(image, box, reader, corroborating_boxes=()):
    """Retry an ambiguous clock using its isolated word and independent scales."""
    words = box["text"].split()
    clock_word = re.compile(r"@?[0-9ILOSB]{1,2}:[0-9ILOSB]{2}[AP]M[.!]?", re.I)
    matches = [(index, word) for index, word in enumerate(words) if clock_word.fullmatch(word)
               and not re.fullmatch(r"@?\d{1,2}:\d{2}[AP]M[.!]?", word, re.I)]
    if len(matches) != 1 or not date_signature(box["text"]):
        return None
    index, original = matches[0]
    left, top, right, bottom = map(int, _bounds(box))
    gray = np.asarray(ImageOps.grayscale(image.crop((left, top, right, bottom))))
    ink = (gray < 100).any(axis=0)
    columns = np.flatnonzero(ink)
    if not len(columns) or ink.mean() > 0.95:
        return None
    gaps = np.where(np.diff(columns) > max(4, 0.17 * gray.shape[0]) + 1)[0] + 1
    groups = np.split(columns, gaps)
    if len(groups) != len(words):
        return None
    word = groups[index]
    readings = []
    for pad_left, pad_top, pad_right, pad_bottom in ((3, 3, 3, 3), (4, 4, 4, 4), (5, 5, 5, 5), (3, 4, 4, 3)):
        region = (max(0, left + int(word[0]) - pad_left), max(0, top - pad_top),
                  min(image.width, left + int(word[-1]) + pad_right + 1), min(image.height, bottom + pad_bottom))
        crop = ImageOps.grayscale(image.crop(region))
        for scale in (2, 3):
            pixels = crop.resize((crop.width * scale, crop.height * scale))
            result = reader.recognize(np.asarray(pixels), allowlist="@0123456789:APMapm.", detail=1)
            for _, text, confidence in result:
                readings.append({"text": str(text), "confidence": float(confidence), "crop": region})
    votes = [item["text"].strip("@.").upper() for item in readings if item["confidence"] >= 0.5
             and re.fullmatch(r"@?(?:1[0-2]|[1-9]):[0-5]\d[AP]M\.?", item["text"], re.I)]
    if len(set(votes)) > 1 and corroborating_boxes:
        # A separate dated line may confirm the hour and minute while the
        # isolated clock supplies its explicitly printed meridiem.
        corroborated = {match.group(0) for other in corroborating_boxes
                        if other is not box and other["confidence"] >= 0.6
                        and critical_row(other["text"]) and date_signature(other["text"]) == date_signature(box["text"])
                        for match in re.finditer(r"(?<![\w:])(?:1[0-2]|[1-9]):[0-5]\d(?!\d|\s*[AP]M\b)", other["text"], re.I)}
        if len(corroborated) == 1:
            votes = [vote for vote in votes if vote[:-2] in corroborated]
    if len(votes) < 2 or len(set(votes)) != 1:
        return None
    clock = ("@" if original.startswith("@") else "") + votes[0] + ("." if original.endswith(".") else "")
    corrected = {**box, "text": box["text"].replace(original, clock, 1)}
    return corrected, {"pass": "isolated_clock_word", "crop": region,
                       "field_readings": readings, "boxes": [corrected]}


def _reread_date_word(image, box, reader):
    """Read a visually isolated ambiguous ordinal without replacing its year."""
    words = box["text"].split()
    matches = [index for index, word in enumerate(words) if index and re.fullmatch(MONTH, words[index - 1], re.I)
               and re.fullmatch(r"[0-9ILHOZSB]{1,2}(?:ST|ND|RD|TH)", word, re.I)
               and not re.fullmatch(r"\d{1,2}(?:ST|ND|RD|TH)", word, re.I)]
    if len(matches) != 1 or date_signature(box["text"]):
        return None
    left, top, right, bottom = map(int, _bounds(box))
    gray = np.asarray(ImageOps.grayscale(image.crop((left, top, right, bottom))))
    columns = np.flatnonzero((gray < 100).any(axis=0))
    if not len(columns):
        return None
    groups = np.split(columns, np.where(np.diff(columns) > max(4, round(0.075 * gray.shape[0])))[0] + 1)
    groups = [group for group in groups if group[-1] - group[0] + 1 > max(2, 0.04 * gray.shape[0])]
    if len(groups) != len(words):
        return None
    index = matches[0]
    word = groups[index]
    readings = []
    for pad in (2, 4, 6):
        region = (max(0, left + int(word[0]) - pad), max(0, top - 4),
                  min(image.width, left + int(word[-1]) + pad + 1), min(image.height, bottom + 4))
        crop = ImageOps.grayscale(image.crop(region))
        for scale in (2, 3):
            pixels = crop.resize((crop.width * scale, crop.height * scale))
            for _, text, confidence in reader.recognize(np.asarray(pixels), allowlist="0123456789STNDRH", detail=1):
                readings.append({"text": str(text), "confidence": float(confidence), "crop": region})
    votes = [item["text"].upper() for item in readings if item["confidence"] >= 0.8
             and re.fullmatch(r"(?:[1-9]|[12]\d|3[01])(?:ST|ND|RD|TH)", item["text"], re.I)]
    if len(votes) < 2 or len(set(votes)) != 1:
        return None
    replacement = {**box, "text": box["text"].replace(words[index], votes[0], 1)}
    return replacement, {"pass": "isolated_date_word", "crop": region, "field_readings": readings, "boxes": [replacement]}


def _reread_critical_box(image, box, reader):
    """Read the detected line directly at native resolution and enlarged scale."""
    if not hasattr(reader, "recognize"):
        return None
    left, top, right, bottom = _bounds(box)
    pad = max(4, round((bottom - top) * 0.14))
    region = (max(0, int(left) - pad), max(0, int(top) - pad),
              min(image.width, int(right) + pad), min(image.height, int(bottom) + pad))
    crop = ImageOps.grayscale(image.crop(region))
    if crop.width < 2 or crop.height < 2:
        return None
    readings = []
    original = date_signature(box["text"])
    for scale, contrast in ((1, False), (2, True), (3, False)):
        pixels = ImageOps.autocontrast(crop) if contrast else crop
        pixels = pixels.resize((pixels.width * scale, pixels.height * scale), Image.Resampling.LANCZOS)
        result = reader.recognize(np.asarray(pixels), detail=1, paragraph=False, decoder="greedy")
        for _, text, confidence in result:
            readings.append({"text": str(text), "confidence": float(confidence)})
    # A retry must retain any explicit year and clock from the original line.
    original_years = set(re.findall(r"\b20\d{2}\b", box["text"]))
    original_clock = re.search(r"\b[0-9ILOSB]{1,2}[:.][0-9ILOSB]{2}\s*[AP]M\b", box["text"], re.I)
    valid = [item for item in readings
             if date_signature(item["text"]) and item["confidence"] >= 0.8
             and original_years <= set(re.findall(r"\b20\d{2}\b", item["text"]))
             and (not original_clock or re.search(r"\b(?:1[0-2]|[1-9]):[0-5]\d\s*[AP]M\b", normalize_date_spacing(item["text"]), re.I))]
    # A handwritten exclamation mark can be read as a trailing lowercase l.
    # Require a separate dot below the rightmost tall stroke before repairing it.
    if not valid and re.search(MONTH + r"\s+\d{1,2}l$", box["text"], re.I):
        try:
            import cv2
        except ImportError:
            return None
        mask = (np.asarray(crop) < 100).astype("uint8")
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        components = [tuple(map(int, row)) for row in stats[1:] if row[4] >= 8]
        strokes = [row for row in components if row[3] >= crop.height * 0.25 and row[2] < row[3] * 0.65]
        if strokes:
            x, y, width, height, _ = max(strokes, key=lambda row: row[0] + row[2])
            dots = [row for row in components if 0.08 * height <= row[3] <= 0.3 * height
                    and 0.08 * height <= row[2] <= 0.35 * height
                    and y + height <= row[1] <= y + height * 1.45
                    and abs((row[0] + row[2] / 2) - (x + width / 2)) <= height * 0.4]
            if dots and x + width >= max(row[0] + row[2] for row in components) - height * 0.15:
                corrected = re.sub(r"l$", "!", box["text"], flags=re.I)
                if date_signature(corrected) and box["confidence"] >= 0.8:
                    valid.append({"text": corrected, "confidence": box["confidence"]})
                    readings.append({**valid[-1], "terminal_punctuation_components": [[x, y, width, height], list(dots[0][:4])]})
    signatures = {date_signature(item["text"]) for item in valid}
    if len(signatures) != 1 or (original and original not in signatures and box["confidence"] >= 0.8):
        return _reread_clock_word(image, box, reader)
    clocks = {match.group(0).upper().replace(" ", "") for item in valid
              for match in re.finditer(r"\b(?:1[0-2]|[1-9]):[0-5]\d\s*[AP]M\b", normalize_date_spacing(item["text"]), re.I)}
    if len(clocks) > 1:
        return None
    best = max(valid, key=lambda item: item["confidence"])
    if critical_row(box["text"]) and not critical_row(best["text"]):
        return None
    replacement = {**box, **best}
    return replacement, {"pass": "direct_line_recognition", "crop": region,
                         "field_readings": readings, "boxes": [replacement]}


def improve_boxes(image, boxes, reader):
    """At most three ROI retries, or one full-image retry for empty/poor reads."""
    attempts = [{"pass": "original", "boxes": boxes}]
    weak = [box for box in boxes if critical_date_row(box["text"]) and
            (box["confidence"] < 0.9 or date_signature(box["text"]) is None)]
    poor = not boxes or sum(box["confidence"] for box in boxes) / len(boxes) < 0.5
    if not weak and not poor:
        return boxes, attempts
    if weak and hasattr(reader, "recognize"):
        selected = list(boxes)
        for old in weak:
            recovered = _reread_critical_box(image, old, reader)
            if recovered is None:
                recovered = _reread_date_word(image, old, reader)
            if recovered is None:
                recovered = _reread_clock_word(image, old, reader, boxes)
            if recovered:
                replacement, audit = recovered
                attempts.append(audit)
                selected[selected.index(old)] = replacement
        remaining = [box for box in weak if box in selected]
        if not remaining:
            return selected, attempts
        boxes = selected
        weak = remaining
    if weak:
        recovered = _recover_date_line(image, weak[0], reader)
        if recovered:
            replacement, audit = recovered
            attempts.append(audit)
            prior_date, new_date = date_signature(weak[0]["text"]), date_signature(replacement["text"])
            if prior_date and prior_date != new_date and weak[0]["confidence"] >= 0.85:
                return [*boxes, replacement], attempts
            return [replacement if box is weak[0] else box for box in boxes], attempts
    width, height = image.size
    if weak:
        # Enclose the actual uncertain line rather than a hand-picked post crop.
        left, top, right, bottom = _bounds(weak[0])
        pad_x, pad_y = max(30, (right - left) * 0.08), max(24, (bottom - top) * 0.35)
        region = (max(0, int(left - pad_x)), max(0, int(top - pad_y)),
                  min(width, int(right + pad_x)), min(height, int(bottom + pad_y)))
        angles = (0, 6, -6)
    else:
        region, angles = (0, 0, width, height), (0,)
    crop = image.crop(region)
    scale = min(2.0, 2600 / max(crop.size))
    size = tuple(max(1, round(value * scale)) for value in crop.size)
    base = ImageOps.autocontrast(ImageOps.grayscale(crop)).resize(size, Image.Resampling.LANCZOS).convert("RGB")
    pool = list(boxes)
    for angle in angles:
        pixels = base.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor="white")
        detections = reader.readtext(np.asarray(pixels), detail=1, paragraph=False,
                                     decoder="beamsearch", beamWidth=5, text_threshold=0.5,
                                     low_text=0.3, canvas_size=2600, mag_ratio=1.0)
        found = []
        radians = math.radians(angle)
        cx, cy = pixels.width / 2, pixels.height / 2
        for polygon, text, confidence in detections:
            if not str(text).strip():
                continue
            mapped = []
            for x, y in polygon:
                dx, dy = float(x) - cx, float(y) - cy
                original_x = (cx + math.cos(radians) * dx - math.sin(radians) * dy) / scale + region[0]
                original_y = (cy + math.sin(radians) * dx + math.cos(radians) * dy) / scale + region[1]
                mapped.append({"x": min(width, max(0, original_x)), "y": min(height, max(0, original_y))})
            found.append({"text": str(text), "confidence": float(confidence), "polygon": mapped})
        attempts.append({"pass": "critical_roi" if weak else "contrast_upscale", "crop": region,
                         "scale": scale, "rotation_degrees": angle, "boxes": found})
        pool.extend(found)
    # Reconcile spatially, never by averaging confidence across unrelated words.
    selected = list(boxes)
    for candidate in pool[len(boxes):]:
        overlapping = [index for index, old in enumerate(selected) if _overlap(old, candidate) > 0.45]
        if not overlapping:
            selected.append(candidate)
            continue
        index = max(overlapping, key=lambda index: _overlap(selected[index], candidate))
        old = selected[index]
        old_date, new_date = date_signature(old["text"]), date_signature(candidate["text"])
        # A high-confidence fragment is not evidence for a complete critical row.
        if critical_date_row(old["text"]) and (not new_date or not critical_date_row(candidate["text"])):
            continue
        if old_date and new_date and old_date != new_date and min(old["confidence"], candidate["confidence"]) >= 0.85:
            # Two reliable but conflicting readings remain explicit for review.
            selected.append(candidate)
        elif (new_date is not None, candidate["confidence"]) > (old_date is not None, old["confidence"]):
            if candidate["confidence"] >= 0.8 or not critical_row(old["text"]):
                selected[index] = candidate
    selected.sort(key=lambda box: (_bounds(box)[1], _bounds(box)[0]))
    return selected, attempts
