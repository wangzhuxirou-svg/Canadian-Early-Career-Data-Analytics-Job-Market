"""Postings that earlier rounds collected for six roles before the website accepted them.

The rows stay in the private history. A release adds them once; new rounds search these
roles in the ordinary query matrix.
"""

import json

import pandas as pd

from config.settings import NEW_ROLE_KEYWORDS
from src.clean import clean_jobs
from src.feature_engineering import engineer_features


def stored_jobs(history_dir) -> pd.DataFrame:
    """Return stored postings that meet the usual rules for role, level, country and date."""
    from src.pipeline import _select_analysis_jobs

    path = history_dir / "new_roles" / "jobs.jsonl"
    rows = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()] if path.is_file() else []
    cleaned = clean_jobs(pd.DataFrame(rows))[0] if rows else pd.DataFrame()
    if cleaned.empty:
        return pd.DataFrame()
    return _select_analysis_jobs(engineer_features(cleaned), set(NEW_ROLE_KEYWORDS))
