# JSearch collection budget, checkpoints, and snapshots

## Request schedule and budget

The configured search matrix has 11 role families × 3 career levels = 33
queries. One weekly run makes 33 initial requests, so five weekly runs use 165.
Each week 22 searches target Toronto and 11 are nationwide; the locations rotate, so
every search is nationwide every third week. The nationwide share keeps remote
postings and postings without a location. Market size, trends and wages come from
official statistics, so the postings only need to show which skills students need.

The configured monthly limit is 200 request attempts, with 20 reserved for
retries. After the 33 searches, a run divides the requests that later Monday
runs will not need and spends its share on Toronto searches missing from that
week, then on other wordings for three roles, then on second pages of
full results for the remaining roles. `bi_analyst`, `product_analyst` and `operations_analyst`
are no longer searched because they found too few student postings; published postings stay,
and one that another search finds is still classified. Rows stored for the six newest roles
before the website accepted them (`data/history/new_roles`) join its first release that does.
In the first live comparison, three
Toronto searches found 9 new publishable postings and three second pages found 1. It uses the lower of the local
ledger and the quota reported by the provider's `/usage` endpoint. A failed
extra search ends the extras and does not invalidate the round.

`/search-v2` ignores page numbers. Later pages require the cursor returned with
the previous page.

The `compare_locations` workflow input measures nationwide, Toronto and Toronto
second-page results with at most 9 requests. It reports counts only.

Override the limits in `.env` or the process environment:

```text
JSEARCH_MONTHLY_REQUEST_BUDGET=200
JSEARCH_RETRY_REQUEST_RESERVE=20
```

The base pool is the monthly budget less the retry reserve. A request attempt
is durably recorded before dispatch. Timeouts, connection failures, HTTP 429,
and HTTP 5xx receive at most two retries per invocation, subject to the
monthly reserve. `Retry-After` is honored when present; otherwise exponential
backoff starts at one second. All backoff delays are capped at 30 seconds.
Connection and read timeouts are independently configurable with
`JSEARCH_CONNECT_TIMEOUT_SECONDS` and `JSEARCH_READ_TIMEOUT_SECONDS`.

The application does not schedule weekly runs. An authorized caller invokes
the normal pipeline once per weekly round. If collection stops, the next call
automatically resumes the incomplete run; `run_pipeline(collection_run_id=...)`
can explicitly select a checkpoint to resume. A successful empty page counts
as a completed query and ends pagination for it.

## Attempts, incomplete runs, and formal outputs

Runtime collection state is local and ignored by Git:

- `data/history/jsearch_requests_YYYY-MM.jsonl`: request attempts, outcomes,
  completed queries, failures, and completed runs.
- `data/history/jsearch_checkpoint_<run-id>.json`: per-query page status and
  resume state.
- `data/history/jsearch_pages/<run-id>/`: durable raw page responses used to
  resume without repeating completed requests.

If a query remains unsuccessful after retries or the budget is exhausted,
collection raises `CollectionRunIncomplete` and leaves the checkpoint for
resumption. The pipeline does not save that partial collection as a raw batch
or replace the processed formal outputs. No real API request was made for this
implementation; timeout, 429, empty-page, budget-exhaustion, and mid-run
failure behavior is exercised with local fakes in the tests.

## Cumulative JSearch history

Completed pipeline batches merge by `(source, source_job_id)`; the first
adapter is JSearch, where `source_job_id` maps to the provider's `job_id`.
Records retain `first_seen_at`, `last_seen_at`, the original
`collected_at_utc`, and deduplicated query/time observations in
`collection_history`. The current cumulative JSONL is
`data/history/market_jobs.jsonl`. Each completed pipeline run also creates a
new immutable snapshot under `data/history/snapshots/<run-id>/`; an existing
snapshot ID is never overwritten.

The key includes `source`, so equal IDs from different sources are not merged.
No cross-source deduplication is implemented. In a release, copies of one JSearch
opening on several job sites become one row when title and employer match, posting
dates are at most 35 days apart, and either the city matches or, if a city is
missing, the descriptions share at least 90% of their words. Under another employer
spelling or title, a description of 100 or more different words must match by 97%.

