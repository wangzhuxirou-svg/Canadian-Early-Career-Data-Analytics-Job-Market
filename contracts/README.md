# Shared data contract

This directory is the v1 interface between the Python data pipeline and the
website. The schemas describe exchanged data, not a claim that the existing
pipeline already produces it. Fixtures are synthetic and must never be shown as
real market or club data.

## Version and validation

- Production contract version: `2.0.0` (JSON Schema Draft 2020-12). Load the
  shared `schemas/` closure, replacing matching schema files with the
  `*.schema.json` overlays under `production/2.0.0/`. Overlays retain the
  schema IDs so package references resolve to the chosen version.
- A production organizer can use an official HTTPS profile and a null
  Instagram username. `production/2.0.0/official_organizer.json` is a synthetic
  example. Official event sources use a stable occurrence identifier in the
  existing `source_post_id` and `source_post_ids` fields. The provenance
  identifies `official` sources separately from Instagram.
- The original `1.0.0` contract remains available at `b828553f91cf6cd6ae5b0766e7fbf4c6b1822535`.
  The default `schemas/manifest.schema.json` and `fixtures/` retain the merged
  D7 `1.1.0` integration format. D7 made `organizers` and four opportunity
  fields required, and the v1.0 schemas reject extra fields. These are breaking
  changes under the frozen two-person plan. Use separate versioned readers and
  keep existing canonical IDs and statistics. A version label alone cannot
  convert an older package to production.
- Breaking field, meaning, or enum changes require a new major version and
  coordinated changes on both sides. New optional fields may use a minor
  version; corrections that do not change accepted data may use a patch version.
- `manifest.schema_version` identifies this contract. `dataset_version`
  identifies a built data package.
- The package `run_status` may be `complete`, `partial`, or `failed`; failed
  runs are diagnostic only and must not be published.
- Validate the bundle shape with `bundle.schema.json`; implementations must
  additionally check cross-file references, uniqueness, time ordering,
  `sample_count`, and the contents of skill arrays. JSON Schema alone cannot
  validate those relationships.
- `market-statistics.schema.json` describes the shared result shape for
  reference counts; its inputs are `market-job` records and its algorithm is
  specified by `rules/market-statistics.json`. The executable Python reference
  is `src.market_export.calculate_market_statistics`.
- `src.market_export.export_market_bundle` creates and validates the package
  envelope plus standalone JSON files. The reproducible offline workflow and
  historical-data limitations are documented in `docs/data_market_package.md`.
- Datetimes in the public contract are UTC ISO 8601 strings ending in `Z`.
  Date-only values use `YYYY-MM-DD`; never manufacture a time for them. Preserve
  the source timezone and original date text when available.

## Role and classification decisions

The only counted primary roles are `data_analyst`, `business_analyst`,
`bi_analyst`, `data_scientist`, `data_engineer`, `product_analyst`,
`operations_analyst`, `financial_risk_analyst`, `software_developer`, `web_developer`,
`actuarial_analyst`, `statistical_analyst`, `cybersecurity_analyst` and `it_support`.
Financial and risk
subcategories are `financial_analysis` and `risk_analysis` on
`financial_risk_analyst`;
they are not additional primary roles. A job must have at most one `role_id`.

The query matrix `jsearch-role-career-matrix-v1` covers the first eight roles.
`jsearch-role-career-matrix-v2` covers eleven: it adds the last six and drops `bi_analyst`,
`product_analyst` and `operations_analyst`, whose published postings remain valid. A release
contains the last six only when the production website's schema accepts them, and its pin
then names the contract commit `NEW_ROLE_CONTRACT`. Postings that were stored earlier for
these roles join `historical_job_ids`, because an earlier round collected them.

Use `role_id: null` and `role_classification_status: "needs_review"` for
cross-class, unclear, or seniority-conflicted jobs. Keep the legacy classifier
outcome in `role_classification_label` (`hybrid`, `adjacent_hybrid`, `other`,
or `outside_scope`) when applicable; these labels are not counted as primary
roles. `outside_scope` is excluded, not a further role. Career levels are
`internship`, `new_grad`, and `entry_level`; `unknown` and `potential_senior`
are review states, not counted levels.

## Public package contents

`bundle.schema.json` is a validation envelope for the files emitted separately
by the publisher: manifest, market jobs, skills, organizers, courses, resources,
and approved opportunities. Opportunities reference organizers by
`organizer_id`; include the corresponding organizer records in the same bundle
so clients can resolve display names and profile links. Do not put user
records, credentials, API keys, Instagram session state, raw descriptions,
downloaded media, or private review data in that package. Market descriptions
are represented only by `description_status` and `description_analyzable`.

## Formal D7 package handoff

A 2.0.0 candidate adds `release_evidence.json`, validated against
`schemas/release-evidence.schema.json`. Its market evidence describes one
actual run of its named query matrix: every unique role and level
pair, positive request attempts for each completed query, total response
rows, and distinct source job IDs. A successful query with zero returns uses
`checked_no_valid_results`; a successful positive query uses
`verified_publishable` for coverage. Pending or failed queries never count as
complete. The collection window describes the provider request run in UTC,
independently of the job posting window and package build time. The manifest
and evidence use the same collection window and query version. Human
classification and permission are separate requirements.

The source index records course, resource, organizer, and opportunity sources.
`not_checked` has a null check time; `collection_failed` and
`checked_no_valid_results` record a check time and no published IDs.
`verified_publishable` records a check time and relevant published record IDs.
Every public catalog record has at least one corresponding verified source
with a nonempty usage reference. A published opportunity must have a usable
current source and verified organizer. Empty opportunities are valid when
the source coverage and actual outcomes are recorded. Evidence references
identify review or usage-permission records accessible to the release owners.

