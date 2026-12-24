"""Collect jobs for the roles that the website will add, without publishing them.

The rows stay in the private history until the website accepts the new role IDs. They are
not part of a release, its query matrix or its evidence. Searches use leftover requests.
"""

import json
from collections import Counter

import pandas as pd

from config.settings import (
    CAREER_LEVEL_QUERIES, CORE_ROLE_FAMILIES, NEW_ROLE_KEYWORDS, NEW_ROLE_QUERIES, PRIMARY_LOCATION, located_query,
)
from src.clean import clean_jobs
from src.feature_engineering import (
    classify_role_title, contain_keyword, engineer_features, normalized_matching_text,
)
from src.history import CollectionHistory


# Levels in the order in which they find most postings.
LEVELS = ("internship", "entry_level", "new_grad")


def classify_new_role(title: str) -> str | None:
    """Return the new role of a title that belongs to none of the published roles."""
    if classify_role_title(title) in CORE_ROLE_FAMILIES:
        return None
    text = normalized_matching_text(title)
    return next((role for role, keywords in NEW_ROLE_KEYWORDS.items()
                 if any(contain_keyword(text, normalized_matching_text(keyword)) for keyword in keywords)), None)


def _paths(history: CollectionHistory):
    folder = history.history_dir / "new_roles"
    return folder / "jobs.jsonl", folder / "searches.json"


def collect(history: CollectionHistory, limit: int, fetch_page, track, pause=lambda: None) -> tuple[int, bool]:
    """Run up to limit searches, the longest unsearched first.

    Return the requests made and whether the source kept answering.
    """
    jobs_path, state_path = _paths(history)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    tasks = [
        {"role_family": role, "search_level": level, "role_query": query,
         "query": f"({query}) AND ({CAREER_LEVEL_QUERIES[level]})"}
        for level in LEVELS for role, query in NEW_ROLE_QUERIES.items()
    ]
    # A resumed round does not repeat its searches. The sort keeps the order above for ties.
    waiting = [task for task in tasks if state.get(history.query_key(task), {}).get("run_id") != history.run_id]
    waiting.sort(key=lambda task: state.get(history.query_key(task), {}).get("searched_at", ""))
    requests = 0
    for task in waiting[:limit]:
        key = history.query_key(task)
        times = state.get(key, {}).get("times", 0)
        task["query"] = located_query(task["query"], None if times % 2 else PRIMARY_LOCATION)
        history.record_side_request(history.run_id, task["query"], f"new_role:{key}")
        requests += 1
        try:
            rows = track(fetch_page(task, 1), task, 1)
        except Exception as error:
            print(f"new-role search stopped: {type(error).__name__}")
            return requests, False
        jobs_path.parent.mkdir(parents=True, exist_ok=True)
        with jobs_path.open("a", encoding="utf-8", newline="\n") as file:
            file.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        state[key] = {"run_id": history.run_id, "searched_at": history._now_text(), "times": times + 1}
        history._write_atomic(state_path, json.dumps(state, indent=2) + "\n")
        pause()
    return requests, True


def stored_jobs(history: CollectionHistory) -> pd.DataFrame:
    """Return stored postings that meet the usual rules for level, country and date."""
    from src.pipeline import _select_analysis_jobs

    jobs_path, _ = _paths(history)
    rows = [json.loads(line) for line in jobs_path.open(encoding="utf-8") if line.strip()] if jobs_path.is_file() else []
    if not rows:
        return pd.DataFrame()
    frame = engineer_features(clean_jobs(pd.DataFrame(rows))[0])
    frame["classified_role_family"] = frame["job_title"].map(classify_new_role)
    frame = _select_analysis_jobs(frame, set(NEW_ROLE_QUERIES))
    names = frame["job_title"].str.casefold() + "|" + frame["employer_name"].fillna("").str.casefold()
    return frame.loc[~names.duplicated()]


def summary(history: CollectionHistory) -> str:
    """Count stored postings by role, without any private text."""
    frame = stored_jobs(history)
    counts = Counter(frame["classified_role_family"]) if len(frame) else Counter()
    return "\n".join(["## New roles collected so far (not published)", "",
                      *(f"- {role}: {counts[role]}" for role in NEW_ROLE_QUERIES)]) + "\n"


if __name__ == "__main__":
    print(summary(CollectionHistory()))