A description sets the career level only when it describes the job itself and asks
for less than three years of experience. Passing mentions such as "at any stage of
hiring" do not count. Each release candidate applies the current level, role, region,
skill and country rules to published jobs too; `review.json` lists every job they
remove. It also takes the current link of resources that are already published.

A job without a usable source location takes its region from its title or link when they
name exactly one region; employer names such as "Bank of Montreal" do not count.

Changes in query coverage,
budget, or search terms affect observed counts and must not be interpreted by
themselves as market growth.

## Instagram Business Discovery acquisition

Live collection reads Instagram only through Meta Graph API Business Discovery.
The account catalog maps the 65 API-tested usernames in
`resources/instagram_api_accounts.json` to stable organizer IDs. Configure
`UTSC_META_ACCESS_TOKEN` and `UTSC_META_CALLER_IG_ID` in the collector process.
Use `UTSC_META_GRAPH_VERSION` if the app uses a version other than the default
`v27.0`. Keep access tokens in the execution environment's secret store.

```powershell
.\.venv\Scripts\python.exe -m src.opportunities run --offline --dry-run
.\.venv\Scripts\python.exe -m src.opportunities run --accounts ds3_utsc
```

Each account starts with the latest page (12 posts by default). Eligible
first-seen or changed posts fetch media details on demand. API-confirmed
unchanged image posts reuse their local media. Poster images fetched from
Meta CDN go through the existing OCR and review pipeline. A feed window
without a known post or lookback boundary is reported as partial. Posts older
than the lookback are re-read while their activity is still ahead, so a changed
date or closed call is noticed.

Snapshots, API observations, media, OCR results and review state are private
under `data/opportunities/`. Historical snapshots remain readable for audit.

## Local poster OCR

Run OCR after a post snapshot and its downloaded media are available:

```powershell
.\.venv-ocr\Scripts\python.exe -m src.opportunities.ocr --post-id POST_ID
```

OCR uses EasyOCR's English model on CPU. The first run downloads its model into
the Git-ignored `.local/easyocr-models/`; OCR results and their per-image cache
are written under the Git-ignored `data/opportunities/ocr/`. Each cache key
includes the original image hash, EasyOCR version, language list, and
preprocessing configuration. Images are EXIF-oriented and converted to RGB
for recognition; the saved source image is not modified. Empty, corrupt, and
low-confidence results remain distinguishable. Confidence describes OCR
recognition only and does not establish that extracted event details are
correct. Video-only media is not passed to OCR.

On this Windows ARM64 computer, the main `.venv` uses Python 3.14 ARM64 and
could not resolve a compatible PyTorch distribution. OCR is installed in a
separate `.venv-ocr` using the existing Python 3.10.11 x64 interpreter. The main
pipeline environment is retained. To recreate this CPU environment locally:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe" -m venv .venv-ocr
.\.venv-ocr\Scripts\python.exe -m pip install --upgrade pip
.\.venv-ocr\Scripts\python.exe -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple
.\.venv-ocr\Scripts\python.exe -m pip install -r requirements-ocr.txt
```

Verified on 2026-10-28: EasyOCR 1.7.2, PyTorch 2.14.1+cpu, torchvision
0.29.1+cpu and OpenCV 5.0.0 imported successfully in `.venv-ocr`; `pip check`
reported no broken requirements. English detection and recognition models were
downloaded to `.local/easyocr-models/`. CPU inference correctly read a generated
test image as `UTSC Workshop 2026`, and the project's OCR command accepted
`--help`. This smoke test does not measure accuracy on Instagram posters.
Both `.venv-ocr/` and the model directory are Git-ignored.

## Offline opportunity draft extraction

Generate a conservative local draft from the raw caption and successful OCR
results only:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities extract --post-id POST_ID
```

