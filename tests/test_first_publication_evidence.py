import io
import json
from zipfile import ZipFile
import pytest
from src.first_publication_evidence import (
    observe, sha, apply_publication_evidence, validate_publication_evidence,
)

C = "c" * 40

def fixture(version, ids):
    raw = json.dumps({"manifest": {"dataset_version": version, "run_status": "complete"},
                      "opportunities": [{"opportunity_id": key, "review_status": "approved"} for key in ids]}).encode()
    inv = b"fixture inventory"
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("bundle.json", raw)
        z.writestr("SHA256SUMS.txt", inv)
    archive = buf.getvalue()
    pin = dict(datasetVersion=version, contractCommit="a"*40, archiveSha256=sha(archive),
               bundleSha256=sha(raw), inventorySha256=sha(inv))
    receipt = {k:v for k,v in pin.items() if k != "archiveSha256"}
    receipt.update(target="production", codeCommit=C)
    return dict(pin=pin, receipt=receipt, archive_bytes=archive, merged_commit=C)


def observation(previous, version, ids, day, predecessor=None):
    evidence = fixture(version, ids)
    return observe(previous, **evidence,
                   previous_archive_sha=predecessor if predecessor is not None else
                   previous["last"]["archiveSha256"] if previous else None,
                   observed_at=f"2026-12-{day:02d}T10:00:00Z")


def test_verified_live_chain_gap_and_reappearance():
    a = observation(None, "2.0.1", ["legacy"], 22)
    assert a["records"]["legacy"]["at"] is None
    b = observation(a, "2.0.2", ["legacy", "new-event"], 23)
    assert b["records"]["new-event"]["at"] == "2026-12-23T10:00:00Z"
    c = observation(b, "2.0.3", ["other"], 24)
    d = observation(c, "2.0.4", ["new-event", "legacy"], 25)
    assert d["records"]["new-event"] == b["records"]["new-event"]
    assert d["records"]["legacy"]["at"] is None
    assert d["records"]["other"] == c["records"]["other"]
    gap = observation(d, "2.0.6", ["unknown-after-gap"], 26, predecessor="f"*64)
    assert gap["records"]["unknown-after-gap"]["at"] is None


@pytest.mark.parametrize("changed", ["staging", "commit", "receipt_bundle", "pin_inventory", "archive"])
def test_no_proof_no_stamp(changed):
    evidence = fixture("2.0.1", ["new"])
    if changed == "staging": evidence["receipt"]["target"] = "staging"
    elif changed == "commit": evidence["receipt"]["codeCommit"] = "b"*40
    elif changed == "receipt_bundle": evidence["receipt"]["bundleSha256"] = "f"*64
    elif changed == "pin_inventory": evidence["pin"]["inventorySha256"] = "f"*64
    elif changed == "archive": evidence["archive_bytes"] += b"invalid"
    with pytest.raises(ValueError):
        observe(None, **evidence, previous_archive_sha=None, observed_at="2026-12-31T10:00:00Z")


def test_candidate_only_backfills_immutable_confirmations():
    a = observation(None, "2.0.1", ["legacy"], 22)
    b = observation(a, "2.0.2", ["new-event"], 23)
    candidate = {"manifest": {"generated_at": "2026-12-24T12:00:00Z"},
                 "opportunities": [{"opportunity_id": k} for k in ["legacy","new-event","not-live"]]}
    p = {"datasets":{"opportunities":{}}}
    apply_publication_evidence(candidate,p,b)
    assert [x["first_published_at"] for x in candidate["opportunities"]] == [None, "2026-12-23T10:00:00Z",None]
    validate_publication_evidence(candidate,p)
    candidate["opportunities"][2]["first_published_at"] = "2026-12-24T11:00:00Z"
    with pytest.raises(ValueError):
        validate_publication_evidence(candidate,p)


def test_approval_timestamp_without_evidence_rejected():
    with pytest.raises(ValueError):
        validate_publication_evidence({"opportunities":[{"first_published_at":"2026-12-24T12:00:00Z"}]},
                                      {"datasets":{"opportunities":{}}})
def test_opt_in_write_once_continuation_requires_predecessor_and_live_receipt():
    from src.release_handoff import make_intent, intent_key, Blocked
    from src.observe_publication import persist_observation, evidence_key

    prior = fixture("2.0.1", ["prior"])["pin"]
    data = fixture("2.0.2", ["prior","new"])
    pin = {**data["pin"], "approvalRef": "https://github.com/example/data/actions/runs/1"}
    intent = make_intent(pin, {"pin": prior, "commit": "a"*40}, "1"*64, pin["approvalRef"])
    class Store:
        def __init__(self):
            self.docs={intent_key("2.0.2"): intent}
            self.writes=0
        def document(self,key): return self.docs.get(key)
        def read(self,key):
            assert key == intent["signedObject"]
            return data["archive_bytes"]
        def save_once(self,key,document):
            assert key not in self.docs
            self.docs[key] = document
            self.writes += 1
    class Website:
        def head(self,target): return C
        def pin(self,head): return pin
        def pr(self,target,approval): return {"merged_at":"2026-12-22T10:00:00Z","merge_commit_sha":C}
        def deployment(self,target): return data["receipt"]
    store, site = Store(), Website()
    with pytest.raises(Blocked):
        persist_observation(store,site)
    assert store.writes == 0
    result = persist_observation(store,site,bootstrap=True)
    assert result["records"]["new"]["at"] is None
    assert store.writes == 1
    assert persist_observation(store,site) == result
    assert store.writes == 1
    assert store.docs[evidence_key(pin["archiveSha256"])] == result