A published 2.0.0 package adds `release_attestation.json`, validated against
`schemas/release-attestation.schema.json`. Confirmations bind to the exact
candidate, including its source and permission evidence. Compute
`candidate_sha256` from the verified SHA-256 entries for all candidate files,
each rendered `<lowercase hex><two spaces><filename><LF>` in ascending ASCII
filename order. Hash these ASCII bytes with SHA-256. Exclude the publication
attestation entry. The checksum ledger itself has no self-entry. This digest
is unchanged by copying a candidate into a published package or by Windows
line endings in the ledger. The unsigned template contains a blank digest
to avoid a circular checksum.

Verify the candidate digest against the protected approval record referenced
by `approval_ref` and pin the version and digest in the website release
change. An unsigned template, a synthetic fixture, or a reference to an
unavailable permission or approval record cannot authorize release. Keep the
full candidate and approval materials in the controlled handoff. Serving the
site only requires the public, description-free payload.

The `opportunity` schema retains the original singular `source_post_id` and
`date_precision` fields for compatibility, while adding `source_post_ids`,
per-date fields and precision, registration and source update fields, revision,
and pending-change state. For a `date` precision, populate the corresponding
`*_date` and leave `*_at` null. For `datetime`, provide both the local calendar
date and the exact UTC instant. For `unknown`, both are null. `timezone` is the
source/event IANA timezone when known.

Opportunity responsibilities and time commitment are nullable strings.
Compensation uses `paid`, `unpaid`, or `not_stated`; CCR uses `yes`, `no`, or
`not_stated`. Use `not_stated` only when the source does not specify a value.

The legacy `date_precision` is retained for compatibility; filtering and
calendar export must use `start_precision`, `end_precision`, and
`deadline_precision`. Only a fully reviewed opportunity with a confirmed
datetime may be exported to ICS.

## Personal skills and recommendations

`user-record.schema.json` describes private user data for interface agreement;
it is never part of a public bundle. Course and experience matches are
candidates, not confirmed profile skills. A user-confirmed skill records its
source and confirmation time. `experience-skill-extraction.schema.json`
requires evidence and distinguishes affirmed, negated, planned, and ambiguous
mentions. Even an affirmed extraction requires explicit user confirmation.
`contracts/rules/experience-skill-extraction.json` is separate from future
job-description skill extraction rules.

Recommendation order and unknown eligibility/date behavior are recorded in
`contracts/rules/recommendation.json`. Multi-select filters use OR within a
dimension and AND across dimensions. Skill mention rate is unique postings
mentioning a skill divided by postings with analyzable descriptions in the
same filtered sample; report total and analyzable counts, and return null for
a zero denominator.

The market-statistics reference first includes only classified primary roles
and classified core career levels. Role, career-level, and market-area filters
use OR within each selected dimension and AND across dimensions. Posting-date
bounds are inclusive; records with unknown posting dates are excluded when a
date bound is active. An empty selector means no filter. `job_count` includes
eligible rows even when their descriptions are missing; those rows do not
contribute to `analyzable_description_count` or skill mention counts. Skill
IDs select which rates to report, not which jobs enter the sample. Duplicate
skill IDs within one posting, including across technical and soft arrays, count
as one mention. If no skill IDs are supplied, report every skill ID in the
filtered sample; an explicit list reports only those skills. The Python
`to_market_job` adapter maps cleaned/featured JSearch rows to contract field
names and omits raw descriptions. `market_statistics_cases.json` provides fixed
expected outputs for an empty sample, missing descriptions, duplicate skill
mentions, and combined filters.

`rules/course-skill-mapping.json` defines conservative course-to-skill
candidates. They need an official course source, or student work from the last
two years backed by at least two independent sources, one of which may be
official. Tools that vary by instructor or student choice, and older sources,
give no candidate. Records preserve the supporting text and name its source, and remain subject to review; course titles alone do not establish
skills, completion, or proficiency. Its synthetic examples are in
`course-skill-mapping-cases.json`. Personal experience extraction remains a
separate contract and rule set: the fixed
`valid_experience_skill_candidates.json` example distinguishes affirmed,
negated, planned, and third-person/ambiguous mentions. Course and experience
candidates never automatically confirm a user's skill.

Contract 1.1.0 adds the optional nullable `resource.mapping_evidence` field.
Existing resource records without it remain valid. D5-maintained resource
records with non-empty `skill_ids` must provide non-empty evidence from the
official source; when there is no supported mapping, keep `skill_ids` empty.
`source_url` records the source and `verified_at` records the actual date/time
of verification. Course records continue to use `evidence_text` for mapping
evidence and `prerequisite_note` for source wording; prerequisite text does
not imply an automated eligibility decision.

## Role and opportunity enums

Opportunity `activity_type_ids`: `workshop`, `competition`, `talk`,
`networking`, `social`, `recruitment`, `volunteering`, `research`, `other`.
`topic_ids`: `data_ai`, `software`, `finance`, `business`, `arts_culture`,
`community`, `other`. These are multi-value arrays. `skill_ids` reuse skill IDs
from the shared skill catalog; do not make duplicate opportunity-only labels.
Unknown values are explicit (`unknown`) or null according to the schema.

Only opportunities with `review_status: "approved"` are publishable. A pending
change to a previously approved opportunity must keep `change_pending: true`
until review and must not be used to export calendar reminders.

## Files

- `schemas/`: JSON Schemas for package data and the Instagram ingestion/review
  handoff.
- `fixtures/`: synthetic valid, empty, invalid, and ingestion examples.
- `rules/`: versioned market-statistics, course mapping, personal-experience,
  and recommendation rules. Job-description extraction and personal
  experience extraction remain separate rule sets.