Drafts are private local files under `data/opportunities/drafts/`. Caption and
per-image OCR evidence remain separate; low-confidence OCR is not used to
generate candidate values. The rules preserve explicit date text and labeled
locations, do not infer a registration URL from “link in bio,” and leave
conflicting dates or locations unset. A post without accessible text that
clearly indicates an opportunity does not generate a draft. Generated
opportunities remain `needs_review` and are not publishable.

## Local opportunity review

Export reviewable drafts to an Excel-friendly UTF-8 CSV and a local-only HTML
preview with downloaded images and escaped caption/OCR evidence:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities review export
```

Edit only `review_status`, reviewer metadata, and the `override__*` columns.
Arrays must be entered as JSON (for example `["workshop"]`); use the literal
`null` to explicitly clear a nullable field, and leave an override cell blank
to retain an earlier override for this revision, or the candidate if no override
exists. Formula-like CSV cells are escaped on export. Import
validates the review-patch contract, current draft ID/source/revision, allowed
fields, organizer and skill references, and the required reviewer, UTC review
time, and reason:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities review import `
  --csv data\opportunities\review\review.csv
```

Each import writes a row-level report. Valid rows are saved in private local
`data/opportunities/review_overrides/` ledgers with their complete review
history; a later review merges overrides without discarding earlier decisions.
An approved or rejected record leaves the export queue for its current content
revision. A new draft revision returns it to review. These internal records
are not public package data; publication still requires a separate validated
bundle build.

## Local opportunity check state and schedule

The private SQLite state lives at `data/opportunities/state.sqlite3`. It
records run status, per-account attempts and successful checks, coverage,
current complete post snapshots, content revisions, and post history. Partial
or failed snapshots are retained in history but do not replace the current
complete snapshot. The database uses SQLite WAL mode; keep it on a persistent
local disk and include it in private backups. Do not commit the database or
move it to an unverified shared runner.

Show the next Toronto-time poll targets and current coverage:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities schedule
.\.venv\Scripts\python.exe -m src.opportunities report
```

The default poll targets are 08:00, 12:00, 16:00 and 20:00 `America/Toronto`. IANA
timezone data handles seasonal time changes. Offline planning makes no
network calls or success records.

```powershell
.\.venv\Scripts\python.exe -m src.opportunities run --offline --dry-run --accounts ds3_utsc create_uoft amacss_utsc
```

The collector processes accounts sequentially. It stops the run if Meta
reports throttling, an expired token, or `X-App-Usage` at 80% or higher.
Use the account coverage report to select any remaining accounts for an
explicit retry after the limit clears or the token is renewed.

## D6 revision and approval handoff

`draft_versions/POST_ID.json` records the source hash, review revision and
readiness separately from the public opportunity contract. A changed source
invalidates readiness before OCR starts. Media failures preserve usable caption
evidence for review; missing all usable evidence blocks approval. Expired or
filtered posts cannot retain publication eligibility. Previously known drafts are inspected even if their new
caption no longer passes the opportunity relevance prefilter (within the
configured lookback and discovery limits).

Previous draft versions are retained under `draft_history/POST_ID/REVISION.json`.
Review ledgers and their history are preserved. Same-revision patches merge
manual overrides; new revisions require a new decision and do not automatically
carry forward old overrides. The prior decisions remain available in ledger
history for the reviewer. The first refresh of a legacy draft without version
metadata is rebuilt and re-triaged; ambiguous records require a new review.
The scanner's SQLite source revision and
the review revision may differ because corrected OCR can change candidates
without changing source bytes.

Review import validates the final merged record, including earlier overrides,
organizer/skill references, date precision, and start/end ordering. For D7,
use `src.opportunities.review.effective_approved_opportunity(draft)` rather than
copying drafts or review ledgers directly. It returns `None` unless a current
source has an approval for exactly that review revision; otherwise it applies
the manual overrides, validates the result, clears `change_pending`, and sets
`verified_at` to the human review time. This helper serves human approvals only;
use the candidate helper below for automatic routing. D7 still needs
package-wide uniqueness/reference checks and public-data selection.
Legacy drafts without version metadata must first be refreshed with `extract`
and re-triaged before this handoff can return a record.

