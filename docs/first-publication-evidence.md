# First public appearance evidence (candidate integration)

No production operation was run by this development task.

`first_published_at` is an optional nullable UTC ISO timestamp. A non-null
value means the first **confirmed production observation since continuous
tracking began**, not exact publication instant, approval time, capture time,
activity start, workflow start, or the current package generation time. A
legacy datum or discontinuous release chain stays null. The initial live
baseline is deliberately unknown; absence from it does not prove that an ID
never appeared historically. Recover older history only from verified archived
production evidence; never infer it from an Instagram post.

1. With separate production approval, after the data-only protected production
   PR merge is actually serving its exact pin, use already-authorized
   read-only website and R2 access:
   `python -m src.observe_publication NEW_PRIVATE_LEDGER.json --previous PREVIOUS_PRIVATE_LEDGER.json`.
   Omit previous **only** for initial baseline. It requires the approved handoff
   record, matching production merge/head and live receipt, immutable ZIP,
   exact archive/bundle/inventory digests; a second receipt check rules out
   concurrent deployment. Failed/unmerged/staging-only releases cannot produce
   proof. It creates a new local document; never updates an existing one or
   uploads anything. Archive it privately, append only, retain all IDs and
   evidence indefinitely. A skipped handoff makes newly seen dates unknown.
2. Supply the newly verified private document to the next existing market or
   Instagram candidate builder via `--publication-ledger`. The ledger must
   bind the actual candidate baseline pin and preserve established evidence.
   Existing confirmed evidence is carried through subsequent packages,
   including withdrawal and return by the same ID. Candidate-only activities
   receive null until confirmed production, so the next approved package may
   be required before a student sees a fixed-period inclusion. This is an
   inherent limitation of immutable signed packages; exact immediate launch
   would require a separate verified activation receipt, not a guessed date.
3. Normal review, approve and publish gates remain. The new prepared release
   requires an explicit separately approved exact contract commit containing
   the additive schema, via `--publication-contract-commit`. Never set this
   on a previously approved archive, never alter old pins. The publishing
   workflow must be wired by release owner to pass the approved contract
   commit only when an already-reviewed package has this evidence. Do not
   enable automatically from this proposed patch. The legacy publishing
   command accepts ordinary old packages unchanged and fails closed for the
   new field without an explicit contract pin.

Ledger provenance and review authorization are integrity evidence, not a
cryptographic third-party clock. Only trusted release operators may produce
or select ledger inputs. No user account data, mail, SQL, or collection.
Tests use synthetic archives and receipts only.
## Optional persistence and activation (not configured)

A dedicated write-once role can explicitly invoke the same observer with
`--persist`, or the release owner can schedule the exported
`persist_observation(store, website)` after protected production deployment.
It uses the existing Store's conditional creation at
`first-publication/v1/<archiveSha256>.json`; it loads the exact predecessor
archive's ledger from the immutable handoff. A missing predecessor fails
closed unless the release owner explicitly initializes an unknown baseline
with `--bootstrap`. Read-only continuation credentials cannot write this
prefix: configure separate narrow authorization only after review. Existing
continuation has NOT been changed to automatically invoke it; operator must
enable and select observed ledger, then pass it to the next review build.
No live persistence or scheduled execution was tested.
