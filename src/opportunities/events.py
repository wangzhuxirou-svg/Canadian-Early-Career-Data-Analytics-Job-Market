"""Conservative same-organizer event identity and reversible multi-post views."""

import copy
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from src.opportunities.drafts import atomic_json, same_reviewed_facts
from src.opportunities.temporal import clock_zone


def _merge_temporal(prefix, members, merged, provenance, updates):
    date_key, at_key = f"{prefix}_date", f"{prefix}_at"
    text_key, precision_key = f"{prefix}_date_text", f"{prefix}_precision"
    choices = [(draft["opportunity"], source) for draft, source in members
               if draft["opportunity"].get(date_key) or draft["opportunity"].get(at_key)]
    if not choices:
        return

    selected, source = choices[-1]
    day = selected.get(date_key)
    dates = {item.get(date_key) for item, _ in choices}
    same_day = [(item, raw) for item, raw in choices if item.get(date_key) == day]
    update_text = source.get("caption_raw") or ""
    deadline_update = prefix == "deadline" and bool(re.search(
        r"\b(?:extend\w*|reopen\w*|more spots|last call|new deadline|now closes)\b", update_text, re.I))
    if len(dates) > 1:
        if prefix == "deadline" and (deadline_update or len(same_day) >= 2):
            updates.append(f"{date_key}: later update supersedes {sorted(str(value) for value in dates)}")
        else:
            merged["conflicts"].append(f"Related posts disagree on {date_key}.")
            merged["opportunity"].update({date_key: None, at_key: None, text_key: None, precision_key: "unknown"})
            return

    exact_choices = []
    # A clock from before the most recent date change is no longer current,
    # even when the date later returns to its original value.
    for item, raw in reversed(choices):
        if item.get(date_key) != day:
            break
        instant = item.get(at_key)
        if not instant:
            continue
        evidence = item.get(text_key) or ""
        try:
            source_zone = clock_zone(evidence, item.get("timezone") or "America/Toronto")
            local_day = datetime.fromisoformat(instant.replace("Z", "+00:00")).astimezone(source_zone).date()
            if local_day.isoformat() != day:
                raise ValueError("Clock date does not match source date")
        except ValueError:
            merged["conflicts"].append(f"Related post {raw['source_post_id']} has inconsistent {prefix} date and time.")
        else:
            exact_choices.append((item, raw))

    exact = None
    if exact_choices:
        latest_exact, exact_source = exact_choices[0]
        instants = {item[at_key] for item, _ in exact_choices}
        if len(instants) == 1 or (deadline_update and exact_source is source):
            selected, source = latest_exact, exact_source
            exact = selected[at_key]
            if len(instants) > 1:
                updates.append(f"{at_key}: later update supersedes {sorted(instants)}")
        else:
            merged["conflicts"].append(f"Related posts disagree on {at_key}.")

    merged["opportunity"].update({date_key: day, at_key: exact, text_key: selected.get(text_key),
                                  precision_key: "datetime" if exact else "date" if day else "unknown"})
    if day:
        provenance[date_key] = source["source_post_id"]
    if exact:
        provenance[at_key] = source["source_post_id"]


