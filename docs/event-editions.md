# Fixed activity editions: data-side contract (local candidate only)

This branch is a local, pure implementation of the weekly snapshot generator.
It does not configure, enable or call any external service, release process,
database, cron, account, secrets, or public endpoint. The current production
and staging release process remains unchanged.

## Boundary and publication evidence

Every Monday and Thursday at **00:00 America/Toronto** (UTC 04:00 or 05:00
depending on daylight saving time), use the latest **actually served** approved
release on the correct target for which immutable evidence was available
strictly before that issue cutoff. The observer must bind:

- approved immutable data handoff and protected PR merge for the named target,
  not an approval date, collection date, or merely a GitHub merge;
- an actual fresh deployment receipt on the exact target, its code commit,
  dataset/contract/bundle/inventory pin and the approved ZIP digest;
- the ZIP's bundle and checksum inventory, and the approved event IDs and
  human-reviewed eligibility revision recorded in dataset_provenance.json.

The first public date is the first confirmed actual public observation since
tracking, not an invented exact deployment instant. The separately recorded
availability date is derived from **trusted independent storage service
creation metadata**, never a claimed field in the evidence JSON. Convert any
fractional instant to a conservative whole-second upper bound (round up).
An observation with second-rounded/floored metadata requires the adapter to
derive a conservative upper bound before constructing StoredPublication.
Exactly-at-cutoff or ambiguous evidence is excluded until the next issue.
If multiple eligible receipts have an ambiguous latest time with different
pins, fail closed rather than selecting an arbitrary snapshot. A code-only
redeploy with the same data pin is a later live observation, not a reset
of an existing event's first publication/admission.

Upstream #68 currently writes a field named first_published_at in the
dataset_provenance.json record at **approval time**, and #69 preserves it
through event cleanup. Those historical fields are retained unchanged for
compatibility, but this generator never reads or treats them as public
publication proof. It also ignores #66's later-package backfilled
first_published_at field. The issue is independent of the immutable data ZIP;
there is no self-referential change to a signed package and no new contract
pin needed for this manifest file.

The optional read-only observer is implemented in
src/observe_event_edition_publication.py and reuses src/release_handoff.py.
Its verification requires the approved target data-only PR, exact current
pin, PR merge ancestry when a later code-only deploy retains the same pin,
actual target deployment receipt, approved ZIP and repeated head/receipt
checks. With separate release-owner read-only authorization, an operator
could invoke `python -m src.observe_event_edition_publication --target staging
--output-dir NEW_PRIVATE_LOCAL_DIRECTORY --authorized-read-only` to write a
new local proof and approved ZIP. This command has NOT been executed on any
hosted service, and outputs no self-declared availability field. A future
trusted storage adapter must save the proof immutably and use independent
service-returned creation metadata for availability. It must NOT assume
staging means production or require an exact old data-only PR merge to
remain the current website head forever. Store access uncertainty is an
error, not an empty history. All reviewed releases and prior admission
records must remain available. If the currently served pin has no authenticated
handoff proof, the observer fails closed; an operator must establish a verified
legacy bootstrap separately. No static archive timestamp can substitute.

## Shared immutable document and API

A separate per-target object, private storage key
event-editions/v1/{target}/{edition_id}.json, is exposed by the future
same-origin, target-bound endpoint /event-editions/v1/{edition_id}.json:

    {
      "schema_version": 1,
      "target": "staging",
      "edition_id": "2027-01-04",
      "cutoff_at": "2027-01-04T05:00:00Z",
      "previous_edition_id": "2026-12-31",
      "bootstrap": false,
      "source_pin": {
        "datasetVersion": "...",
        "contractCommit": "...",
        "archiveSha256": "...",
        "bundleSha256": "...",
        "inventorySha256": "..."
      },
      "source_code_commit": "...",
      "members": [{
        "opportunity_id": "...",
        "first_admitted_edition": "2027-01-04",
        "first_published_at": "2027-01-01T16:00:00Z",
        "evidence_available_at": "2027-01-04T04:59:59Z"
      }]
    }

Only approved event IDs are included. First-admitted is the issue where
that ID was first eligible, not the period when collection occurred.
Explicit initial bootstrap treats known historical IDs conservatively,
all three fields null; they never trigger a new issue alert. Full history is
read from the configured bootstrap date, retaining previously admitted IDs
and legacy IDs even when withdrawn, absent in an issue, or reappearing.
Stable opportunity IDs are the identity boundary. If future data cleanup
rekeys a real event, a separately verified alias migration is needed before
retiring the old ID; metadata from approval time is not an alias proof.

