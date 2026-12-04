from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from src.opportunities import api_collect, collect
from src.opportunities.drafts import atomic_json
from src.opportunities.state import OpportunityState
from src.opportunities.runner import run_account_checks


@pytest.mark.parametrize("ocr_status", ["complete", "empty", "low_confidence"])
def test_api_reuses_unchanged_poster_and_stops_at_usage_threshold(monkeypatch, tmp_path, ocr_status):
    data_dir = tmp_path / "opportunities"
    monkeypatch.setattr(api_collect, "ROOT", tmp_path)
    monkeypatch.setattr(api_collect, "DATA_DIR", data_dir)
    monkeypatch.setattr(collect, "DATA_DIR", data_dir)
    monkeypatch.setenv("UTSC_META_ACCESS_TOKEN", "fixture-token")
    monkeypatch.setenv("UTSC_META_CALLER_IG_ID", "123")
    account = {"organizer_id": "ds3_utsc", "username": "ds3.utsc"}
    post = {
        "id": "42", "caption": "Register for our workshop",
        "permalink": "https://www.instagram.com/p/workshop/",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "media_type": "IMAGE",
    }
    calls = []

    def get(url, **kwargs):
        assert url.startswith("https://graph.facebook.com/")
        assert kwargs["headers"] == {"Authorization": "Bearer fixture-token"}
        fields = kwargs["params"]["fields"]
        calls.append(fields)
        row = {**post, "media_url": "https://test.cdninstagram.com/image"}
        response = {"username": "ds3.utsc", "media": {"data": [row]}}
        return SimpleNamespace(status_code=200, headers={}, json=lambda: {"business_discovery": response})

    poster_downloads = []

    def download(url, position, _session):
        poster_downloads.append(url)
        poster = data_dir / "poster"
        poster.parent.mkdir(parents=True, exist_ok=True)
        poster.write_bytes(b"fixture-image")
        return {
            "position": position, "type": "image", "source_url": None,
            "local_path": "opportunities/poster", "sha256": "b" * 64,
            "width": 10, "height": 10, "download_status": "downloaded",
        }

    def process(data, raw, *, version):
        atomic_json(data / "draft_versions" / f"{raw['source_post_id']}.json",
                    {**version, "ready": True, "reason": None})

    monkeypatch.setattr(api_collect, "_download_image", download)
    monkeypatch.setattr(api_collect, "process_local_post", process)
    monkeypatch.setattr(api_collect, "_run_local_ocr", lambda paths: {str(path): {"status": ocr_status} for path in paths})
    monkeypatch.setattr(api_collect, "reprocess", lambda _: {"counts": {}})
    state = OpportunityState(tmp_path / "state.sqlite3")
    collector = api_collect.InstagramApiCollector(state, SimpleNamespace(get=get), 30, 12)

    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(calls) == 2
    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(calls) == 3 and len(poster_downloads) == 1
    version = json.loads((data_dir / "draft_versions" / "workshop.json").read_text())
    assert version["processing_issues"] == ([] if ocr_status == "complete" else [f"ocr_{ocr_status}"])
    collector.usage = 80
    stopped = run_account_checks(collector, [account, account], state=state)
    assert stopped["results"][0]["status"] == "blocked"
    assert len(stopped["results"]) == 1 and len(calls) == 3
