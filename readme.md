# Canadian Early-Career Data & Analytics Job Market

**Python · pandas · JSearch API · JSON Schema · pytest**

Which skills do employers mention in Canadian internships, co-ops and entry-level data roles?
This project turns overlapping job searches into a deduplicated dataset for comparing fourteen role families across Canadian markets.

[Analysis notebook](notebooks/03_data_analysis.ipynb) · [Pipeline](src/pipeline.py) · [Validation tests](tests/test_market_export.py) · [Quick start](#quick-start)

> [!NOTE]
> **Data availability.** Raw job postings are not included in this repository because they contain third-party text.
> The counts below come from seven batches collected in September–October 2026 and are kept as a historical record.
> Current aggregate results are on the [project website](https://utsc-career-navigator.3601167166.workers.dev/).

## Results from seven archived batches

| September–October 2026 | Count | What changed |
|---|---:|---|
| Search results | 1,308 | Combined seven archived batches |
| Search IDs | 1,165 | Counted repeated JSearch IDs once |
| Distinct postings | 490 | Merged copies of one posting across search IDs and job sites |
| Eligible postings | 141 | Applied role, career level, location and posting date filters |
| Analyzable descriptions | 113 | Required usable text with at least 500 characters |

**A search ID is not a vacancy.** JSearch can return the same posting under a new `job_id` in each search, and several job sites can republish one opening.
The [merge rules](src/market_identity.py) compare the stable part of the ID, the link, title, employer, city and description.
Matching is approximate, so 490 is an estimate of distinct postings.

**Why the denominator matters.** AWS appeared in 16 of 113 usable descriptions (**14.2%**).
Dividing by all 141 postings would give 11.3% and implicitly treat 28 missing or unusable descriptions as negative matches.
The [statistics code](src/market_export.py) keeps those postings in job counts and excludes them from skill rates.
The 14.2% estimate describes the usable subset. Employers with shorter descriptions may differ from the rest.

These counts come from an offline replay of the seven batches dated September 11 through October 26, 2026.
The batches are no longer in this repository, so the exact counts cannot be reproduced from a clone. The [replay guide](docs/data_market_package.md#offline-build) shows the method and runs on batches you collect yourself.

> [!NOTE]
> **Corrected December 24, 2026.** Earlier versions of this page reported 419 eligible postings, 316 usable descriptions and an AWS rate of 18.7%.
> Those figures counted search IDs, so repeated postings were included more than once.

## Engineering decisions

| Problem | Implementation | Evidence |
|---|---|---|
| The same vacancy appears in several searches | Record each observation by source and search ID, then merge copies of one posting before release. The earliest record and its first-seen time are kept. | [Merge rules](src/market_identity.py) · [Merge tests](tests/test_market_identity.py) |
| A title can match several roles or signal seniority | Route ambiguous records to a review queue and retain classification evidence. | [Feature extraction](src/feature_engineering.py) · [Manual spot-check](docs/data_role_review.md) |
| A failed export could overwrite a valid dataset | Stage history and snapshots, validate the package against its schema, then publish. | [Pipeline failure tests](tests/test_pipeline.py) |
| Downstream consumers need consistent fields | Export structured job and skill records without raw descriptions or internal extraction fields. | [Data contracts](contracts/) · [Package design](docs/data_market_package.md) |

## Earlier analysis

<details>
<summary>September pilot · 180 search IDs · skill combinations and regional charts</summary>

> [!WARNING]
> **These figures include repeated postings.** The pilot counted 180 search IDs. Replaying the same four batches with the current rules
> leaves **86 distinct postings**, 76 of them with usable descriptions. SQL (41 of 76) and Python (39 of 76) remain the most mentioned technical skills.
> The tables and charts below are kept as a record of the pilot and should not be cited as current results.

**Python and SQL were the most common skill pair in the pilot.** They appeared together in 54 of 180 records.
Power BI was the most frequent third skill alongside that pair.

| Skill or combination | Records | Share of sample |
|---|---:|---:|
| Python | 84 | 46.7% |
| SQL | 70 | 38.9% |
| Python + SQL | 54 | 30.0% |
| Python + SQL + Power BI | 21 | 11.7% |

> [!NOTE]
> The pilot charts and percentages in this section use the **original 180-record sample**. Replaying the same four batches
> with the revised role classifier (D1) yielded **169 candidates**. The charts retain the original classifications.
> [Baseline inputs](docs/data_baseline.md) · [Classification review](docs/data_role_review.md)

![Top 15 technical skills in the September sample, led by Python and SQL](outputs/figures/top_15_most_frequently_mentioned_technical_skills_Sept.png)

### How did roles and regions differ?

- **By role** — Power BI and Tableau appeared more often in analyst roles. Cloud platforms appeared more often in data engineering and data science.
- **By region** — Data engineering accounted for 17 of 59 Toronto GTA records (28.8%) and 2 of 22 Montreal Metro records (9.1%). The small regional samples limit broader comparisons.

<details>
<summary>Compare skills by role and role mix by region</summary>

![Technical skill mentions across role families](outputs/figures/technical_skills_mentioned_by_role_family_Sept.png)

![Role composition in Toronto GTA and Montreal Metro](outputs/figures/role_composition_by_market_area_Sept.png)

</details>

### What qualifications did employers mention?

Computer science was the most frequently listed [field of study](outputs/figures/distribution_of_accepted_majors_Sept.png), followed by engineering and data science.
Only **29 records (16.1%)** specified a numeric experience threshold. A missing value leaves the employer’s expectations unknown.

</details>

## Explore the data

Open the Jupyter notebooks in order.

1. [Audit the raw batches](notebooks/01_raw_audit.ipynb). Outputs are cleared because they showed posting text.
2. [Check cleaning and feature extraction](notebooks/02_cleaning_feature_audit.ipynb). Outputs are cleared for the same reason.
3. [Analyze roles, skills and regions](notebooks/03_data_analysis.ipynb). The saved charts and summary tables are kept.

Running them needs your own data. [Collect postings](#collect-postings) first. Notebooks 1 and 2 name the September files, so change those names to your own batches.

## Quick start

From the repository root, install dependencies. The baseline used Python 3.14.0.

```powershell
python -m pip install -r requirements.txt
```

Run the automated checks with `python -m pytest -q`. They need no API key or collected data.

### Collect postings

Create a local `.env` file with your [OpenWebNinja](https://www.openwebninja.com/) key as `JSEARCH_API_KEY=your_api_key`.
Review the [request budget, retries and checkpoints](docs/data_collection.md) before starting.

```powershell
python -m src.pipeline
```

This command uses API requests. It saves the raw batch in `data/raw/`, the cleaned and analyzed rows in `data/processed/`, data problems in `data/issues/`, and a copy of each run in `data/runs/`.
Git ignores all four folders. Keep posting text out of commits.

### Analyze your own batches

- Run the notebooks to refresh the analysis.
- Use the [offline market build](docs/data_market_package.md#offline-build) to replay saved batches without new API requests. It prints the counts before and after copies are merged.
  Posting age is measured at collection time, so a later replay keeps the original age reference.

New batches describe a different period, so the results will differ from the historical counts above.

## Methodology

The [pipeline](src/pipeline.py) collects search results, keeps one row per `job_id`, extracts features, validates records and selects the analysis sample.
The release step then [merges copies](src/market_identity.py) of one posting that arrived under different IDs or from different job sites.

**Selection rules.** Eligible Canadian postings must match a core career level and role family.
The pipeline excludes invalid locations, senior titles, invalid or future publication dates, and postings older than 35 days at collection.

**Role coverage.** The revised classifier covers data, business, BI, product, operations and financial/risk analysts, plus data scientists and data engineers.
Financial and risk analysis share a role family and retain separate subtypes.

**Market boundaries.** [City mappings](config/settings.py) group Toronto and its surrounding cities, such as Mississauga, Brampton, Markham and Oakville, into Toronto GTA.
Montreal Metro includes Montreal and nearby cities such as Laval, Longueuil and Brossard.

<details>
<summary>Field dictionary and extraction rules</summary>

| Feature                   | Description                                                                                              |
|---------------------------|----------------------------------------------------------------------------------------------------------|
| `classified_role_family`  | Role family classified from the job title                                                                |
| `classified_role_subtype` | `financial_analysis` or `risk_analysis` for `financial_risk_analyst`; null for other families              |
| `classified_career_level` | Internship, new graduate, entry-level, unknown, or potential senior; title is checked before description |
| `technical_skills`        | Technical tools and programming skills detected in the posting text                                      |
| `soft_skills`             | Workplace skills detected in the posting text                                                            |
| `accepted_majors`         | Fields of study detected in education-related text; not proof that an employer accepts a field           |
| `language_requirements`   | Languages and bilingual terms detected in the posting text                                               |
| `stated_experience_years` | One numeric value extracted from the posting text                                                        |
| `market_area`             | Toronto GTA, Montreal Metro, Other Canada, or Unknown when the source gives no usable location           |

Career-level rules check the title first, then the description if needed. A senior title overrides other matches.
A junior title can coexist with a five-year experience statement.

Experience extraction keeps the highest value found. “2–3 years” and “3+ years” both yield 3.
An explicit, recognized no-experience statement takes priority and yields 0.

</details>

### Interpretation limits

- Search queries and API coverage shape the sample. Changes in query coverage can change posting counts even when hiring is stable.
- Merging copies is approximate. Reworded duplicates can remain, and very similar openings can be merged.
- Keyword matches can include preferred or incidental skills. Listed majors alone cannot establish eligibility.
- [Automated validation](src/validate.py) checks structure, duplicate IDs, categories and feature values. A [manual spot-check](docs/data_role_review.md) is available. A stratified accuracy assessment remains pending.

## Data packages

| Task | Guide |
|---|---|
| Export market data for downstream use | [Market package](docs/data_market_package.md) |
| Review courses and learning materials | [Learning resources](docs/learning_resources_review.md) |
| Build and validate a bundle with market data, opportunities and reference catalogs | [Offline package operations](docs/data_operations.md) |
