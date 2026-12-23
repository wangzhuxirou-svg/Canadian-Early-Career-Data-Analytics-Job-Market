import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "resources/official_market.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((ROOT / "contracts/schemas/official-market.schema.json").read_text(encoding="utf-8"))
LABELS = ["very_limited", "limited", "moderate", "good", "very_good"]


def mean(rows):
    values = [row["vacancies"] for row in rows if row["vacancies"] is not None]
    return round(sum(values) / len(values)) if len(values) >= 3 else None


def test_official_market_matches_its_schema():
    Draft202012Validator.check_schema(SCHEMA)
    Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(DATA)


def test_every_row_refers_to_one_listed_occupation():
    known = [row["noc_2021"] for row in DATA["occupations"]]
    vacancies = [(row["noc_2021"], row["region"]) for row in DATA["vacancies"]]
    toronto = [row["noc_2021"] for row in DATA["toronto"]]
    for keys in (known, vacancies, toronto):
        assert len(keys) == len(set(keys))
    assert set(toronto) == set(known)
    assert {noc for noc, _ in vacancies} <= set(known)


def test_vacancy_averages_and_changes_follow_from_the_quarters():
    names = [f"{2023 + n // 4}-Q{n % 4 + 1}" for n in range(1, 15)]
    for row in DATA["vacancies"]:
        quarters = row["quarters"]
        assert [item["quarter"] for item in quarters] == names
        assert all(item["quality"] == "F" for item in quarters if item["vacancies"] is None)
        now, before = mean(quarters[-4:]), mean(quarters[-8:-4])
        assert (row["vacancies_last_4_quarters"], row["vacancies_previous_4_quarters"]) == (now, before)
        # Three or more E/F grades in eight quarters: too uncertain to publish a change.
        weak = sum(item["quality"] in "EF" for item in quarters[-8:]) >= 3
        expected = None if weak or not now or not before else round((now / before - 1) * 100)
        assert row["change_percent"] == expected


def test_toronto_ratings_and_wages_are_consistent():
    for row in DATA["toronto"]:
        assert row["outlook_label_en"] == LABELS[row["outlook_rating"] - 1]
        assert row["hourly_wage_low"] < row["hourly_wage_median"] < row["hourly_wage_high"]


def test_majors_are_split_into_direct_and_related():
    for row in DATA["occupations"]:
        direct, related = set(row["direct_majors"]), set(row["related_majors"])
        assert direct | related and not direct & related
        assert bool(row["major_note_zh"]) == bool(row["major_note_en"])
        # A route the classification does not name must explain its limits.
        assert not related or row["major_note_zh"]
