"""Offline handoff tests. No subprocess can contact GitHub, R2 or JSearch."""

import hashlib
import json
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from unittest.mock import patch

from src import release_handoff as handoff


BATCH = "2.0.20261207143700"
PRODUCTION = "1" * 40
STAGING_OLD = "2" * 40
STAGING_MERGE = "3" * 40
ARCHIVE = b"offline signed archive fixture"
RUN = "https://github.com/example/data/actions/runs/123"
STAGING_PR = 91001
PRODUCTION_PR = 91002
BASE_PIN = {
    "datasetVersion": "2.0.2026113001",
    "contractCommit": "a" * 40,
    "archiveSha256": "1" * 64,
    "bundleSha256": "2" * 64,
    "inventorySha256": "3" * 64,
    "approvalRef": "Previous approved batch",
}
PIN = {
    **BASE_PIN,
    "datasetVersion": BATCH,
    "archiveSha256": hashlib.sha256(ARCHIVE).hexdigest(),
    "bundleSha256": "4" * 64,
    "inventorySha256": "5" * 64,
    "approvalRef": RUN,
}
INTENT = handoff.make_intent(PIN, {"commit": PRODUCTION, "pin": BASE_PIN}, "6" * 64, RUN)


class OfflineStore(handoff.Store):
    def __init__(self, temporary):
        self.temporary = temporary
        self.objects = {INTENT["signedObject"]: ARCHIVE}

    def aws(self, operation, *args, missing=None):
        if operation == "list-objects-v2":
            return json.dumps({"Contents": [{"Key": key} for key in self.objects]}).encode()
        _, key, *fields = args
        if operation == "get-object":
            if key not in self.objects:
                return None
            Path(fields[0]).write_bytes(self.objects[key])
        elif operation == "put-object":
            body, path, condition, value = fields
            assert (body, condition, value) == ("--body", "--if-none-match", "*")
            if key in self.objects:
                return None
            self.objects[key] = Path(path).read_bytes()
        else:
            raise AssertionError(operation)
        return b"{}"


class OfflineWebsite(handoff.Website):
    def __init__(self, temporary):
        super().__init__(temporary)
        self.prs = {}
        self.heads = {"production": PRODUCTION, "staging": STAGING_OLD}
        self.commits = {PRODUCTION: BASE_PIN, STAGING_OLD: BASE_PIN, STAGING_MERGE: PIN}
        self.online = None
        self.live_production = {field: BASE_PIN[field] for field in handoff.RECEIPT_FIELDS}
        self.live_production.update(target="production", codeCommit=PRODUCTION)
        self.extra_files = []
        self.pr_creations = []
        self.lock = Lock()
        self.creation_barrier = None
        self.before_draft = None

    def api(self, path, *, missing=False):
        if path.startswith("pulls?"):
            target = "production" if "automation/data-production-" in path else "staging"
            return [self.prs[target].copy()] if target in self.prs else []
        if path.startswith("pulls/"):
            return [{"filename": filename} for filename in [handoff.PIN_PATH, *self.extra_files]]
        raise AssertionError(path)

    def head(self, target):
        return self.heads[target]

    def pin(self, commit):
        return self.commits[commit]

    def ensure_branch(self, branch, target, pin):
        assert branch == handoff.branch_name(target, BATCH)
        assert pin == PIN

    def deployment(self, target):
        online = self.live_production if target == "production" else self.online
        if online is None:
            raise handoff.Unavailable("Simulated temporary deployment outage")
        return online

    def is_older_deployment(self, deployed, merged):
        return (deployed, merged) == (STAGING_OLD, STAGING_MERGE)

    def ready(self, pr):
        assert pr["number"] == PRODUCTION_PR
        self.prs["production"]["draft"] = False

    def merge_staging(self, date="2026-12-08T14:37:00Z"):
        self.heads["staging"] = STAGING_MERGE
        self.prs["staging"].update(state="closed", merged_at=date, merge_commit_sha=STAGING_MERGE)

    def deploy(self, commit=STAGING_MERGE, **changes):
        self.online = {field: self.commits[commit][field] for field in handoff.RECEIPT_FIELDS}
        self.online.update(target="staging", codeCommit=commit)
        self.online.update(changes)

    def fake_command(self, args, description, **kwargs):
        if args[:3] != ["gh", "pr", "create"]:
            raise AssertionError(args)
        target = args[args.index("--base") + 1].removeprefix("release/")
        if target == "production" and self.creation_barrier:
            self.creation_barrier.wait(timeout=5)
        with self.lock:
            if target in self.prs:
                raise handoff.Unavailable("Simulated duplicate PR creation")
            self.pr_creations.append(target)
            self.prs[target] = {
                "number": STAGING_PR if target == "staging" else PRODUCTION_PR,
                "base": {"ref": f"release/{target}"},
                "head": {
                    "repo": {"full_name": handoff.WEBSITE},
                    "ref": args[args.index("--head") + 1],
                    "sha": STAGING_MERGE,
                },
                "body": args[args.index("--body") + 1],
                "state": "open",
                "merged_at": None,
                "draft": "--draft" in args,
            }
            if target == "production" and self.before_draft:
                self.before_draft()
        return b"https://github.com/glh5835/UTSC/pull/fixture"


class ReleaseHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.root = Path(temporary)
        self.site = OfflineWebsite(self.root)
        self.store = OfflineStore(self.root)
        self.enterContext(patch.object(handoff, "command", self.site.fake_command))
        self.enterContext(patch.object(subprocess, "run", side_effect=AssertionError("Unexpected subprocess")))

    def save_intent(self):
        self.store.save_once(handoff.intent_key(BATCH), INTENT)

    def start(self):
        (self.root / "release").mkdir()
        (self.root / "release/production-release.json").write_bytes(handoff.encode(PIN))
        (self.root / "current-pin.json").write_bytes(handoff.encode(BASE_PIN))
        (self.root / "production-commit.txt").write_text(PRODUCTION)
        env = {
            "RUNNER_TEMP": str(self.root),
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "example/data",
            "GITHUB_RUN_ID": "123",
            "REVIEWED_SHA": "6" * 64,
            "GITHUB_STEP_SUMMARY": str(self.root / "summary.md"),
        }
        with patch.dict(handoff.os.environ, env), patch("builtins.print"):
            handoff.start(self.store, self.site)

    def resume(self):
        return handoff.resume(self.store, self.site, BATCH)

    def published_staging(self):
        self.save_intent()
        self.resume()
        self.site.merge_staging()
        self.site.deploy()

    def test_start_finishes_with_staging_pr_and_immutable_binding(self):
        self.start()
        self.assertEqual(self.store.document(handoff.intent_key(BATCH)), INTENT)
        self.assertEqual(self.store.document(handoff.receipt_key(BATCH)),
                         {"intentSha256": handoff.digest(INTENT), "pullRequest": STAGING_PR})
        self.assertEqual(self.site.pr_creations, ["staging"])
        self.assertIn(f"https://github.com/glh5835/UTSC/pull/{STAGING_PR}",
                      (self.root / "summary.md").read_text(encoding="utf-8"))

    def test_intent_written_before_pr_crash_recovers_and_waits_for_next_day(self):
        self.save_intent()
        self.assertEqual(self.store.batches(), [BATCH])
        self.assertIn("Pending staging review", self.resume())
        self.site.merge_staging()
        self.assertIn("Pending live staging metadata", self.resume())
        self.site.deploy(STAGING_OLD)
        self.assertIn("Pending staging deployment", self.resume())
        self.site.deploy()
        self.assertIn("Review production PR", self.resume())
        self.assertEqual(self.site.pr_creations, ["staging", "production"])
        self.assertFalse(self.site.prs["production"]["draft"])

    def test_manual_run_waits_for_the_staging_deployment(self):
        self.save_intent()
        self.resume()
        self.site.merge_staging()
        self.site.deploy(STAGING_OLD)
        with patch.object(handoff.time, "sleep", side_effect=lambda _: self.site.deploy()) as sleep:
            outcome = handoff.resume_after_deployment(self.store, self.site, BATCH)
        self.assertIn("Review production PR", outcome)
        sleep.assert_called_once_with(handoff.DEPLOYMENT_CHECK_SECONDS)

    def test_manual_run_does_not_wait_for_a_review(self):
        self.save_intent()
        with patch.object(handoff.time, "sleep") as sleep:
            self.assertIn("Pending staging review", handoff.resume_after_deployment(self.store, self.site, BATCH))
        sleep.assert_not_called()

    def test_staging_pr_created_before_binding_crash_reuses_same_pr(self):
        self.save_intent()
        self.site.ensure_pr("staging", INTENT, lambda: None)
        self.assertIsNone(self.store.document(handoff.receipt_key(BATCH)))
        self.start()
        self.assertIn("Pending staging review", self.resume())
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_binding_conflict_halts(self):
        self.save_intent()
        self.store.save_once(handoff.receipt_key(BATCH), {"intentSha256": handoff.digest(INTENT), "pullRequest": 999})
        with self.assertRaisesRegex(handoff.Blocked, "immutable handoff binding"):
            self.resume()
        self.assertFalse(self.site.pr_creations)

    def test_existing_branch_can_recover_only_when_the_pin_is_its_only_change(self):
        branch = handoff.branch_name("staging", BATCH)
        files = [{"filename": handoff.PIN_PATH}]

        def api(endpoint, **kwargs):
            if endpoint == f"git/ref/heads/{branch}":
                return {"object": {"sha": STAGING_MERGE}}
            if endpoint == f"compare/{STAGING_OLD}...{STAGING_MERGE}?per_page=1":
                return {"files": files}
            raise AssertionError(endpoint)

        with patch.object(self.site, "api", api):
            handoff.Website.ensure_branch(self.site, branch, "staging", PIN)
            files.append({"filename": "other-file"})
            with self.assertRaisesRegex(handoff.Blocked, "unexpected changes"):
                handoff.Website.ensure_branch(self.site, branch, "staging", PIN)

    def test_no_approval_no_pr(self):
        with self.assertRaisesRegex(handoff.Blocked, "No approved handoff"):
            self.resume()
        self.assertFalse(self.site.pr_creations)

    def test_conflicting_record_is_not_overwritten(self):
        self.save_intent()
        self.save_intent()
        with self.assertRaisesRegex(handoff.Blocked, "immutable handoff already exists"):
            self.store.save_once(handoff.intent_key(BATCH), {**INTENT, "sourceRun": RUN + "4"})
        self.assertEqual(self.store.document(handoff.intent_key(BATCH)), INTENT)

    def test_closed_staging_pr_stops_without_reopening(self):
        self.save_intent()
        self.resume()
        self.site.prs["staging"]["state"] = "closed"
        for _ in range(2):
            with self.assertRaisesRegex(handoff.Blocked, "closed without merge"):
                self.resume()
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_receipt_fields_and_signed_archive_are_checked(self):
        self.published_staging()
        for field in ("target", "codeCommit", *handoff.RECEIPT_FIELDS):
            with self.subTest(field=field):
                self.site.deploy(**{field: "f" * 40})
                with self.assertRaises(handoff.Blocked):
                    self.resume()
        self.site.deploy()
        self.store.objects[INTENT["signedObject"]] = b"corrupt ZIP"
        with self.assertRaisesRegex(handoff.Blocked, "SHA-256"):
            self.resume()
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_pr_with_extra_files_stops(self):
        self.published_staging()
        self.site.extra_files = ["other-file"]
        with self.assertRaisesRegex(handoff.Blocked, "conflicts with the approved handoff"):
            self.resume()

    def test_retargeted_staging_pr_stops_instead_of_opening_another(self):
        self.save_intent()
        self.resume()
        self.site.prs["staging"]["base"]["ref"] = "main"
        with self.assertRaisesRegex(handoff.Blocked, "conflicts with the approved handoff"):
            self.resume()
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_production_baseline_change_stops_before_opening_pr(self):
        self.published_staging()
        self.site.heads["production"] = "7" * 40
        with self.assertRaisesRegex(handoff.Blocked, "moved since approval"):
            self.resume()
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_production_rollback_in_cloudflare_stops_even_without_branch_change(self):
        self.published_staging()
        self.site.live_production["codeCommit"] = "7" * 40
        with self.assertRaisesRegex(handoff.Blocked, "Live production differs"):
            self.resume()
        self.assertEqual(self.site.pr_creations, ["staging"])

    def test_production_race_keeps_the_pr_in_draft(self):
        self.published_staging()
        self.site.before_draft = lambda: self.site.heads.update(production="7" * 40)
        with self.assertRaisesRegex(handoff.Blocked, "moved since approval"):
            self.resume()
        self.assertTrue(self.site.prs["production"]["draft"])
        with self.assertRaisesRegex(handoff.Blocked, "moved since approval"):
            self.resume()
        self.assertEqual(self.site.pr_creations, ["staging", "production"])

    def test_concurrent_attempts_and_retries_get_the_same_production_pr(self):
        self.published_staging()
        self.site.creation_barrier = Barrier(2)

        def run():
            with TemporaryDirectory() as temporary:
                store = OfflineStore(Path(temporary))
                store.objects = self.store.objects
                return handoff.resume(store, self.site, BATCH)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: run(), range(2)))
        self.assertTrue(all(f"/pull/{PRODUCTION_PR}" in result for result in results))
        self.assertEqual(self.site.pr_creations, ["staging", "production"])
        self.site.heads["production"] = "7" * 40
        self.assertIn("already exists", self.resume())


if __name__ == "__main__":
    unittest.main()