def identity_keys(draft: dict, raw: dict) -> set[str]:
    text = raw.get("caption_raw") or draft["opportunity"]["title"]
    text += " " + " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", tag) for tag in re.findall(r"#([A-Za-z][A-Za-z0-9]+)", text))
    acronyms = [(name, year) for name, year in re.findall(r"\b([A-Z]{3,12})\s*(20\d{2})\b", text)
                if name not in {"UTSC", "UOFT", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER", "SUMMER", "WINTER", "FALL", "SPRING"}]
    keys = {f"named:{name.casefold()}:{year}" for name, year in acronyms}
    for match in re.finditer(r"\b([A-Z][A-Za-z0-9-]{2,30})\s+(\d+(?:st|nd|rd|th)\s+Edition)\b", text):
        keys.add("named:" + match.group(0).casefold())
    if re.search(r"\bREVIVE\b", text):
        keys.add("named:revive")
    for match in re.finditer(r"\b(?:DevFest Toronto(?: 20\d{2})?|InnovAIte(?: 20\d{2})?|Invitationals|Specialist Summit|Network with Confidence|(?:Quant & )?Finance Pathways)\b", text, re.I):
        name = re.sub(r"\s+20\d{2}$", "", match.group(0).casefold())
        keys.add("named:" + name.replace("quant & ", ""))
    title = "".join(c for c in unicodedata.normalize("NFKD", draft["opportunity"]["title"].casefold()) if not unicodedata.combining(c))
    title = re.sub(r"\bcoasters\b", "coaster", title)
    title = re.sub(r"\bmix (?:&|n[’']?|and) mingle\b", "mix and mingle", title)
    title = re.sub(r"\b(?:diy keychain|keychain making) workshop\b", "keychain workshop", title)
    title = re.sub(r"\buniversity & beyond(?: conference)?\b", "university and beyond conference", title)
    if draft["opportunity"].get("start_date") and (len(title.split()) >= 3 or title == "cafe destresso" or title == "volunteer fair"):
        keys.add("exact-title:" + title)
    for match in re.finditer(r"\b([A-Z]{2,8})[’']?s\b.{0,25}\bmentorship program\b", text, re.I):
        keys.add("named:" + match.group(1).lower() + " mentorship program")
    for match in re.finditer(r"\b(?:[A-Z][\w’'-]*\s+(?:(?:in|of|the|and|for)\s+)?){1,5}(?:Summit|Conference|Competition|Bootcamp|Workshop|Mentorship Program|Sports Day|General Meeting)\b", text):
        tokens = re.findall(r"[a-z0-9]+", match.group(0).lower())
        tokens = [token for token in tokens if token not in {"the", "in", "of", "and", "for", "our"}]
        for index, token in enumerate(tokens):
            if token in {"summit", "conference", "bootcamp", "workshop"} and index >= 1:
                keys.add("named:" + " ".join(tokens[max(0, index - 1):index + 1]))
        # "Case Competition" and "General Meeting" are categories, not IDs.
        generic = {"case", "competition", "general", "meeting", "workshop", "annual", "yearly"}
        for size in (2, 3, 4):
            tail = tokens[-size:]
            if len(tail) == size and any(token not in generic for token in tail[:-1]):
                keys.add("named:" + " ".join(tail))
    return keys


def event_speaker_call(draft, raw):
    """Only explicit speaker calls may bridge an event/ongoing classification."""
    return draft["opportunity"]["kind"] == "ongoing_opportunity" and bool(re.search(
        r"give (?:a |an? )?(?:five|\d+)[ -]minute talk|speaker applications?|call for speakers",
        raw.get("caption_raw") or "", re.I))


def _normalized_location(value):
    return re.sub(r"\b([a-z]{2,3})[ -]*(\d{2,4}[a-z]?)\b", r"\1\2", value.casefold().strip()).removesuffix(", utsc")


def compatible(group, item):
    draft, raw = item
    opportunity = draft["opportunity"]
    for previous, prior_raw in group:
        prior = previous["opportunity"]
        if prior["organizer_id"] != opportunity["organizer_id"]:
            # Only identical dated titles with matching venues qualify across organizers.
            if not (prior.get("start_date") and prior["start_date"] == opportunity.get("start_date")
                    and any(key.startswith("exact-title:") for key in identity_keys(previous, prior_raw) & identity_keys(draft, raw))
                    and prior.get("location") and _normalized_location(prior["location"]) == _normalized_location(opportunity.get("location") or "")):
                return False
        if any(re.search(r"\b(?:group commute|commute rsvp|commute together)\b", source.get("caption_raw") or "", re.I) for source in (raw, prior_raw)):
            if not all(re.search(r"\b(?:group commute|commute together)\b", source.get("caption_raw") or "", re.I) for source in (raw, prior_raw)):
                return False
        if prior["kind"] != opportunity["kind"]:
            if not ((prior["kind"] == "event" and event_speaker_call(draft, raw)) or
                    (opportunity["kind"] == "event" and event_speaker_call(previous, prior_raw))):
                return False
        # Undated calls must not attach to a different year's recurring event.
        if prior_raw.get("posted_at") and raw.get("posted_at"):
            posted = lambda source: datetime.fromisoformat(source["posted_at"].replace("Z", "+00:00"))
            if abs((posted(raw) - posted(prior_raw)).total_seconds()) > 120 * 86400:
                return False
        if prior.get("start_date") and opportunity.get("start_date") and prior["start_date"] != opportunity["start_date"]:
            return False
        if (prior.get("start_at") and prior.get("end_at") and opportunity.get("start_at") and opportunity.get("end_at")
                and (prior["end_at"] <= opportunity["start_at"] or opportunity["end_at"] <= prior["start_at"])
                and not re.search(r"\b(?:updated time|correction|rescheduled)\b", raw.get("caption_raw") or "", re.I)):
            return False
        if not identity_keys(previous, prior_raw) & identity_keys(draft, raw):
            return False
        years = lambda text: set(re.findall(r"\b20\d{2}\b", text or ""))
        old_years, new_years = years(prior_raw.get("caption_raw")), years(raw.get("caption_raw"))
        if old_years and new_years and not old_years & new_years:
            return False
        # Preserve separate recurring sessions even when a common series name matches.
        session = lambda text: set(re.findall(r"\b(?:week|session|part|day)\s*(\d+)\b", text or "", re.I))
        a, b = session(prior_raw.get("caption_raw")), session(raw.get("caption_raw"))
        fair_exhibitors = (prior.get("start_date") and prior["start_date"] == opportunity.get("start_date")
                           and all(re.search(r"\bget experience fair\b", source.get("caption_raw") or "", re.I) for source in (raw, prior_raw))
                           and any(re.search(r"\bmeet the exhibitors\b", source.get("caption_raw") or "", re.I) for source in (raw, prior_raw)))
        speaker_intros = (prior.get("start_date") and prior["start_date"] == opportunity.get("start_date")
                          and all(re.search(r"\b(?:guest speakers|meet the speakers|club introduction)\b", source.get("caption_raw") or "", re.I) for source in (raw, prior_raw)))
        if a and b and a != b and not (fair_exhibitors or speaker_intros):
            return False
        if a != b and (a or b) and not (prior.get("start_date") and prior["start_date"] == opportunity.get("start_date")):
            return False
    return True


def merge_group(data_dir: Path, members: list[tuple[dict, dict]]) -> dict:
    """Source drafts stay intact; a group has its own revision and provenance."""
    members = sorted(members, key=lambda item: (item[1].get("posted_at") or "", item[1]["source_post_id"]))
    base, raw = members[0]
    member_ids = {source["source_post_id"] for _, source in members}
    previous_groups = []
    for previous_path in (data_dir / "event_groups").glob("*.json"):
        previous = json.loads(previous_path.read_text(encoding="utf-8"))
        overlap = len(member_ids & {member["source_post_id"] for member in previous["members"]})
        if previous["canonical_post_id"] in member_ids and overlap >= 2:
            previous_groups.append((overlap, previous["canonical_post_id"]))
    if previous_groups:
        preferred = sorted(previous_groups, key=lambda item: (-item[0], item[1]))[0][1]
        base, raw = next(item for item in members if item[1]["source_post_id"] == preferred)
    leader = raw["source_post_id"]
    merged = copy.deepcopy(base)
    opportunity = merged["opportunity"]
    if any(draft["opportunity"]["kind"] == "event" for draft, _ in members):
        opportunity["kind"] = "event"
    ids = [leader] + [item[1]["source_post_id"] for item in members if item[1]["source_post_id"] != leader]
    opportunity["source_post_ids"] = ids
    provenance = {}
    updates = []
    # All evidence remains available, with post IDs in the private provenance.
    merged["evidence"] = [copy.deepcopy(evidence) for draft, _ in members for evidence in draft["evidence"]]
    merged["conflicts"] = sorted(set(conflict for draft, _ in members for conflict in draft["conflicts"]))
    for field in ("title", "description", "location", "registration_url", "eligibility_note"):
        choices = [(draft["opportunity"].get(field), source, draft) for draft, source in members
                   if draft["opportunity"].get(field)]
        if not choices:
            continue
        if field == "title":
            selected = next((item for item in choices if re.fullmatch(r"[A-Z]{3,12}\s*20\d{2}", item[0])), choices[0])
        elif field == "description":
            selected = max(choices, key=lambda item: len(item[0]))
        else:
            selected = choices[-1]
        opportunity[field] = selected[0]
        provenance[field] = selected[1]["source_post_id"]
    if opportunity["format"] == "unknown":
        # Read the format where the venue was read; otherwise use the latest post that states one.
        known = [(draft["opportunity"]["format"], source) for draft, source in members if draft["opportunity"]["format"] != "unknown"]
        chosen = next((item for item in known if item[1]["source_post_id"] == provenance.get("location")), known[-1] if known else None)
        if chosen:
            opportunity["format"], provenance["format"] = chosen[0], chosen[1]["source_post_id"]
    for prefix in ("start", "end", "deadline"):
        _merge_temporal(prefix, members, merged, provenance, updates)
    opportunity["date_precision"] = opportunity["start_precision"]
    merged["missing_fields"] = [field for field in base["missing_fields"] if not opportunity.get(field)]
    for field in ("skill_ids", "activity_type_ids", "topic_ids"):
        opportunity[field] = sorted({value for draft, _ in members for value in draft["opportunity"][field]})
    fingerprint_members = [{"source_post_id": source["source_post_id"], "content_hash": source["content_hash"],
                            "content_revision": draft["opportunity"]["content_revision"]} for draft, source in members]
    fingerprint = hashlib.sha256(json.dumps({"members": fingerprint_members,
        "opportunity": {key: value for key, value in opportunity.items() if key not in {"verified_at", "content_revision", "change_pending"}},
        "conflicts": merged["conflicts"], "evidence": merged["evidence"]}, sort_keys=True).encode()).hexdigest()
    path = data_dir / "event_groups" / f"{leader}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    revision = (old["content_revision"] + int(old["fingerprint"] != fingerprint)) if old else max(draft["opportunity"]["content_revision"] for draft, _ in members) + 1
    merged["draft_id"] = f"event_{leader}"
    if old and old["fingerprint"] != fingerprint:
        unchanged_sources = ({item["source_post_id"]: item["content_hash"] for item in old["members"]}
                             == {item["source_post_id"]: item["content_hash"] for item in fingerprint_members})
        if unchanged_sources and same_reviewed_facts(old["draft"], merged):
            revision = old["content_revision"]
    opportunity.update(content_revision=revision, change_pending=True)
    record = {"active": True, "canonical_post_id": leader, "content_revision": revision, "fingerprint": fingerprint,
              "members": fingerprint_members, "field_sources": provenance, "updates": updates, "draft": merged}
    if old and old["content_revision"] != revision:
        archive = data_dir / "event_group_history" / leader / f"{old['content_revision']}.json"
        if not archive.exists():
            atomic_json(archive, old)
    atomic_json(path, record)
    return record


def consolidate(data_dir: Path, drafts: list[tuple[dict, dict]]):
    for path in (data_dir / "event_groups").glob("*.json"):
        old = json.loads(path.read_text(encoding="utf-8"))
        old["active"] = False
        atomic_json(path, old)
    groups = []
    for item in sorted(drafts, key=lambda item: (item[1].get("posted_at") or "", item[1]["source_post_id"])):
        group = next((group for group in groups if compatible(group, item)), None)
        if group is None:
            groups.append([item])
        else:
            group.append(item)
    return [merge_group(data_dir, group) for group in groups if len(group) > 1]


def display_draft(data_dir: Path, draft: dict) -> dict:
    if draft["opportunity"]["opportunity_id"].startswith("club_session_"):
        return draft
    path = data_dir / "event_groups" / f"{draft['opportunity']['source_post_id']}.json"
    if path.exists():
        group = json.loads(path.read_text(encoding="utf-8"))
        if group.get("active", True):
            return group["draft"]
    return draft
