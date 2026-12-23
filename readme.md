# Canadian Early-Career Data & Analytics Job Market

**Python · pandas · JSearch API · JSON Schema · pytest**

Which skills do employers mention in Canadian internships, co-ops and entry-level data roles?
This project turns overlapping job searches into a deduplicated dataset for comparing eight role families across Canadian markets.

[Analysis notebook](notebooks/03_data_analysis.ipynb) · [Pipeline](src/pipeline.py) · [Validation tests](tests/test_market_export.py) · [Quick start](#quick-start)

## Results from seven archived batches

| September–October 2026 | Count | What changed |
|---|---:|---|
| Search results | 1,308 | Combined seven [archived batches](data/raw/) |
| Unique job IDs | 1,165 | Counted repeated IDs once |
| Eligible postings | 419 | Applied role, career level, location and posting date filters |
| Analyzable descriptions | 316 | Required usable text with at least 500 characters |

**Why the denominator matters.** AWS appeared in 59 of 316 usable descriptions (**18.7%**).
Dividing by all 419 postings would give 14.1% and implicitly treat 103 missing or unusable descriptions as negative matches.
The [statistics code](src/market_export.py) keeps those postings in job counts and excludes them from skill rates.
The 18.7% estimate describes the usable subset. Employers with shorter descriptions may differ from the rest.

These counts come from an offline replay of the seven Git-tracked batches dated September 11 through October 26, 2026.
The [replay guide](docs/data_market_package.md#reproducible-offline-build) reads every local batch, so additional files will change the results.

## Engineering decisions

| Problem | Implementation | Evidence |
|---|---|---|
| The same vacancy appears in several searches | Track first and last observations by source and job ID. Replaying a batch preserves the original timestamps. | [History](src/history.py) · [Replay tests](tests/test_market_export.py) |
| A title can match several roles or signal seniority | Route ambiguous records to a review queue and retain classification evidence. | [Feature extraction](src/feature_engineering.py) · [Manual spot-check](docs/data_role_review.md) |
| A failed export could overwrite a valid dataset | Stage history and snapshots, validate the package against its schema, then publish. | [Pipeline failure tests](tests/test_pipeline.py) |
| Downstream consumers need consistent fields | Export structured job and skill records without raw descriptions or internal extraction fields. | [Data contracts](contracts/) · [Package design](docs/data_market_package.md) |

## Earlier analysis

<details>
<summary>September pilot · 180 postings · skill combinations and regional charts</summary>

**Python and SQL were the most common skill pair.** They appeared together in 54 of 180 postings.
Power BI was the most frequent third skill alongside that pair.

| Skill or combination | Postings | Share of sample |
|---|---:|---:|
| Python | 84 | 46.7% |
| SQL | 70 | 38.9% |
| Python + SQL | 54 | 30.0% |
| Python + SQL + Power BI | 21 | 11.7% |

> [!NOTE]
> The pilot charts and percentages in this section use the **original 180-posting sample**. Replaying the same four batches
> with the revised role classifier (D1) yielded **169 candidates**. The charts retain the original classifications.
> [Baseline inputs](docs/data_baseline.md) · [Classification review](docs/data_role_review.md)

![Top 15 technical skills in the September sample, led by Python and SQL](outputs/figures/top_15_most_frequently_mentioned_technical_skills_Sept.png)

### How did roles and regions differ?

- **By role** — Power BI and Tableau appeared more often in analyst roles. Cloud platforms appeared more often in data engineering and data science.
- **By region** — Data engineering accounted for 17 of 59 Toronto GTA postings (28.8%) and 2 of 22 Montreal Metro postings (9.1%). The small regional samples limit broader comparisons.

<details>
<summary>Compare skills by role and role mix by region</summary>

![Technical skill mentions across role families](outputs/figures/technical_skills_mentioned_by_role_family_Sept.png)

![Role composition in Toronto GTA and Montreal Metro](outputs/figures/role_composition_by_market_area_Sept.png)

</details>

### What qualifications did employers mention?

Computer science was the most frequently listed [field of study](outputs/figures/distribution_of_accepted_majors_Sept.png), followed by engineering and data science.
Only **29 postings (16.1%)** specified a numeric experience threshold. A missing value leaves the employer’s expectations unknown.

</details>

## Explore the data

| Goal | Start here | What you’ll find |
|---|---|---|
| Analyze eligible postings | [Analysis sample](data/processed/analysis_jobs.jsonl) | One JSON object per retained posting |
| Inspect the full classification | [Featured jobs](data/processed/featured_jobs.jsonl) | Skills, education, seniority and location flags before sample selection |
| Audit cleaning | [Raw batches](data/raw/) → [Cleaned jobs](data/processed/cleaned_jobs.jsonl) | Source records and deduplicated postings |
| Investigate exceptions | [Review queue](data/processed/review_queue.jsonl) · [Cleaning issues](data/issues/data_issues.jsonl) | Ambiguous labels and data quality problems |
| Check query coverage | [Search history](data/processed/search_history.jsonl) | Searches behind the collected sample |

The files in `data/processed/` reflect the latest saved run and can differ from the cumulative seven-batch replay.
For a guided walkthrough, open the Jupyter notebooks in order.

1. [Audit the raw batches](notebooks/01_raw_audit.ipynb)
2. [Check cleaning and feature extraction](notebooks/02_cleaning_feature_audit.ipynb)
3. [Analyze roles, skills and regions](notebooks/03_data_analysis.ipynb)

## Quick start

From the repository root, install dependencies. The baseline used Python 3.14.0.

```powershell
python -m pip install -r requirements.txt
```

### Count postings by role and market

Run this Python snippet in a notebook or interpreter from the project root. It reads the saved sample without an API key or file changes.

```python
import pandas as pd

jobs = pd.read_json("data/processed/analysis_jobs.jsonl", lines=True)
print(pd.crosstab(jobs["classified_role_family"], jobs["market_area"], margins=True))
```

### Reproduce the analysis

For the **seven-batch results**, use the [offline market build](docs/data_market_package.md#reproducible-offline-build) in a clean checkout. Inspect `reference_statistics.json` in the generated package.

For the **September pilot**, use the four original files.

Follow the [offline replay instructions](docs/data_baseline.md#reproducible-checks) to process the four fixed batches in a temporary directory.
Posting age is measured at collection time, so replaying the archive later preserves the original age reference.

Run the automated checks with `python -m pytest -q`.

### Collect fresh postings

Create a local `.env` file with your [OpenWebNinja](https://www.openwebninja.com/) key as `JSEARCH_API_KEY=your_api_key`.
Review the [request budget, retries and checkpoints](docs/data_collection.md) before starting.

```powershell
python -m src.pipeline
```

This command uses API requests, updates the latest processed and issue files, and archives run outputs under `data/runs/`.
Run the notebooks separately to refresh the analysis.

## Methodology

The [pipeline](src/pipeline.py) collects search results, deduplicates by `job_id`, extracts features, validates records and selects the analysis sample.

**Selection rules.** Eligible Canadian postings must match a core career level and role family.
The pipeline excludes invalid locations, senior titles, invalid or future publication dates, and postings older than 35 days at collection.

**Role coverage.** The revised classifier covers data, business, BI, product, operations and financial/risk analysts, plus data scientists and data engineers.
Financial and risk analysis share a role family and retain separate subtypes.

**Market boundaries.** [City mappings](config/settings.py) group Toronto, Mississauga and Markham into Toronto GTA.
Montreal Metro includes Montreal, Montreal-Ouest, Greater Montreal and Mont-Royal.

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
- Keyword matches can include preferred or incidental skills. Listed majors alone cannot establish eligibility.
- [Automated validation](src/validate.py) checks structure, duplicate IDs, categories and feature values. A [manual spot-check](docs/data_role_review.md) is available. A stratified accuracy assessment remains pending.

## Data packages

| Task | Guide |
|---|---|
| Export market data for downstream use | [Market package](docs/data_market_package.md) |
| Review courses and learning materials | [Learning resources](docs/learning_resources_review.md) |
| Build and validate a bundle with market data, opportunities and reference catalogs | [Offline package operations](docs/data_operations.md) |
