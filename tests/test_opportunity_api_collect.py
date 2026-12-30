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
    ocr_runs = []
    def run_ocr(paths, **_):
        ocr_runs.append(paths)
        return {str(path): {"status": ocr_status} for path in paths}
    monkeypatch.setattr(api_collect, "_run_local_ocr", run_ocr)
    monkeypatch.setattr(api_collect, "reprocess", lambda _: {"counts": {}})
    state = OpportunityState(tmp_path / "state.sqlite3")
    collector = api_collect.InstagramApiCollector(state, SimpleNamespace(get=get), 30, 12)

    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(calls) == 2
    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(calls) == 3 and len(poster_downloads) == 1
    version = json.loads((data_dir / "draft_versions" / "workshop.json").read_text())
    assert version["processing_issues"] == ([] if ocr_status == "complete" else [f"ocr_{ocr_status}"])
    receipt = data_dir / "api-observations" / "workshop.json"
    old = json.loads(receipt.read_text())
    old.pop("ocr_pipeline_version")
    atomic_json(receipt, old)
    # An exhausted upgrade budget keeps the saved reading without failing the account.
    collector.ocr_upgrade_seconds = 0
    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(ocr_runs) == 1 and collector.ocr_upgrades_deferred == 1
    assert json.loads(receipt.read_text()) == old
    collector.ocr_upgrade_seconds = 60
    # So does an upgrade that times out.
    monkeypatch.setattr(api_collect, "_run_local_ocr", lambda paths, **_: "Local OCR exceeded its time limit.")
    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert json.loads(receipt.read_text()) == old
    assert json.loads((data_dir / "draft_versions" / "workshop.json").read_text()) == version
    monkeypatch.setattr(api_collect, "_run_local_ocr", run_ocr)
    assert run_account_checks(collector, [account], state=state)["status"] == "complete"
    assert len(calls) == 6 and len(poster_downloads) == 1 and len(ocr_runs) == 2
    assert json.loads(receipt.read_text())["ocr_pipeline_version"] == api_collect.OCR_PIPELINE_VERSION
    collector.usage = 80
    stopped = run_account_checks(collector, [account, account], state=state)
    assert stopped["results"][0]["status"] == "blocked"
    assert len(stopped["results"]) == 1 and len(calls) == 6


def test_video_media_download_and_carousel(monkeypatch):
    collector = object.__new__(api_collect.InstagramApiCollector)
    collector.session = object()
    calls = []
    def download(url, position, session):
        calls.append((url, position))
        return {"type": "video", "download_status": "downloaded"}
    monkeypatch.setattr(api_collect, "_download_video", download)
    row = {"media_type": "VIDEO", "media_url": "https://test.cdninstagram.com/clip"}
    media, errors = collector._media(row)
    assert media[0]["download_status"] == "downloaded"
    assert not errors
    media, errors = collector._media({"media_type": "CAROUSEL_ALBUM", "children": {"data": [row, {"media_type": "VIDEO"}]}})
    assert calls == [(row["media_url"], 1), (row["media_url"], 1)]
    assert media[1]["download_status"] == "metadata_only"
    assert errors == [api_collect.VIDEO_URL_MISSING]


@pytest.mark.parametrize(("opportunity", "expected"), [
    ({"kind": "event", "start_date": "2027-01-30"}, True),
    ({"kind": "event", "start_date": "2026-12-01"}, False),
    ({"kind": "event"}, False),
    ({"kind": "ongoing_opportunity", "deadline_date": "2027-01-13"}, True),
    ({"kind": "ongoing_opportunity", "deadline_date": "2026-12-02"}, False),
    ({"kind": "ongoing_opportunity"}, True),
])
def test_older_posts_are_reread_only_while_the_activity_is_ahead(monkeypatch, tmp_path, opportunity, expected):
    monkeypatch.setattr(api_collect, "DATA_DIR", tmp_path)
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    assert not api_collect._still_open("post", now)
    atomic_json(tmp_path / "post.json", {})
    atomic_json(tmp_path / "drafts" / "post.json", {"opportunity": opportunity})
    assert api_collect._still_open("post", now) is expected
    atomic_json(tmp_path / "drafts" / "post.json", {"opportunity": opportunity, "exclusion_reason": "recap"})
    assert not api_collect._still_open("post", now)


def test_post_removed_on_request_is_not_collected_again(monkeypatch, tmp_path):
    data_dir = tmp_path / "opportunities"
    monkeypatch.setattr(api_collect, "ROOT", tmp_path)
    monkeypatch.setattr(api_collect, "DATA_DIR", data_dir)
    monkeypatch.setattr(collect, "DATA_DIR", data_dir)
    monkeypatch.setenv("UTSC_META_ACCESS_TOKEN", "fixture-token")
    monkeypatch.setenv("UTSC_META_CALLER_IG_ID", "123")
    atomic_json(data_dir / "retention" / "posts.json",
                {"last_cleanup_at": None, "posts": {"removed": {"removed_on_request_at": "2026-12-29T00:00:00Z"},
                                                    "cleaned": {"media_removed_at": "2026-12-29T00:00:00Z"}}})
    rows = [{"id": post_id, "caption": "Register for our workshop", "media_type": "TEXT",
             "permalink": f"https://www.instagram.com/p/{post_id}/",
             "timestamp": datetime.now(timezone.utc).isoformat()} for post_id in ("removed", "cleaned")]
    response = {"business_discovery": {"username": "ds3.utsc", "media": {"data": rows}}}
    session = SimpleNamespace(get=lambda *_, **__: SimpleNamespace(status_code=200, headers={}, json=lambda: response))
    monkeypatch.setattr(api_collect, "process_local_post", lambda *_, **__: None)
    monkeypatch.setattr(api_collect, "reprocess", lambda _: {"counts": {}})
    state = OpportunityState(tmp_path / "state.sqlite3")
    collector = api_collect.InstagramApiCollector(state, session, 30, 12)

    run_account_checks(collector, [{"organizer_id": "ds3_utsc", "username": "ds3.utsc"}], state=state)

    assert not (data_dir / "removed.json").exists() and (data_dir / "cleaned.json").exists()
    inventory = json.loads((data_dir / "feed-inventory" / "ds3_utsc.json").read_text())
    assert [row["source_post_id"] for row in inventory["posts"]] == ["cleaned"]
