import pandas as pd
import pytest

from config.settings import ALTERNATIVE_ROLE_QUERIES, CORE_ROLE_FAMILIES, MARKET_SKILLS_KEYWORDS, ROLE_QUERIES, SEARCH_QUERIES
from src.feature_engineering import (
    classify_one_career_level,
    classify_career_levels,
    classify_roles,
    classify_role_title,
    classify_role_title_details,
    engineer_features,
    extract_experience_years,
    extract_skills,
)


def test_classifies_core_role():
    assert classify_role_title('Junior Data Analyst') == 'data_analyst'


def test_classifies_hybrid_and_review_roles():
    assert classify_role_title('Data Analyst and Data Scientist') == 'hybrid'
    assert classify_role_title('Product Analyst') == 'product_analyst'
    assert classify_role_title('Operations Analyst') == 'operations_analyst'
    assert classify_role_title('Marketing Analyst') == 'adjacent_hybrid'
    assert classify_role_title('Unmatched Job Title') == 'other'


POSITIVE_ROLE_TITLES = {
    'data_analyst': [
        'Data Analyst', 'Junior Data Analyst', 'Data Analytics Analyst',
        'Data Analyst Co-op', 'Healthcare Data Analyst',
    ],
    'business_analyst': [
        'Business Analyst', 'Junior Business Analyst', 'Business Systems Analyst',
        'Business Process Analyst', 'Technical Business Analyst',
        'Analyst, Product Management',
    ],
    'bi_analyst': [
        'BI Analyst', 'Business Intelligence Analyst', 'Reporting Analyst',
        'Analyst, Business Intelligence', 'Senior BI Analyst',
    ],
    'data_scientist': [
        'Data Scientist', 'Junior Data Scientist', 'Applied Data Scientist',
        'Data Science Associate', 'Machine Learning Data Scientist',
    ],
    'data_engineer': [
        'Data Engineer', 'Junior Data Engineer', 'Analytics Engineer',
        'ETL Developer', 'Data Platform Engineer',
    ],
    'product_analyst': [
        'Product Analyst', 'Junior Product Analyst', 'Product Insights Analyst',
        'Product Analytics Analyst', 'Product Analyst - Monetization',
    ],
    'operations_analyst': [
        'Operations Analyst', 'Junior Operations Analyst', 'Operational Analyst',
        'Operations Analytics Analyst', 'Senior Operations Analyst',
    ],
    'financial_risk_analyst': [
        'Financial Analyst', 'Finance Analyst', 'Financial Reporting Analyst',
        'Credit Risk Analyst', 'Market Risk Analyst',
    ],
}

NEGATIVE_ROLE_TITLES = {
    'data_analyst': [
        'Business Analyst', 'BI Analyst', 'Data Scientist',
        'Product Owner Data & Analytics Practice',
    ],
    'business_analyst': ['Business Development Analyst', 'Data Analyst', 'BI Analyst'],
    'bi_analyst': ['Business Analyst', 'Business Intelligence Developer', 'Data Scientist'],
    'data_scientist': ['Data Analyst', 'Data Engineer', 'Business Analyst'],
    'data_engineer': ['Data Scientist', 'Software Engineer', 'Business Analyst'],
    'product_analyst': [
        'Marketing Analyst', 'Business Analyst', 'Product Manager',
        'Analyst, Product Management',
    ],
    'operations_analyst': ['Business Analyst', 'Operations Manager', 'Operational Risk Analyst'],
    'financial_risk_analyst': ['Investment Banking Analyst', 'Credit Analyst', 'Data Analyst'],
}


@pytest.mark.parametrize(
    ('role_family', 'title'),
    [
        (role_family, title)
        for role_family, titles in POSITIVE_ROLE_TITLES.items()
        for title in titles
    ],
)
def test_classifies_core_role_examples(role_family, title):
    assert classify_role_title(title) == role_family


@pytest.mark.parametrize(
    ('role_family', 'title'),
    [
        (role_family, title)
        for role_family, titles in NEGATIVE_ROLE_TITLES.items()
        for title in titles
    ],
)
def test_rejects_confusable_role_examples(role_family, title):
    assert classify_role_title(title) != role_family