The trusted store adapter must implement a complete immutable evidence
listing, target-isolated get_edition, and atomic create_once with a
server-enforced time window: [cutoff, cutoff + 5 minutes). Return the
authoritative immutable object and creation metadata. A missed seal cannot
be created retroactively: the next valid issue considers pending events.
Do not truncate historical IDs; explicit bounds fail closed and require
a migration. A seal may be retried by reading the same stored document,
but never overwritten. An R2 conditional insert alone does not establish
server-side window enforcement. The endpoint must additionally verify the
target and authoritative creation timestamp, reject absent/malformed/late
objects, use no stale fallback, and expose only the public member document.
The restricted private proof must not be exposed. The implementation here
defines the adapter boundary and test fake; it does **not** assert that
unconfigured R2 or any particular service provides the required semantics.

The website intersects immutable IDs with today's human-reviewed live
event feed. Canceled/changed/expired entries reflect the live feed
immediately. The site never adds a new ID to an existing seal. Tagged
readers see every match including overlap with Recent Practice; untagged
readers choose the issue's new entries first, then deterministic reserves
up to ten groups excluding the actual Recently displayed source series.
Only the IDs first admitted this issue are login-popup candidates. The
source pin is historical and need not equal the current site pin. If the
current issue is unavailable, don't synthesize a real-time "weekly"
list; live Practice Opportunities remains available.

## Activation gate (not performed)

1. Data owner approves exact target-specific observer, trust/time evidence,
   immutable storage, retention and least-privilege write/read scope.
2. Verify the actual signed release target receipt (no fabricated time),
   immutable source proof, initial baseline and trusted object creation
   time. Separately verify endpoint returns the matching immutable hash,
   target, storage time, and no fallback.
3. Owner configures schedule and atomic bounded writer, tests staging
   bootstrap, Monday/Thursday boundaries across DST, late/missing evidence,
   same-post sessions, canceled/rescheduled events, withdrawal/reappearance,
   and one-time account popup plus temporary filter persistence.
4. Only after independent review and explicit owner approval consider
   actual publication. No production activation, account or SQL migration
   is authorized by this local code.

## Local tests

Run python -B -m unittest discover -s tests -p test_event_editions.py -v.
Synthetic archive, receipt, independent metadata and conditional-store
fixtures cover late evidence, approval-time mismatch, skipped seal,
withdrawal/reappearance, same-second cutoff, DST, code-only redeploy,
incorrect target/digest/review, non-event rejection, invalid history, and
bootstrap no popup. Full upstream regression can also be run using
the existing isolated Python environment, without accessing live data.


For an independently timed synthetic observer → store → seal → public-file
roundtrip, run `python -B -m src.event_editions_demo --output-dir NEW_LOCAL_DIRECTORY`.
It is a single-process illustration, **not** distributed production storage;
its generated JSON/ZIP fixtures and metadata are synthetic. The demo shows
bootstrap (no new notices), Monday (only early), Thursday (after and late),
and reads back the exact sealed response. It refuses to overwrite its directory.

An actual trusted adapter must also retain verified handoff continuity and
record gaps; a complete object listing alone does not prove no live release
was missed. Do not infer first dates for legacy or unobserved records from
approval fields; a newly admitted event's date is the first confirmed observed
release, not a claim of the precise first-ever online instant. If the adapter
cannot authenticate observed release evidence or determine whether its own
history read is complete, fail closed rather than silently omit prior IDs.

Public limits are aligned with the website: nonempty stable IDs at most 256 UTF-8 bytes, exact trimmed form, no C0/C1 controls, at most 20,000 members and a 1 MiB UTF-8 response envelope. Oversized documents fail closed before creation.



### Local candidate verification (2026-12-30)

Final offline pytest regression: 692 passed, 2 skipped, 33 subtests passed. Focused unit suite: 17 generator/contract cases plus 5 observer cases. Synthetic demo: bootstrap 1 member / no new; Monday 2 members / early; Thursday 4 members / after and late. Shared fixture SHA-256: 93e56c9b696da3ace43c0046c1515667076fb80ed2843005b3f995c4aa43aef3. No hosted observer, remote write, deployment, or SQL was run.
