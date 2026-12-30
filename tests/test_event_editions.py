"""Synthetic, no-network fixed-edition contract tests."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from src.event_editions import (
    EditionError, StoredEdition, StoredPublication, approved_ids, cutoff,
    hash_bytes, instant, private_key, public_path, seal_edition, utc_seconds, validate_edition, valid_id,
)


def history_source(version, ids, observed, available, target="staging", *, decisions=None,
                   kinds=None, revisions=None):
    decisions = decisions or {}
    revisions = revisions or {}
    kinds = kinds or {}
    dataset_version = f"2.0.{version}"
    bundle = {"manifest": {"dataset_version": dataset_version, "run_status": "complete"},
              "opportunities": [{"opportunity_id": ident, "kind": kinds.get(ident, "event"),
                                  "review_status": "approved", "content_revision": 1} for ident in ids]}
    provenance = {"datasets": {"opportunities": {"records": [
        {"opportunity_id": ident, "eligibility": {"decision": decisions.get(ident, "human_approved"),
                                                    "content_revision": revisions.get(ident, 1)},
         # #68 approval stamp: intentionally ignored by the fixed edition generator.
         "first_published_at": "2026-12-25T08:00:00Z"}
        for ident in ids]}}}
    raw, review_raw = json.dumps(bundle).encode(), json.dumps(provenance).encode()
    inventory = (f"{hash_bytes(raw)}  bundle.json\n"
                 f"{hash_bytes(review_raw)}  dataset_provenance.json\n").encode("ascii")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("bundle.json", raw)
        archive.writestr("dataset_provenance.json", review_raw)
        archive.writestr("SHA256SUMS.txt", inventory)
    archive_raw = stream.getvalue()
    pin = {"datasetVersion": dataset_version, "contractCommit": "a" * 40,
           "archiveSha256": hash_bytes(archive_raw), "bundleSha256": hash_bytes(raw),
           "inventorySha256": hash_bytes(inventory)}
    commit = "b" * 40
    receipt = {key: value for key, value in pin.items() if key != "archiveSha256"}
    receipt.update(target=target, codeCommit=commit)
    return StoredPublication(pin, receipt, archive_raw, target, commit, instant(observed), instant(available))


class MemoryStore:
    """Mock of independently timestamped, conditional immutable storage."""
    def __init__(self, sources=()):
        self.sources = list(sources)
        self.editions = {}
        self.clock = instant("2026-12-31T05:00:30Z")
        self.writes = 0

    def now(self):
        return self.clock

    def publications(self, target):
        return deepcopy(self.sources)

    def get_edition(self, target, edition_id):
        return deepcopy(self.editions.get((target, edition_id)))

    def create_once(self, target, edition_id, document, *, not_before, expires_before):
        if not not_before <= self.clock < expires_before:
            raise EditionError("Atomic time-window rejection")
        identity = (target, edition_id)
        if identity not in self.editions:
            self.editions[identity] = StoredEdition(deepcopy(document), self.clock)
            self.writes += 1
        return deepcopy(self.editions[identity])

    def issue(self, ident, *, target="staging", bootstrap="2026-12-31"):
        self.clock = cutoff(ident) + timedelta(seconds=30)
        return seal_edition(self, target=target, edition_id=ident, bootstrap_edition_id=bootstrap)


def ids(document):
    return {row["opportunity_id"]: row for row in document["members"]}


class TestEventEditions(unittest.TestCase):
    def baseline(self):
        return history_source(1, ["legacy", "gone"], "2026-12-30T15:00:00Z", "2026-12-30T15:00:10Z")

    def test_late_evidence_and_approval_stamp(self):
        store = MemoryStore([self.baseline()])
        initial = store.issue("2026-12-31")
        self.assertTrue(initial["bootstrap"])
        self.assertIsNone(initial["previous_edition_id"])
        self.assertTrue(all(r["first_admitted_edition"] is None for r in initial["members"]))
        early = history_source(2, ["legacy", "early"], "2027-01-01T16:00:00Z", "2027-01-01T16:00:10Z")
        late = history_source(3, ["legacy", "early", "late"], "2027-01-02T17:00:00Z", "2027-01-05T12:00:00Z")
        actual_after = history_source(4, ["legacy", "early", "late", "after"],
                                      "2027-01-04T05:10:00Z", "2027-01-04T05:10:05Z")
        # Both late sources physically appear in listing before Monday, but
        # immutable creation metadata proves they weren't available at cutoff.
        store.sources += [early, late, actual_after]
        monday = store.issue("2027-01-04")
        self.assertEqual(set(ids(monday)), {"legacy", "early"})
        self.assertEqual(ids(monday)["early"]["first_admitted_edition"], "2027-01-04")
        self.assertEqual(ids(monday)["early"]["first_published_at"], "2027-01-01T16:00:00Z")
        self.assertEqual(monday["source_pin"], early.pin)
        thursday = store.issue("2027-01-07")
        self.assertEqual(set(ids(thursday)), {"legacy", "early", "late", "after"})
        self.assertEqual(ids(thursday)["late"]["first_admitted_edition"], "2027-01-07")
        self.assertEqual(ids(thursday)["late"]["first_published_at"], "2027-01-02T17:00:00Z")
        self.assertEqual(ids(thursday)["late"]["evidence_available_at"], "2027-01-05T12:00:00Z")
        self.assertEqual(ids(thursday)["after"]["first_admitted_edition"], "2027-01-07")
        self.assertEqual(ids(thursday)["after"]["first_published_at"], "2027-01-04T05:10:00Z")
        self.assertEqual(ids(thursday)["early"], ids(monday)["early"])
        self.assertEqual(store.issue("2027-01-04"), monday)
        self.assertEqual(store.writes, 3)

    def test_gaps_withdrawal_and_stable_reappearance(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        store.sources += [history_source(2, ["legacy", "return"], "2027-01-01T12:00:00Z", "2027-01-01T12:01:00Z")]
        initial = store.issue("2027-01-04")
        store.sources += [history_source(3, ["legacy"], "2027-01-05T12:00:00Z", "2027-01-05T12:01:00Z")]
        missed = "2027-01-07"
        store.clock = cutoff(missed) + timedelta(minutes=20)
        with self.assertRaises(EditionError):
            seal_edition(store, target="staging", edition_id=missed, bootstrap_edition_id="2026-12-31")
        self.assertEqual(set(ids(store.issue("2027-01-11"))), {"legacy"})
        store.sources += [history_source(4, ["legacy", "return", "gone"], "2027-01-12T12:00:00Z", "2027-01-12T12:01:00Z")]
        later = store.issue("2027-01-14")
        self.assertEqual(later["previous_edition_id"], "2027-01-11")
        self.assertEqual(ids(later)["return"], ids(initial)["return"])
        self.assertIsNone(ids(later)["gone"]["first_admitted_edition"])

    def test_missing_seal_still_admits_once_next(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        store.sources.append(history_source(2, ["old", "future"], "2027-01-04T05:10:00Z", "2027-01-04T05:10:10Z"))
        # Monday was not sealed. Thursday is the first successful issue.
        thursday = store.issue("2027-01-07")
        self.assertEqual(thursday["previous_edition_id"], "2026-12-31")
        self.assertEqual(ids(thursday)["future"]["first_admitted_edition"], "2027-01-07")
        self.assertEqual(ids(store.issue("2027-01-11"))["future"], ids(thursday)["future"])

    def test_deterministic_with_code_only_redeploy(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        data = history_source(2, ["new"], "2027-01-01T12:00:00Z", "2027-01-01T12:00:00Z")
        next_code = "c" * 40
        same_data = replace(data, code_commit=next_code, receipt={**data.receipt, "codeCommit": next_code},
                            observed_at=instant("2027-01-02T14:00:00Z"), available_at=instant("2027-01-02T14:00:01Z"))
        store.sources.extend([same_data, data])  # out of order
        document = store.issue("2027-01-04")
        self.assertEqual(document["source_code_commit"], next_code)
        self.assertEqual(ids(document)["new"]["first_published_at"], "2027-01-01T12:00:00Z")
        self.assertEqual(store.issue("2027-01-04"), document)

    def test_rounding_and_exact_cutoff_excluded(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        near = history_source(3, ["new"], "2027-01-04T04:59:59Z", "2027-01-04T05:00:00Z")
        near = replace(near, available_at=instant("2027-01-04T04:59:59Z") + timedelta(microseconds=1))
        self.assertEqual(utc_seconds(near.available_at), "2027-01-04T05:00:00Z")
        store.sources.append(near)
        self.assertNotIn("new", ids(store.issue("2027-01-04")))
        self.assertEqual(ids(store.issue("2027-01-07"))["new"]["first_admitted_edition"], "2027-01-07")

    def test_dst_and_routes(self):
        self.assertEqual(utc_seconds(cutoff("2027-03-11")), "2027-03-11T05:00:00Z")
        self.assertEqual(utc_seconds(cutoff("2027-03-15")), "2027-03-15T04:00:00Z")
        self.assertEqual(utc_seconds(cutoff("2027-11-04")), "2027-11-04T04:00:00Z")
        self.assertEqual(utc_seconds(cutoff("2027-11-08")), "2027-11-08T05:00:00Z")
        self.assertEqual(public_path("2027-01-07"), "/event-editions/v1/2027-01-07.json")
        self.assertNotEqual(private_key("staging", "2027-01-07"), private_key("production", "2027-01-07"))
        for invalid in ("2027-01-06", "2027-02-30", "../2027-01-07"):
            with self.assertRaises(EditionError):
                cutoff(invalid)

    def test_historical_unknown_has_no_popup(self):
        store = MemoryStore([self.baseline()])
        initial = store.issue("2026-12-31")
        self.assertEqual(ids(initial)["legacy"],
                         {"opportunity_id": "legacy", "first_admitted_edition": None,
                          "first_published_at": None, "evidence_available_at": None})

    def test_source_is_not_approval(self):
        store = MemoryStore([])
        with self.assertRaises(EditionError):
            store.issue("2026-12-31")
        self.assertEqual(store.writes, 0)

    def test_reject_wrong_receipt_or_unapproved_event(self):
        original = self.baseline()
        for malformed in (
            replace(original, receipt={**original.receipt, "target": "production"}),
            replace(original, receipt={**original.receipt, "bundleSha256": "f"*64}),
            replace(original, archive_bytes=b"tampered"),
            replace(original, available_at=instant("2026-12-30T12:00:00Z")),
            history_source(1, ["unapproved"], "2026-12-30T15:00:00Z", "2026-12-30T15:00:00Z",
                           decisions={"unapproved": "auto_candidate"}),
            history_source(1, ["old-revision"], "2026-12-30T15:00:00Z", "2026-12-30T15:00:00Z",
                           revisions={"old-revision": 0}),
        ):
            store = MemoryStore([malformed])
            with self.assertRaises(EditionError):
                store.issue("2026-12-31")
            self.assertEqual(store.writes, 0)

    def test_non_event_not_a_member(self):
        store = MemoryStore([history_source(1, ["event", "job"], "2026-12-30T15:00:00Z",
                                             "2026-12-30T15:00:00Z", kinds={"job": "job"})])
        self.assertEqual(set(ids(store.issue("2026-12-31"))), {"event"})

    def test_invalid_history_fail_closed(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        stored = store.editions[("staging", "2026-12-31")]
        stored.document["members"][0]["first_admitted_edition"] = "2026-12-31"
        with self.assertRaises(EditionError):
            store.issue("2027-01-04")
        store = MemoryStore([self.baseline()])
        with self.assertRaises(EditionError):
            store.issue("2027-01-04")  # missing explicit bootstrap

    def test_atomic_seal_time_and_premature_attempt(self):
        store = MemoryStore([self.baseline()])
        store.clock = cutoff("2026-12-31") - timedelta(seconds=1)
        with self.assertRaises(EditionError):
            seal_edition(store, target="staging", edition_id="2026-12-31", bootstrap_edition_id="2026-12-31")
        store.clock = cutoff("2026-12-31") + timedelta(minutes=5)
        with self.assertRaises(EditionError):
            seal_edition(store, target="staging", edition_id="2026-12-31", bootstrap_edition_id="2026-12-31")
        self.assertEqual(store.writes, 0)


    def test_shared_consumer_fixture_manifests_and_invalids(self):
        fixture = json.loads((Path(__file__).parent / "fixtures" / "event-edition-contract-v1.json").read_text(encoding="utf-8"))
        for name, manifest in fixture["manifests"].items():
            with self.subTest(valid=name):
                ident = manifest["edition_id"]
                stored = StoredEdition(manifest, cutoff(ident) + timedelta(minutes=1))
                self.assertEqual(validate_edition(stored, "staging", ident,
                    manifest["previous_edition_id"], manifest["bootstrap"]), manifest)
        for case in fixture["invalid_cases"]:
            with self.subTest(invalid=case["case"]):
                manifest = fixture["manifests"][case["base"]]
                modified = deepcopy(manifest)
                modified.update(case.get("patch", {}))
                if "replace_members" in case:
                    modified["members"] = case["replace_members"]
                ident = case.get("request_edition", manifest["edition_id"])
                stored = StoredEdition(modified, cutoff(ident) + timedelta(minutes=1))
                with self.assertRaises(EditionError):
                    validate_edition(stored, "staging", ident, manifest["previous_edition_id"], manifest["bootstrap"])
        for boundary in fixture["time_boundaries"]:
            self.assertEqual(utc_seconds(cutoff(boundary["local_edition"])), boundary["cutoff"])

    def test_post_cutoff_malformed_body_cannot_disrupt_existing_issue(self):
        store = MemoryStore([self.baseline()])
        store.issue("2026-12-31")
        late = history_source(2, ["late"], "2027-01-04T05:10:00Z", "2027-01-04T05:11:00Z")
        store.sources.append(replace(late, archive_bytes=b"tampered"))
        monday = store.issue("2027-01-04")
        self.assertNotIn("late", ids(monday))
        with self.assertRaises(EditionError):
            store.issue("2027-01-07")
        self.assertEqual(store.issue("2027-01-04"), monday)

    def test_atomic_conflicting_document_fails_closed(self):
        class ConflictStore(MemoryStore):
            def create_once(self, target, edition_id, document, *, not_before, expires_before):
                stored = super().create_once(target, edition_id, document,
                                             not_before=not_before, expires_before=expires_before)
                stored.document["source_code_commit"] = "d" * 40
                return stored
        with self.assertRaises(EditionError):
            ConflictStore([self.baseline()]).issue("2026-12-31")

    def test_runnable_synthetic_roundtrip(self):
        from src.event_editions_demo import run_demo
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / "synthetic"
            result = run_demo(folder)
            self.assertEqual(set(ids(result["bootstrap"])), {"legacy"})
            self.assertEqual(set(ids(result["monday"])), {"legacy", "early"})
            self.assertEqual(set(ids(result["thursday"])), {"legacy", "early", "after", "late"})
            self.assertEqual(ids(result["thursday"])["late"]["evidence_available_at"], "2027-01-05T16:00:00Z")
            self.assertEqual(ids(result["thursday"])["late"]["first_admitted_edition"], "2027-01-07")
            self.assertEqual(json.loads((folder / "public" / "staging" / "event-editions" / "v1" / "2027-01-07.json")
                                        .read_text()), result["thursday"])
            with self.assertRaises(FileExistsError):
                run_demo(folder)

    def test_id_and_response_bounds(self):
        self.assertTrue(valid_id("club:foo/bar.2027_01"))
        self.assertTrue(valid_id("文" * 85))
        self.assertFalse(valid_id("文" * 86))
        for invalid in ("", " leading", "trailing ", "\ufeffid", "bad\x00", "bad\u0085", "x" * 257):
            self.assertFalse(valid_id(invalid))
        store = MemoryStore([self.baseline()])
        manifest = store.issue("2026-12-31")
        manifest["members"] = [
            {"opportunity_id": f"id-{i:05}-" + "x" * 240,
             "first_admitted_edition": None, "first_published_at": None, "evidence_available_at": None}
            for i in range(5000)
        ]
        with self.assertRaises(EditionError):
            validate_edition(StoredEdition(manifest, cutoff("2026-12-31") + timedelta(minutes=1)),
                             "staging", "2026-12-31", None, True)

if __name__ == "__main__":
    unittest.main()