@pytest.mark.parametrize(('title', 'expected'), [
    ('Winter Co-op 2027 - Data & Analytics', 'data_analyst'),
    ('Business Analytics Intern', 'data_analyst'),
    ('New Grad - Business Analysis & Quality Assurance', 'business_analyst'),
    ('Business Intelligence Co-op', 'bi_analyst'),
    ('BI Co-op: Data Insights & Dashboards Intern', 'bi_analyst'),
    ('Operations Analytics Co-op/Intern', 'operations_analyst'),
    # The field alone does not identify a role without a student level.
    ('Data & Analytics Lead', 'other'),
    ('Product Owner Data & Analytics Practice', 'other'),
    ('Business Intelligence Professional', 'other'),
    # Other occupations in the same field stay out at every level.
    ('Business Intelligence (BI) Developer Intern', 'other'),
    ('Data Analytics Sales Intern', 'other'),
    ('Marketing Analytics Intern', 'other'),
    ('Data Entry Intern - Data Analytics', 'outside_scope'),
    ('Data Analytics and Business Intelligence Intern', 'hybrid'),
])
def test_field_titles_count_only_for_student_positions(title, expected):
    assert classify_role_title(title) == expected


@pytest.mark.parametrize(('title', 'expected'), [
    ('Analyste de données', 'data_analyst'),
    ("Analyste d’affaires", 'business_analyst'),
    ('Ingénieur de données junior', 'data_engineer'),
    ('Software Engineer (Data)', 'data_engineer'),
    ('Applied Machine Learning Scientist Co-op', 'data_scientist'),
])
def test_equivalent_role_names_are_recognized(title, expected):
    assert classify_role_title(title) == expected


def test_role_query_matrix_covers_eleven_families_and_three_levels():
    assert len(CORE_ROLE_FAMILIES) == 14
    assert len(SEARCH_QUERIES) == 33
    assert {query['role_family'] for query in SEARCH_QUERIES} == set(ROLE_QUERIES)
    assert {query['search_level'] for query in SEARCH_QUERIES} == set({
        'internship', 'new_grad', 'entry_level',
    })
    assert set(ROLE_QUERIES) < CORE_ROLE_FAMILIES


def test_financial_risk_subtypes_and_conflicts_are_retained():
    assert classify_role_title_details('Financial Analyst') == (
        'financial_risk_analyst', 'financial_analysis',
    )
    assert classify_role_title_details('Credit Risk Analyst') == (
        'financial_risk_analyst', 'risk_analysis',
    )
    assert classify_role_title('Data Science Risk Analyst') == 'hybrid'
    assert classify_role_title_details('Climate Risk Analytics & Reporting Analyst') == (
        'financial_risk_analyst', 'risk_analysis',
    )


def test_senior_and_cross_class_titles_are_sent_to_review():
    roles = classify_roles(pd.DataFrame({
        'job_title': ['Senior Data Analyst', 'Data Analyst and Data Scientist'],
    }))

    assert roles['classified_role_family'].tolist() == ['data_analyst', 'hybrid']
    assert roles['role_status'].tolist() == ['manual_review', 'manual_review']


def test_classifies_career_level_from_job_title_first():
    result = classify_one_career_level(
        'Data Analyst Intern',
        'Entry level position',
    )
    assert result == ('internship', 'intern', 'job_title', 'classified')


def test_classifies_career_level_from_description_or_marks_unknown():
    description_result = classify_one_career_level(
        'Data Analyst',
        'This is an entry level position.',
    )
    unknown_result = classify_one_career_level('Data Analyst', 'Responsibilities include analysis.')
    assert description_result == ('entry_level', 'entry level', 'job_description', 'classified')
    assert unknown_result[0] == 'unknown'
    assert unknown_result[2:] == ('unknown', 'manual_review')


def test_career_level_evidence_does_not_overwrite_provider_source():
    features = classify_career_levels(pd.DataFrame({
        'job_title': ['Data Analyst'],
        'job_description': ['This internship role is for students.'],
        'source': ['jsearch'],
        'is_senior': [False],
    }))
    assert features.loc[0, 'source'] == 'jsearch'
    assert features.loc[0, 'career_level_evidence_source'] == 'job_description'


def test_engineer_features_runs_validation():
    duplicate_jobs = pd.DataFrame({
        'job_id': ['duplicate-id', 'duplicate-id'],
        'job_title': ['Data Analyst', 'Data Analyst'],
        'job_description': ['Uses SQL.', 'Uses Python.'],
    })

    with pytest.raises(ValueError, match='Duplicate job IDs'):
        engineer_features(duplicate_jobs)


