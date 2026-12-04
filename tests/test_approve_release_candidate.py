import json

import pytest

from src import approve_release_candidate as release


@pytest.mark.parametrize("same_run", [True, False])
def test_batch_approval_is_limited_to_the_reviewed_instagram_records(tmp_path, monkeypatch, same_run):
    ref = "https://github.com/owner/repo/actions/runs/10"
    digest = "a" * 64
    approved = {"opportunity_id": "existing", "eligibility": {"decision": "human_approved", "content_revision": 1}}
    automatic = {"opportunity_id": "new", "source": "instagram",
                 "eligibility": {"decision": "auto_candidate", "content_revision": 3}}
    provenance_path = tmp_path / "dataset_provenance.json"
    provenance_path.write_text(json.dumps({"datasets": {"opportunities": {"records": [approved, automatic]}}}))
    (tmp_path / release.RELEASE_EVIDENCE).write_text(json.dumps({"sources": [{
        "dataset": "opportunities",
        "status": "verified_publishable",
        "usage_ref": ref if same_run else "https://github.com/owner/repo/actions/runs/9",
        "record_ids": ["new"],
    }]}))
    checksummed = []
    monkeypatch.setattr(release, "_write_checksums", checksummed.append)

    if not same_run:
        with pytest.raises(ValueError, match="lacks evidence for this Instagram review run"):
            release._apply_instagram_batch_approval(tmp_path, digest, ref)
        assert not checksummed
        return

    release._apply_instagram_batch_approval(tmp_path, digest, ref)
    records = json.loads(provenance_path.read_text())["datasets"]["opportunities"]["records"]
    assert records[0] == approved
    assert records[1]["eligibility"] == {
        "decision": "human_approved",
        "content_revision": 3,
        "batch_approval": {"archive_sha256": digest, "approval_ref": ref},
    }
    assert checksummed == [tmp_path]
