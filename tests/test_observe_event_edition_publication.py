"""Read-only observer tests; no real GitHub/R2/website calls."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from src.event_editions import EditionError, instant
from src.observe_event_edition_publication import observe_live, save_local_proof
from src.release_handoff import Blocked, intent_key, make_intent

from tests.test_event_editions import history_source


class FakeStore:
    def __init__(self, pin, archive):
        self.archive = archive
        baseline = {"commit": "a" * 40, "pin": {**pin, "datasetVersion": "2.0.0"}}
        self.intent = make_intent(pin, baseline, "f" * 64,
                                  "https://github.com/example/data/actions/runs/1")

    def document(self, key):
        if self.intent is None:
            return None
        assert key == intent_key(self.intent["pin"]["datasetVersion"])
        return deepcopy(self.intent)

    def read(self, key):
        assert key == self.intent["signedObject"]
        return self.archive


class FakeWebsite:
    def __init__(self, source, target, redeploy):
        self.target = target
        self.merge = "b" * 40
        self.current = "c" * 40 if redeploy else self.merge
        self.source_pin = {**source.pin, "approvalRef": "synthetic-review"}
        self.merge_pin = deepcopy(self.source_pin)
        self.receipt = {**source.receipt, "codeCommit": self.current}
        self.pr_info = {"merged_at": "2027-01-01T14:00:00Z", "merge_commit_sha": self.merge}
        self.comparison = {"status": "ahead", "merge_base_commit": {"sha": self.merge}}
        self.head_calls = 0
        self.receipt_calls = 0
        self.race = None

    def head(self, target):
        assert target == self.target
        self.head_calls += 1
        return "d" * 40 if self.race == "head" and self.head_calls > 1 else self.current

    def pin(self, commit):
        if commit == self.merge:
            return deepcopy(self.merge_pin)
        assert commit == self.current
        return deepcopy(self.source_pin)

    def pr(self, target, intent):
        assert target == self.target
        return deepcopy(self.pr_info)

    def deployment(self, target):
        assert target == self.target
        self.receipt_calls += 1
        if self.race == "receipt" and self.receipt_calls > 1:
            return {**self.receipt, "codeCommit": "d" * 40}
        return deepcopy(self.receipt)

    def api(self, path):
        assert path == f"compare/{self.merge}...{self.current}?per_page=1"
        return deepcopy(self.comparison)


def fixture(target="staging", redeploy=False):
    source = history_source(1, ["reviewed"], "2027-01-01T16:00:00Z", "2027-01-01T16:00:01Z", target)
    site = FakeWebsite(source, target, redeploy)
    return FakeStore(site.source_pin, source.archive_bytes), site


OBSERVED = instant("2027-01-01T16:00:00Z")


class TestObserveLive(unittest.TestCase):
    def test_verified_staging_exact_merge(self):
        store, site = fixture()
        proof = observe_live(store, site, "staging", clock=lambda: OBSERVED)
        self.assertEqual(proof.target, "staging")
        self.assertEqual(proof.code_commit, site.current)
        self.assertEqual(proof.reviewed_ids, {"reviewed"})
        self.assertEqual(proof.proof()["observed_at"], "2027-01-01T16:00:00Z")
        self.assertNotIn("available_at", proof.proof())
        self.assertEqual(site.head_calls, 2)
        self.assertEqual(site.receipt_calls, 2)
        with TemporaryDirectory() as temporary:
            destination = Path(temporary) / "proof"
            save_local_proof(proof, destination)
            result = json.loads((destination / "proof.json").read_text())
            self.assertEqual(result, proof.proof())
            self.assertEqual((destination / "approved.zip").read_bytes(), proof.archive_bytes)
            with self.assertRaises(FileExistsError):
                save_local_proof(proof, destination)

    def test_production_same_pin_later_code_redeploy(self):
        store, site = fixture("production", redeploy=True)
        proof = observe_live(store, site, "production", clock=lambda: OBSERVED)
        self.assertEqual(proof.code_commit, "c" * 40)
        self.assertEqual(proof.target, "production")

    def test_reject_not_descendant_or_pin_change(self):
        for kind in ("diverged", "wrong-base", "different-pin"):
            with self.subTest(kind=kind):
                store, site = fixture(redeploy=True)
                if kind == "diverged":
                    site.comparison["status"] = "diverged"
                elif kind == "wrong-base":
                    site.comparison["merge_base_commit"]["sha"] = "d" * 40
                else:
                    site.merge_pin["archiveSha256"] = "f" * 64
                with self.assertRaises(EditionError):
                    observe_live(store, site, "staging", clock=lambda: OBSERVED)

    def test_missing_handoff_unmerged_wrong_target_and_archive(self):
        for kind in ("missing-handoff", "unmerged", "target", "archive", "missing-archive", "pin"):
            with self.subTest(kind=kind):
                store, site = fixture()
                if kind == "missing-handoff":
                    store.intent = None
                elif kind == "unmerged":
                    site.pr_info["merged_at"] = None
                elif kind == "target":
                    site.receipt["target"] = "production"
                elif kind == "archive":
                    store.archive = b"not-approved"
                elif kind == "missing-archive":
                    store.archive = None
                else:
                    store.intent["pin"]["archiveSha256"] = "f" * 64
                with self.assertRaises((EditionError, Blocked)):
                    observe_live(store, site, "staging", clock=lambda: OBSERVED)

    def test_race_invalidates_observation(self):
        for kind in ("head", "receipt"):
            store, site = fixture()
            site.race = kind
            with self.subTest(kind=kind), self.assertRaises(EditionError):
                observe_live(store, site, "staging", clock=lambda: OBSERVED)


if __name__ == "__main__":
    unittest.main()