@pytest.mark.parametrize(('description', 'expected'), [
    ('Experience with Java, C++ and C#.', {'java', 'cpp', 'csharp'}),
    ('JavaScript/TypeScript, React.js and Node.js', {'javascript', 'typescript', 'react', 'node_js'}),
    ('Built with .NET or ASP.NET', {'dotnet'}),
    ('Knowledge of Python, R, SQL', {'python', 'r', 'sql'}),
    ('Python/R and SAS or VBA; passed Exam P', {'python', 'r', 'sas', 'vba', 'actuarial_exams'}),
    ('TCP/IP, Active Directory, Linux', {'tcp_ip', 'active_directory', 'linux'}),
    # Similar words that name no skill.
    ('Use Python; R&amp;D and R&D tax credits', {'python'}),
    ('React quickly to incidents and rest well', set()),
    ('A company at www.example.net', set()),
])
def test_student_skills_are_recognized(description, expected):
    assert set(extract_skills(description, MARKET_SKILLS_KEYWORDS)) == expected


@pytest.mark.parametrize(("title", "description", "expected"), [
    ("Business Analyst", "We accommodate applicants at any stage of the hiring process.", "unknown"),
    ("Data Scientist", "Mentor junior data engineers and interns.", "unknown"),
    ("Data Scientist", "Internship or co-op experience is an asset.", "unknown"),
    ("Data Engineer", "This entry level role requires 5 years of experience.", "unknown"),
    ("Data Engineer", "This is a 4- to 8-month or 12-month hybrid co-op/internship role.", "internship"),
    ("Business Analyst", "Job Type: Student/Coop (Fixed Term)", "internship"),
    ("Data Analyst", "Seniority Level: Entry level", "entry_level"),
    ("Data Analyst", "Our program offers new graduates a rotation.", "new_grad"),
    ("Jr. Data Analyst", None, "entry_level"),
    ("Stagiaire, analyste de données", None, "internship"),
    ("Stage - Data Analyst", None, "internship"),
    ("Finance Student, Winter 2027", None, "internship"),
    ("Data Analyst, Student Services", None, "unknown"),
    ("Early Stage Data Analyst", None, "unknown"),
])
def test_career_level_needs_wording_about_the_job_itself(title, description, expected):
    assert classify_one_career_level(title, description)[0] == expected


def test_security_operations_are_not_business_operations():
    assert classify_role_title_details("Cybersecurity Operations Analyst Intern")[0] == "cybersecurity_analyst"
    assert classify_role_title_details("Operations Analyst Intern")[0] == "operations_analyst"


@pytest.mark.parametrize(("title", "role"), [
    ("Junior Power BI Analyst", "bi_analyst"),
    ("Product Analytics Intern", "product_analyst"),
    ("Product Marketing Intern", "other"),
])
def test_bi_and_product_titles_with_other_wordings(title, role):
    assert classify_role_title(title) == role


def test_other_wordings_belong_to_searched_roles():
    assert set(ALTERNATIVE_ROLE_QUERIES) < set(ROLE_QUERIES)


@pytest.mark.parametrize(("description", "years"), [
    ("0–1.5 years of experience in business analysis", 0),
    ("2.5+ years of experience", 2),
    ("3-5 years of relevant experience", 3),
    ("Already spent 4 years in college", None),
])
def test_experience_years_read_decimals_and_ignore_schooling(description, years):
    found = extract_experience_years(description)
    assert (None if pd.isna(found) else found) == years


@pytest.mark.parametrize(("description", "expected"), [
    ("Azure, R, AWS", {"r", "azure", "aws"}),
    ("Python and/or R", {"python", "r"}),
    ("R&D team led by R. Smith; R & D budget", set()),
    ("MySQL, Google Cloud, PowerPoint and Jira", {"sql", "gcp", "powerpoint", "jira"}),
])
def test_skill_names_in_lists_and_product_names(description, expected):
    assert set(extract_skills(description, MARKET_SKILLS_KEYWORDS)) == expected


@pytest.mark.parametrize(("description", "expected"), [
    ("Able to navigate and excel in a rapidly evolving team", set()),
    ("A place where you can excel. Spark new ideas!", set()),
    ("SQL and Excel. Advanced excel, python; Excel at an advanced level", {"sql", "excel", "python"}),
    ("Apache Spark and Azure", {"spark", "azure"}),
])
def test_everyday_words_are_not_tools(description, expected):
    assert set(extract_skills(description, MARKET_SKILLS_KEYWORDS)) == expected


@pytest.mark.parametrize(('title', 'description', 'expected'), [
    ('Early Career Data Analyst', 'Analyze data.', 'new_grad'),
    ('Financial Analyst - Rotational Program', 'Analyze data.', 'new_grad'),
    ('Financial Analyst', 'Join our two-year finance rotational program.', 'new_grad'),
    ('Financial Analyst Intern, Rotational Program', 'Analyze data.', 'internship'),
    ('Financial Analyst', 'You will support a rotational program for leaders.', 'unknown'),
])
def test_graduate_program_wording_marks_a_new_grad_job(title, description, expected):
    assert classify_one_career_level(title, description)[0] == expected