Live OCR is always invoked with `--offline --json`: missing models do not
trigger downloads. Per-image corrupt/error results fail the affected snapshot;
empty or low-confidence text remains distinguishable and makes account
coverage partial. Reliable caption text may still establish a real activity;
optional media gaps are reported as warnings. Neither low-confidence
text nor empty OCR is treated as established evidence.

After `OCR_PIPELINE_VERSION` changes, new and changed posts are read first and
count toward account coverage. Re-reading known posts is limited to 40 minutes
per run (`OCR_UPGRADE_BUDGET_SECONDS`); posts beyond that keep their saved OCR
and are picked up by later runs. The run summary shows how many are waiting.

## Running a due schedule slot

The `schedule` command previews times only. The explicit live entry point is:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities run --scheduled
```

It claims the most recent due Toronto slot and checks all enabled accounts
once. A run that starts after midnight claims the previous evening's slot. A
second invocation for that slot is a no-op. It does not backfill older slots. Failed or interrupted slots remain claimed;
inspect the report and lock, then use an explicit manual `run` for a recovery
check. `--scheduled` cannot be narrowed with `--accounts` or `--limit`.
For Windows Task Scheduler, create a daily trigger for each default time if the
machine uses Toronto time. In production, the
[Cloudflare scheduler](../infra/collection-scheduler/README.md) starts the workflow
at each slot and the GitHub schedule is the backup. Configure the Meta credentials for the task's execution
account and select **Do not start a new instance**. Set:

- Program: the absolute path to `.venv\Scripts\python.exe`.
- Arguments: `-m src.opportunities run --scheduled`.
- Start in: the absolute project directory.

No task is installed or activated by these commands or by this code change.
If the computer uses another timezone, configure equivalent trigger times;
the Python slot calculation always uses Toronto time.

Exit status is `0` for a complete run, dry run or already-claimed/no-due slot,
`1` for partial coverage and `2` for a failed run or invalid arguments. A
`partial` result must not be counted as a successful scheduled check.

`report --json` preserves the last complete success even after a later failed
attempt, counts actual successful account checks in the preceding 24 hours,
and shows seven Toronto calendar days of per-account shortfalls against the
default daily check target. Counts include manual runs. A seven-day trial and spot-checks of real
activities are still required acceptance evidence. The current day is marked
in progress. No live collection or trial is started by offline tests.

The cloud workflow runs `recover-interrupted` after it has claimed the private
state. This closes a run that was killed without cleanup, so its lock cannot
block later runs and its slot can be retried. Do not use it while a collection
is running; locally, `recover-lock --run-id` remains the narrower option.

## Data retention

`src/opportunities/cleanup.py` deletes saved Instagram data that later steps no
longer need:

| Data | Kept until |
|---|---|
| Images and videos | 45 days after posting and 14 days after the activity ends |
| Images of undated or excluded posts | 45 days after posting |
| Images of undated ongoing listings | 44 days after the post was last read: the website drops the listing after 30 days, plus 14 days |
| Captions, OCR text, drafts and review details | 90 days after the images were deleted |
| Post ID, link, club, dates and review conclusion | Kept in `retention/posts.json`, so that finished work is not repeated |
| Review packs under `candidates/` | 14 days. The newest pack is always kept |
| Uploaded review CSVs under `review-inbox/` | 14 days |

The collector downloads missing media again while it still reads a post. Media is
therefore kept until 14 days after the last read, whatever the dates say. Posts of
one merged event are deleted together.

Run **Collect Instagram activity candidates** by hand with `cleanup` set to
`preview` to list what would go, or `apply` to delete it. Set the repository
variable `INSTAGRAM_CLEANUP_ENABLED` to `true` to clean up once a week after a
complete collection.

When a club asks for a post to be removed, enter its link in `remove_posts`. The
run deletes everything saved about the post, keeps only its ID so that it is never
collected again, deletes all review packs and any uploaded review CSV that
names the post, and prepares a release without it. The
website changes after that release is approved and deployed. Released packages that
were already approved keep their public fields.

## Automatic candidates and exception review

Same-event consolidation retains posts excluded only for expired start/end or
deadline dates as evidence. An undated explicit speaker call may join its named
event from the same organizer even when classified as an ongoing opportunity;
the merged event is then checked for expiry. Other recruitment types remain
separate. Posts more than 120 days apart are not automatically consolidated,
in addition to the existing year, date and recurring-session guards.

The 2026-10-29 local rebuild groups Women in Tech speaker call `DeCt0uyphlq`
with dated announcement `DeaQaC2jAPE`. The latter supplies `2026-10-17`, so the
combined event is excluded as `expired_start`; neither appears in the current
review queue or publishable candidates. Raw evidence is retained for audit.

Rebuild **existing local snapshots and OCR only**, without a browser or downloads:

```powershell
.\.venv\Scripts\python.exe -m src.opportunities triage
.\.venv\Scripts\python.exe -m src.opportunities review export --output-dir data\opportunities\review\triage-current
```

The private outputs are `triage-report.html` (all decisions with reasons),
`triage-report.json`, individual `triage/POST_ID.json` decisions, and
`publishable-candidates.json` (automatic or human-approved candidates with their eligibility
record). The default review export contains exceptions only; `--include-auto`
also includes automatic candidates for optional spot checks. The CSV includes
`triage_reasons_json` to explain each exception. A record with no accessible
evidence appears in the report as requiring collection repair; it cannot be
approved by editing the old draft alone.

Routing has three outcomes:

- `auto_candidate`: a current source version from a known enabled organizer;
  valid raw/draft contracts and skill references; a caption-backed title and
  clear evidence of a real, actionable activity; no unresolved critical date
  or clock conflicts. Missing dates/locations/direct registration URLs for an
  established event are warnings, not exclusion or automatic review gates.
  The official source post is the entry point for
  “link in bio”; no registration URL is invented. Snapshots older than three
  days need refreshing. Missing video alone does not block a clear caption.
- `needs_review`: unclear event identity, contradictory dates/clocks,
  unresolved relative timing, OCR-only identity, or a pending/outdated human
  decision. Open-ended recruitment/ambassador calls without a known deadline
  remain in this queue rather than being discarded. Optional OCR-only tags
  are omitted from automatic candidate projections.
- `excluded`: explicit retrospective/non-actionable content or a dated event or
  application that has expired. Historical dates are not an expiry heuristic.

Short dates use the nearest unambiguous year within 120 days of publication,
not the current computer year, and retain an inference warning. Date-only deadlines
remain valid through that local date; no exact cutoff time is fabricated.
Applications, “last chance to apply,” abbreviated month names, emoji locations,
address labels and explicit tour/event titles are supported. Deadline lines
are not treated as event dates. Generic discussion of “recruitment” inside an
AI workshop does not classify it as a recruiting opportunity.

Human decisions and override histories are never synthesized or overwritten.
A human hold/rejection cannot be bypassed by auto-triage. Changed source or
candidate content receives a new review revision; unchanged reruns retain
their version and archives.

For D7 call `review.effective_publishable_opportunity(draft)`. It returns
`None` or a wrapper `{opportunity, eligibility}` after checking current source
and time again. `eligibility.decision` is `auto_candidate` or `human_approved`.
Automatic candidates keep the draft's `needs_review` status inside this
private wrapper; that legacy field alone does **not** determine the new routing.
Human-approved records retain `approved`. No shared enum or public schema was
changed. D7 must validate the eligibility wrapper, group membership and package uniqueness, and
make its final publication decision before building the public bundle, whose
existing contract still requires `approved`. Do not concatenate this private
candidate file directly into a public bundle or treat cached decisions as
permanent approvals.

An event without a start date leaves the review list once every date it mentions has
passed, or 30 days after posting when it mentions none. Recurring activities and posts
that name a later date, term or year stay for review. This rule never publishes anything.

### What every account's posts are checked for

Collected for review, when the post gives a date (or a way to take part):

- jobs, recruitment, volunteering, competitions, workshops, talks, conferences, networking, public meetings;
- job openings without a date, such as "all positions are available", which always wait for a person;
- social activities: parties, game and movie nights, trips, welcome events, galas;
- handouts with a date: study supplies, goodie bags, free food.

Left out, even when the post says "register" or "tickets":

| `exclusion_reason` | Post |
|---|---|
| `nightlife_event` | nightclubs, pub crawls, 19+ parties (a 19+ career event stays) |
| `campaign_content` | asking for votes, petitions, rallies and protests (a general meeting, debate or call for candidates stays) |
| `token_promotion` | airdrops, token sales (a blockchain workshop stays) |
| `greeting` | holiday wishes without a time, place or way to join |
| `prize_draw` | enter by following, liking or tagging (a workshop with a raffle stays) |
| `discount_promotion` | shop promo codes (a discount on event tickets stays) |

Nightlife, campaign and token posts are also left out when only the poster says so, as long as
neither the caption nor the poster names a real activity.

Recaps, member introductions, members-only meetings, teasers without a date and expired
activities stay out as before.

Leaving a post out is silent, so doubt never leaves one out. These become `needs_review`
and never an automatic candidate:

| Reason | Post |
|---|---|
| `possible_unwanted_content` | a real activity that also mentions nightlife, votes, a rally or tokens, in the caption or on the poster |
| `mixed_retrospective_and_action` | a thank-you or closed call that also announces the next date |
| `details_may_follow` | "save the date" or "stay tuned" with a named, dated activity |
| `meeting_access_unclear` | a club meeting that seems open but does not say so |
| `earlier_date_in_caption` | the caption names a day of the activity before the start date that was read |
| `title_names_no_activity` | the title only says "tickets are live" or "last chance" |
| `unfamiliar_activity` | a date with a time or campus room, under a name no rule knows |
| `caption_and_poster_dates_differ` | the caption and the poster give different days |

Some of these are settled without a person, only from words in the caption:

- "DAY 1 ... Feb 6 / DAY 2 ... Feb 7" gives the first and last day, when the days are numbered in order and at most a week apart;
- a title that names nothing ("tickets are live") is replaced by the one name the caption gives; two possible names change nothing;
- "apply by" one date, for a project, program, role or award and with no event date, is recruitment with that deadline.

The caption and the poster are read together:

- a day in one and a single clock time in the other become one start time;
- when the caption's title names no activity ("We can't wait to see you"), the poster's name is used, but only if the poster names exactly one activity and every word of it was read with at least 90% confidence. Otherwise the caption's title stays.

Once a person approves an activity, a later rule or OCR change does not send it back to
review while the post itself is unchanged. An edited post is reviewed again.

## D6 v2: caption intent, clocks, and one card per activity

The caption decides whether a call is still open. A thank-you to people who
already applied, an event recap, or a closed call is excluded even if an old
carousel poster says “APPLY NOW.” A pure “save the date / more details coming
soon” teaser is excluded; an announcement that actually opens registration is
retained. These same rules apply to both live prefiltering and offline rebuilds.

Explicit caption event dates outrank unrelated pricing windows on carousel
slides. Labeled event dates outrank historical dates. Common line-wrapped OCR
month/day dates and multiline registration-closing labels are supported.
“Today/tomorrow,” “next Friday,” and “N days left to sign up” are anchored to
the original Toronto publication date, not the extraction day. If an explicit
calendar date is present on the same line, it takes precedence over relative
language such as “apply today ... by Oct 22.” Unresolved “next week” remains
a review issue; an old post whose entire relative window has passed is excluded.

Explicit clock ranges (9 AM–5 PM, 09:00–17:00, 3–5 PM, 5:15–8:00 p.m.) and
single labeled start/deadline times are converted with `America/Toronto` zone
rules to UTC. The original lines are retained as evidence and date text. The
report displays local clocks; clients must convert UTC for display. Dates
without clocks remain date-only. Ambiguous DST clocks, uncertain overnight
ranges and explicit unsupported timezones require confirmation. A missing end
time does not manufacture a duration. A known start with unknown end stays
eligible through that calendar day rather than disappearing at its start minute.

`events.py` groups only matching named events/identifiers within one organizer
and opportunity kind, with compatible dates and session numbers. Generic words
like “case competition,” shared months, different organizers, and different
dated sessions are insufficient to merge. Attendee events and speaker calls
are kept separate. A stable canonical post is retained when an older source is
discovered later. `source_post_ids` contains every contributing post; a source
post is never deleted. Additional posts become `merged_duplicate` report
records, not extra activity cards or extra review rows.

The private `event_groups/` view merges complementary facts and records the
source of each selected field. Original per-post drafts remain unchanged.
Conflicting dates/clocks require review; an explicit later deadline update or
multiple later agreeing deadline posts can supersede an older deadline while
preserving it in source history. Groups have independent content revisions and
archives in `event_group_history/`. Any changed member invalidates the old
group; a stale group CSV cannot apply to the new revision. The report and
review preview link to all contributing source posts.

Live runs finalize these local views while holding the run lock. The offline
`triage` command and single-post `extract` command also refresh the consolidated
views; neither visits Instagram. After refresh, export a new review CSV.
Manual approvals appear as `human_approved` and enter the candidate snapshot;
same-revision manual rejections remain excluded. Existing manual decisions
are never replaced by automatic approvals.

## Internal meetings and critical OCR rows

General/annual/yearly meetings and executive, committee, developer or member
meetings without an explicit public invitation are excluded as
`internal_club_meeting`. “Open to all members” is not a public invitation.
Explicit invitations to all students/everyone and public open houses remain
eligible. The rule is shared by collection filtering, extraction and triage,
including cases where the meeting heading is only readable in OCR.

The OCR preprocessing configuration is now
`exif_rgb_critical_fields_deskew_v3`. Its cache key differs from previous
versions; older results remain available. For a weak or malformed deadline
row, the processor first tries a bounded local line recovery: estimate skew,
segment words, separate smaller superscript ordinal components, recognize
the month alphabetically and the day numerically, and recognize the clock
with a clock character set. Each recovered field must reach 0.85 confidence.
The recovered line's confidence is the minimum of its accepted fields.
Clock punctuation such as `1159PM` is normalized to `11:59PM` only when its
hour/minute are valid. An ambiguous `71H` is not blindly rewritten as `7TH`.
The processor must read the digit from image pixels.

If field recovery cannot establish the date, at most three general ROI
contrast/upscale/rotation retries are attempted. Empty or globally weak images
receive one full-image contrast/upscale retry. Source images are never changed.
Unresolved critical rows retain `low_confidence`, even when unrelated logo or
job-title text raises the mean confidence, or retries split the bad row into
high-confidence fragments. Conflicting reliable date readings are preserved
for review. This remains heuristic OCR, not a guarantee of poster accuracy.

Private `data/opportunities/ocr/attempts/CACHE_KEY.json` files retain the
original read, transforms, field readings/confidences, and recovered evidence.
Final evidence coordinates refer to the original image. `BY <date>` alone is
recognized as a deadline, rather than an event start. Run on an existing local
snapshot without model downloads:

```powershell
.\.venv-ocr\Scripts\python.exe -m src.opportunities.ocr --post-id POST_ID --offline --json
.\.venv\Scripts\python.exe -m src.opportunities triage
```

Local validation on 2026-10-28: the EA last-call poster changed from the old
read `BY OCT71HAT1159PM` to `BY OCT 7 AT 11:59PM`. Separate month/day/clock
recognition exceeded 0.97 confidence on that image. With its publication year,
the resulting deadline is `2026-10-07` at `2026-10-08T03:59:00Z` (23:59 Toronto
time), so it is excluded as expired. This is a single-image regression check,
not a measured accuracy claim for the full dataset.
