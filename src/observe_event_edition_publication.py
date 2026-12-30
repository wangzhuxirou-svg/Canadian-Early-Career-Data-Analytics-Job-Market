"""Read-only verification of an actual target's approved activity release.

Development tests inject synthetic Website/Store objects. This optional CLI
is not scheduled/configured and must only be invoked by an authorized release
operator with the existing read-only release credentials. It never creates a
GitHub PR, writes R2, deploys, or makes an edition public.
"""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.event_editions import TARGETS, approved_ids, require, utc_seconds, validate_pin
from src.release_handoff import (
    COMMIT, Store, Website, checked, intent_key, validate_intent,
)


@dataclass(frozen=True)
class LiveObservation:
    target: str
    pin: dict
    receipt: dict
    code_commit: str
    observed_at: datetime
    archive_bytes: bytes
    reviewed_ids: frozenset[str]

    def proof(self):
        """Body evidence only. Storage availability must be independently added."""
        return {"schema_version": 1, "target": self.target, "source_pin": self.pin,
                "source_code_commit": self.code_commit, "receipt": self.receipt,
                "observed_at": utc_seconds(self.observed_at),
                "reviewed_opportunity_ids": sorted(self.reviewed_ids)}


def observe_live(store, website, target, *, clock=lambda: datetime.now(timezone.utc)):
    """Read a real target and prove it serves the approved immutable archive.

    Existing release_handoff.Website.pr verifies the data-only PR's marker,
    exact pin, changed file, repo and target. Its protected merge must be
    an ancestor of the currently served head, allowing later code-only
    deploys that retain the approved pin. No claim of proof for a live pin
    with a missing handoff, an unrelated merge or a mismatched receipt.
    """
    require(target in TARGETS, "Unknown observation target")
    head = checked(website.head(target), COMMIT, "target website head")
    pin = website.pin(head)
    source_pin = validate_pin(pin)
    intent = store.document(intent_key(pin["datasetVersion"]))
    require(intent is not None, "No immutable approved handoff for current release")
    validate_intent(intent, pin["datasetVersion"])
    require(intent["pin"] == pin, "Target pin differs from approved handoff")
    pr = website.pr(target, intent)
    require(pr is not None and bool(pr.get("merged_at")), "Approved target PR has not merged")
    merged = checked(pr.get("merge_commit_sha"), COMMIT, "target data PR merge")
    require(website.pin(merged) == pin, "Approved target merge changed the pinned archive")
    if merged != head:
        comparison = website.api(f"compare/{merged}...{head}?per_page=1")
        require(comparison.get("status") == "ahead"
                and comparison.get("merge_base_commit", {}).get("sha") == merged,
                "Current target head is not descended from approved data PR")
    receipt = website.deployment(target)
    archive = store.read(intent["signedObject"])
    require(archive is not None, "Approved target archive unavailable")
    ids = approved_ids(source_pin, receipt, archive, target, head)
    # A moved branch or live receipt during capture invalidates observation.
    require(website.head(target) == head and website.deployment(target) == receipt,
            "Target moved while observing publication")
    observed_at = clock()
    utc_seconds(observed_at)
    return LiveObservation(target, source_pin, receipt, head, observed_at, archive, ids)


def save_local_proof(observation, output_dir):
    """Write an explicit new local proof, without a claimed persisted timestamp."""
    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=False)
    with (output_dir / "proof.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(observation.proof(), stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    with (output_dir / "approved.zip").open("xb") as stream:
        stream.write(observation.archive_bytes)
    # Do not include an availability field: only independent trusted object
    # creation metadata, returned by the future storage service, can set it.
    return output_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="New local proof directory; no remote writes")
    parser.add_argument("--authorized-read-only", action="store_true",
                        help="Explicit acknowledgement of release-owner read-only authorization")
    args = parser.parse_args()
    if not args.authorized_read_only:
        parser.error("A real observation requires explicit release-owner read-only authorization")
    if args.output_dir.exists():
        parser.error("Local output directory already exists")
    with TemporaryDirectory() as temporary:
        workspace = Path(temporary)
        observation = observe_live(Store(workspace), Website(workspace), args.target)
    save_local_proof(observation, args.output_dir)
    print(f"Verified {observation.target}: {len(observation.reviewed_ids)} reviewed event IDs; no remote write")


if __name__ == "__main__":
    main()
