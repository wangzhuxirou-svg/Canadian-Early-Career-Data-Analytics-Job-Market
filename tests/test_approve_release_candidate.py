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


@pytest.mark.parametrize("batch", [True, False])
def test_expired_candidate_signals_rebuild_only_for_instagram_batch(monkeypatch, batch):
    import sys
    from src.export_bundle import ExpiredOpportunityError

    args = ["approve_release_candidate", "candidate.zip", "digest", "2.0.1", "signed"]
    if batch:
        args.append("--approve-instagram-batch")
    monkeypatch.setattr(sys, "argv", args)

    def expired(*args, **kwargs):
        raise ExpiredOpportunityError("expired_deadline")

    monkeypatch.setattr(release, "approve_archive", expired)
    if batch:
        with pytest.raises(SystemExit) as error:
            release.main()
        assert error.value.code == 42
    else:
        with pytest.raises(ExpiredOpportunityError):
            release.main()


def test_approval_time_becomes_the_first_publication_time_of_new_activities_only(tmp_path, monkeypatch):
    path = tmp_path / "dataset_provenance.json"
    records = [{"opportunity_id": "new", "first_published_at": None},
               {"opportunity_id": "known", "first_published_at": "2026-12-30T04:00:00Z"},
               {"opportunity_id": "before_times_were_recorded"}]
    path.write_text(json.dumps({"datasets": {"opportunities": {"records": records}}}))
    checksummed = []
    monkeypatch.setattr(release, "_write_checksums", checksummed.append)
    for approved_at in ("2027-01-04T03:00:00Z", "2027-01-07T03:00:00Z"):
        release._stamp_first_publication(tmp_path, approved_at)
    assert json.loads(path.read_text())["datasets"]["opportunities"]["records"] == [
        {**records[0], "first_published_at": "2027-01-04T03:00:00Z"}, records[1], records[2]]
    assert checksummed == [tmp_path]
