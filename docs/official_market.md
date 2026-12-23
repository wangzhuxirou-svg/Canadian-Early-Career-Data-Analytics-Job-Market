# Official labour market data

[`resources/official_market.json`](../resources/official_market.json) holds the
government figures for the website's market overview and history pages. Its format is
[`official-market.schema.json`](../contracts/schemas/official-market.schema.json).
It is **not** part of the release bundle, so adding it changes nothing on the live site.

| Section | Use it for | Source | Updated |
| --- | --- | --- | --- |
| `vacancies` | Market size, 14-quarter trend, offered wages (Canada, Ontario) | Statistics Canada 14-10-0443-01 | Quarterly |
| `toronto` outlook | 2026–2028 outlook | Job Bank outlooks | Yearly |
| `toronto` wages | Low, median and high hourly wage | Job Bank wages | Yearly |
| `occupations` | Names, NOC 2021 code, related majors | Names and majors by the project | As needed |

## Rules for display

- Start trend charts at `trend_display_from`. Earlier quarters contain a
  reclassification jump (data scientists went from 25 to 770), not real growth.
- `null` means unpublished or too uncertain. Show "no data", never zero.
- Quality grades run from A (excellent) to F (too unreliable to publish). Mark E.
- The outlook is a relative rating. It is not the chance of finding a job.
- `average_offered_hourly_wage` is what employers offer on vacancies;
  Toronto wages are what people already working earn. Do not mix them in one chart.
- `direct_majors`: the National Occupational Classification names this field in
  the usual employment requirements. `related_majors`: it does not, but graduate
  outcomes or real postings support the route. Show the two groups separately,
  with `major_note_zh` or `major_note_en` beside them.
- Show the source and date beside the figures.

## How the uncertain majors were decided

Statistics is `related`, not direct, for two occupations:

- **Database analysts (21223).** The classification names computer science and
  mathematics. In this project's collected postings, 9 of the 29 data analyst postings
  that name a field accept statistics, and 24 accept computer science.
- **Business systems specialists (21221).** 6 of 22 business intelligence and business
  data postings accept statistics; none of 9 business systems analyst postings do.

The 2021 Census puts about 6% of young male statistics graduates in the wider group
2122, which contains both occupations plus cybersecurity and information systems.
The posting samples are small, and "data analyst" can be classified under several
occupations, so treat these counts as supporting evidence only.

## Updating

Update the figures from the source tables, change `retrieved_on` and the source
dates, then run `python -m pytest tests/test_official_market.py`. The tests
recompute the averages and changes from the quarterly rows.
