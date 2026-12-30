"""Record a real production observation to a new local evidence document.

This command is read-only towards GitHub, Cloudflare and R2. Run only in an
authorized context with the existing read-only credentials. It never opens
PRs or publishes, and it fails closed unless the approved handoff is live.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from src.release_handoff import Store, Website, intent_key, validate_intent, Blocked, checked, SHA256
from src.first_publication_evidence import observe


def observe_current(store, website, ledger, now=None):
    head = website.head("production")
    pin = website.pin(head)
    intent = store.document(intent_key(pin["datasetVersion"]))
    if intent is None:
        raise Blocked("No immutable handoff provenance for the live release")
    validate_intent(intent, pin["datasetVersion"])
    if intent["pin"] != pin:
        raise Blocked("Live pin differs from the approved handoff")
    pr = website.pr("production", intent)
    if not pr or not pr.get("merged_at") or pr.get("merge_commit_sha") != head:
        raise Blocked("Production head is not the approved handoff merge")
    receipt = website.deployment("production")
    archive = store.read(intent["signedObject"])
    if archive is None:
        raise Blocked("Approved archive is unavailable")
    # Recheck after obtaining receipt + archive to prevent handoff races.
    if website.head("production") != head or website.deployment("production") != receipt:
        raise Blocked("Production moved during evidence collection")
    observed = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return observe(ledger, pin=pin, receipt=receipt, archive_bytes=archive, merged_commit=head,
                   previous_archive_sha=intent["productionBase"]["pin"]["archiveSha256"], observed_at=observed)



def evidence_key(archive_sha):
    return "first-publication/v1/" + checked(archive_sha, SHA256, "publication archive") + ".json"


def persist_observation(store, website, *, bootstrap=False):
    """Opt-in continuation hook for a dedicated authorized write-once role.

    Does not run from the legacy release continuation. Reuses the predecessor
    immutable production ledger; no automatic reset if missing. Initial
    deployment operator may explicitly bootstrap an unknown baseline.
    """
    head = website.head("production")
    pin = website.pin(head)
    intent = store.document(intent_key(pin["datasetVersion"]))
    if intent is None:
        raise Blocked("No approved immutable production handoff")
    validate_intent(intent, pin["datasetVersion"])
    if intent["pin"] != pin:
        raise Blocked("Production differs from the handoff")
    key = evidence_key(pin["archiveSha256"])
    prior_key = evidence_key(intent["productionBase"]["pin"]["archiveSha256"])
    old = store.document(key)
    previous = store.document(prior_key)
    if old is not None:
        if old.get("last", {}).get("archiveSha256") != pin["archiveSha256"]:
            raise Blocked("Existing publication ledger conflicts with live archive")
        return old
    if previous is None and not bootstrap:
        raise Blocked("Predecessor evidence missing; explicit unknown baseline or recovery required")
    if previous is not None and previous.get("last", {}).get("archiveSha256") != intent["productionBase"]["pin"]["archiveSha256"]:
        raise Blocked("Previous publication ledger conflicts with the handoff predecessor")
    result = observe_current(store, website, previous)
    if result["last"]["archiveSha256"] != pin["archiveSha256"]:
        raise Blocked("Production changed during publication observation")
    store.save_once(key, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New immutable, private ledger JSON")
    parser.add_argument("--previous", type=Path, help="Earlier verified ledger; omit ONLY for initial unknown baseline")
    parser.add_argument("--persist", action="store_true", help="Explicit opt-in: dedicated private write-once evidence role only")
    parser.add_argument("--bootstrap", action="store_true", help="Initialize unknown baseline for --persist when no predecessor ledger")
    args = parser.parse_args()
    if args.persist and args.previous or args.bootstrap and not args.persist:
        parser.error("Use --previous for local observations; --bootstrap only with --persist")
    previous = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous else None
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        result = persist_observation(Store(root), Website(root), bootstrap=args.bootstrap) if args.persist else observe_current(Store(root), Website(root), previous)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()