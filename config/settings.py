from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / 'data' / 'raw'

ROLE_QUERIES = {
    'data_analyst': 'data analyst',
    'business_analyst': 'business analyst',
    'data_scientist': 'data scientist',
    'data_engineer': '"data engineer" OR "etl developer"',
    'financial_risk_analyst': '"financial analyst" OR "finance analyst" OR "risk analyst" OR "credit risk analyst" OR "risk analytics"',
    'software_developer': '"software developer" OR "software engineer" OR "application developer" OR "software intern" OR "junior developer"',
    'web_developer': '"web developer" OR "front end developer" OR "frontend developer"',
    'actuarial_analyst': '"actuarial analyst" OR "actuarial"',
    'statistical_analyst': '"statistical analyst" OR "statistician" OR "biostatistician" OR "statistics"',
    'cybersecurity_analyst': '"cybersecurity analyst" OR "information security analyst" OR "security analyst"',
    'it_support': '"it support" OR "help desk" OR "technical support" OR "service desk" OR "it analyst" OR "information technology"',
}
# These roles found too few student postings and are no longer searched. Published postings stay,
# and a posting that another search finds is still classified.
RETIRED_ROLE_QUERIES = {
    'bi_analyst': '"bi analyst" OR "business intelligence analyst" OR "reporting analyst"',
    'product_analyst': '"product analyst" OR "product insights analyst" OR "product analytics analyst"',
    'operations_analyst': '"operations analyst" OR "operational analyst" OR "operations analytics analyst"',
}

CAREER_LEVEL_QUERIES = {
    'internship': '"internship" OR "intern" OR "co-op"',
    'new_grad': '"new grad" OR "new graduate" OR "recent graduate" OR "early career" OR "rotational program"',
    'entry_level': '"entry level" OR "junior"',
}
# Rounds collected before 2027 used this wording; their saved results must stay usable.
EARLIER_LEVEL_QUERIES = {'new_grad': '"new grad" OR "new graduate" OR "recent graduate"'}


def _search_matrix(role_ids) -> list[dict]:
    queries = {**ROLE_QUERIES, **RETIRED_ROLE_QUERIES}
    return [{
        'role_family': role_id,
        'search_level': career_level,
        'role_query': queries[role_id],
        'query': f'({queries[role_id]}) AND ({level_query})',
    }
        for role_id in role_ids
        for career_level, level_query in CAREER_LEVEL_QUERIES.items()
    ]


# The website approves each version by its exact role and level pairs. An earlier version
# stays here because saved rounds and published releases still refer to it.
QUERY_CONFIG_VERSION = 'jsearch-role-career-matrix-v2'
QUERY_MATRICES = {
    'jsearch-role-career-matrix-v1': _search_matrix((
        'data_analyst', 'business_analyst', 'bi_analyst', 'data_scientist', 'data_engineer',
        'product_analyst', 'operations_analyst', 'financial_risk_analyst',
    )),
    QUERY_CONFIG_VERSION: _search_matrix(ROLE_QUERIES),
}
SEARCH_QUERIES = QUERY_MATRICES[QUERY_CONFIG_VERSION]

# Other wordings for roles with few postings. They use requests left over after the 33
# searches, in place of a second page, which rarely finds a new posting.
ALTERNATIVE_ROLE_QUERIES = {
    'data_scientist': '"data science" OR "machine learning" OR "artificial intelligence" OR "applied scientist"',
    'data_analyst': '"data analytics" OR "business analytics" OR "analytics analyst"',
    'business_analyst': '"business systems analyst" OR "business process analyst" OR "business analysis"',
}

# Commits of this repository that the website pins: the contract with eight roles, and the
# first one that also accepts the roles below.
EARLIER_CONTRACT = 'bcfec50bcd0b1852560996e13cd4fb15c4effa6f'
NEW_ROLE_CONTRACT = 'b368a95169febc55520a119abbb6dd7aee1c127c'
# These roles are matched after the other roles, so a title that names both keeps its earlier role.
# The first role that matches a title wins, so the general software role comes last.
NEW_ROLE_KEYWORDS = {
    'actuarial_analyst': ['actuarial', 'actuary', 'actuaire', 'actuariat'],
    'statistical_analyst': ['statistical', 'statistician', 'biostatistician', 'biostatistics', 'statisticien'],
    'cybersecurity_analyst': ['cybersecurity', 'cyber security', 'information security', 'it security',
                              'security analyst', 'security operations', 'soc analyst', 'threat intelligence',
                              'cybersécurité'],
    'it_support': ['it support', 'help desk', 'helpdesk', 'service desk', 'technical support', 'desktop support',
                   'it technician', 'user support', 'soutien informatique', 'support informatique'],
    'web_developer': ['web developer', 'web development', 'front end', 'frontend', 'développeur web'],
    'software_developer': ['software developer', 'software development', 'software engineer', 'software engineering',
                           'application developer', 'applications developer', 'back end', 'backend', 'full stack',
                           'fullstack', 'programmer analyst', 'java developer', 'python developer', 'net developer',
                           'mobile developer', 'ios developer', 'android developer', 'développeur logiciel'],
}

# A store or a loader also has a front end, so these words need a word about software beside them.
LAYER_KEYWORDS = {'front end', 'back end'}
LAYER_TITLE_PATTERN = (
    r'\b(?:developers?|development|engineers?|engineering(?! design)|programmers?|software|web|ui|ux|react|angular'
    r'|javascript|java|python|full stack|développeu(?:r|se))\b'
)

# Student titles often name only the field ("Software Intern", "IT Co-op"). These patterns run last,
# and only when the title also states an internship, new-graduate or entry-level position.
_LEVEL_WORD = r'(?:internships?|interns?|co op|coop|students?|stagiaire|stage|new grad(?:uate)?|junior|jr|entry level)'
STUDENT_TITLE_PATTERNS = {
    'data_scientist': r'\b(?:machine learning|deep learning|artificial intelligence|computer vision|ai ml|ml engineer'
                      rf'|(?:ai|ml) (?:\w+ )?(?:engineer|engineering|developer|specialist|scientist|research|researcher)'
                      rf'|(?:ai|ml) {_LEVEL_WORD}|{_LEVEL_WORD} (?:ai|ml))\b',
    'statistical_analyst': r'\bstatistics\b(?! canada)',
    'it_support': r'\b(?:information technology|it (?:analyst|specialist|operations|infrastructure|and|services?)'
                  rf'|it {_LEVEL_WORD}|{_LEVEL_WORD} it)\b',
    'software_developer': rf'\b(?:software {_LEVEL_WORD}|{_LEVEL_WORD} software'
                          rf'|(?:{_LEVEL_WORD}|computer|game|application) programmer|programmer {_LEVEL_WORD}'
                          rf'|(?:{_LEVEL_WORD}|game|cloud|salesforce|react|javascript|php|embedded|firmware) developer'
                          rf'|developer (?:devops|{_LEVEL_WORD}))\b',
}
STUDENT_TITLE_EXCLUSIONS = (
    r'\b(?:sales|marketing|recruit(?:er|ers|ment|ing)|communications?|relations|policy|legal|ethics|governance|audit'
    r'|tutor|teacher|instructor|trainer|annotator|writer|test|tester|testing|qa|quality|cnc|plc|recreation|aquatics?'
    r'|project manager|product manager|product owner|business (?:intelligence|developer|development)|bi'
    r'|(?:curriculum|content|course|training|property|land|real estate|product|community) developer)\b'
)

# Official statistics cover market size by region, so these searches only need enough
# student postings per role: two thirds target Toronto and the rest stay nationwide.
PRIMARY_LOCATION = 'Toronto'
EARLIER_LOCATIONS = ('Vancouver', 'Montreal')  # Rounds collected before 2027 may contain them.


def located_query(query: str, location: str | None) -> str:
    return f'{query} in {location}' if location else query


def weekly_search_queries(day: date) -> list[dict]:
    '''Return the searches with the locations scheduled for the week of day.'''
    week = (day.toordinal() - 1) // 7
    scheduled = []
    for number, task in enumerate(SEARCH_QUERIES):
        location = None if (week + number) % 3 == 0 else PRIMARY_LOCATION
        scheduled.append({**task, 'query': located_query(task['query'], location)})
    return scheduled


COUNTRY = 'ca'
DATE_POST = 'month'

FINANCIAL_RISK_SUBTYPE_KEYWORDS = {
    'financial_analysis': [
        'financial analyst',
        'finance analyst',
        'financial reporting analyst',
        'financial planning analyst',
        'investment analyst',
        'portfolio analyst',
        'treasury analyst',
        'equity research analyst',
        'analyste financier',
    ],
    'risk_analysis': [
        'risk analyst',
        'risk analytics analyst',
        'risk analytics',
        'credit risk analyst',
        'market risk analyst',
        'portfolio risk analyst',
        'portfolio risk data ai analyst',
        'portfolio risk data analyst',
        'climate risk analyst',
        'climate risk analytics',
        'operational risk analyst',
    ],
}

ROLE_KEYWORDS = {
    'data_analyst': ['data analyst',
                     'junior data analyst',
                     'data analytics analyst',
                     'analyste de données',
                     ],
    'business_analyst': ['business analyst',
                         'junior business analyst',
                         'business system analyst',
                         'business systems analyst',
                         'business process analyst',
                         "analyste d'affaires",
                         'analyst product management',
                         ],
    'bi_analyst': ['bi analyst',
                   'business intelligence analyst',
                   'reporting analyst',
                   'analyst business intelligence',
                   'analyste bi',
                   'power bi analyst',
                   'analyste intelligence',
                   ],
    'data_scientist': ['data scientist',
                       'junior data scientist',
                       'applied data scientist',
                       'data science',
                       'machine learning scientist',
                       'scientifique de données',
                       ],
    'data_engineer': ['data engineer',
                      'junior data engineer',
                      'analytics engineer',
                      'etl developer',
                      'data integration developer',
                      'data engineering developer',
                      'data engineering',
                      'data platform engineer',
                      'software engineer data',
                      'ingénieur de données',
                      ],
    'product_analyst': ['product analyst',
                        'product insights analyst',
                        'product analytics analyst',
                        'product management analyst',
                        ],
    'operations_analyst': ['operations analyst',
                            'operational analyst',
                            'operations analytics analyst',
                            ],
    'financial_risk_analyst': [
        keyword
        for keywords in FINANCIAL_RISK_SUBTYPE_KEYWORDS.values()
        for keyword in keywords
    ],
}

# Student postings often name a field instead of a role. These keywords count only
# when the title also states an internship, new-graduate or entry-level position.
STUDENT_FIELD_KEYWORDS = {
    'data_analyst': ['data analytics', 'business analytics'],
    'business_analyst': ['business analysis'],
    'bi_analyst': ['business intelligence', 'bi co op', 'bi intern', 'bi internship'],
    'operations_analyst': ['operations analytics'],
    'product_analyst': ['product analytics'],
}
STUDENT_FIELD_EXCLUSIONS = ['developer', 'product owner', 'sales', 'marketing', 'recruiter', 'recruitment']

ROLE_KEYWORD_EXCLUSIONS = {
    'bi_analyst': ['financial reporting analyst', 'climate risk analytics'],
    'operations_analyst': ['security operations', 'cybersecurity', 'cyber security'],
}


ADJACENT_ROLE_KEYWORDS = {
    'marketing_analyst': ['marketing analyst'],
    'insight_analyst': ['insight analyst'],
}

OUTSIDE_ROLE_KEYWORDS = [
    'data entry',
    'business development',
    'communication',
    'communications',
    'stagiaire en communications',
    'investment banking analyst',
    'credit analyst',
    'actuarial analyst',
    'threat intelligence analyst',
    'competitive intelligence analyst',
    'hvac',
    'analog ic layout',
    'manufacturing design engineer',
]

CORE_ROLE_FAMILIES = set(ROLE_KEYWORDS) | set(NEW_ROLE_KEYWORDS)
ROLE_SUBTYPES = {'financial_analysis', 'risk_analysis'}
ROLE_REVIEW_LABELS = {
    'hybrid',
    'adjacent_hybrid',
    'other',
}
EXCLUDED_ROLE_LABELS = {'outside_scope'}
ALLOWED_ROLE_FAMILIES = (
    CORE_ROLE_FAMILIES | ROLE_REVIEW_LABELS | EXCLUDED_ROLE_LABELS
)

CAREER_LEVEL_KEYWORDS = {
    'internship': ['internship',
                   'internships',
                   'intern',
                   'interns',
                   'co-op',
                   'coop',
                   'student position',
                   'student opportunity',
                   'student opportunities',
                   'stagiaire',
                   ],
    'new_grad': ['new grad',
                 'new graduate',
                 'recent graduate',
                 'graduate programme',
                 'campus hire',
                 'campus recruitment',
                 'early career',
                 'rotational program',
                 ],
    'entry_level': ['entry level',
                    'entry-level',
                    'junior',
                    'jr',
                    ],
}
# "Student" and the French "stage" name a level only in some positions of a title.
INTERNSHIP_TITLE_PATTERN = (
    r'^stage\b|\bstage$|\bstage (?:en|d|de|été|hiver|automne)\b'
    r'|\bstudents?\b(?! (?:services?|success|affairs|information|systems?|financial|housing|records?'
    r'|life|recruitment|experience|engagement|enrol\w*|loans?|aid|support|learning)\b)'
)

CORE_CAREER_LEVELS = set(CAREER_LEVEL_KEYWORDS)
CAREER_LEVEL_REVIEW_LABELS = {
    'unknown',
    'potential_senior',
}
ALLOWED_CAREER_LEVELS = CORE_CAREER_LEVELS | CAREER_LEVEL_REVIEW_LABELS
LIST_COLUMNS = [
    'technical_skills',
    'soft_skills',
    'accepted_majors',
    'language_requirements',
]

# A description also mentions levels in passing ("at any stage of hiring", "mentor junior
# engineers", "internship experience is an asset"). These patterns match only wording that
# describes the job itself, in text whose punctuation has been replaced by spaces.
_WORK_TERM = r'(?:internship|intern|co op|coop)'
CAREER_LEVEL_DESCRIPTION_PATTERNS = {
    'internship': [
        rf'(?:this|the)(?: \w+){{0,14}} {_WORK_TERM} (?:role|position|opportunity|term|placement)',
        rf'(?:this|the|your) {_WORK_TERM}(?! (?:experience|students?|team|programs?))',
        rf'(?:job|position|employment) type (?:\w+ )?(?:student|stage|{_WORK_TERM})',
        r'(?:analyst|scientist|engineer|analytics|science|engineering|summer|student) (?:intern|co op|coop)',
        r'student (?:position|opportunity)',
        r'currently enrolled',
        r'returning to school',
        r'stagiaire',
    ],
    'new_grad': [
        r'new grad(?:uate)?s?',
        r'recent graduates?',
        r'graduate (?:role|rotational program|programme)',
        r'(?:this|our)(?: \w+){0,4} rotational program',
        r'campus (?:hire|recruitment)',
        r'early career (?:program|professional|role|position|opportunity|talent)s?',
        r'jeune diplômé',
    ],
    'entry_level': [
        r'entry level',
        r'junior (?:position|role|level)',
        r'niveau débutant',
    ],
}
# Wording in a description cannot outweigh a stated requirement of this many years.
EXPERIENCED_YEARS = 3

API_FIELDS = [
    'job_id',
    'job_title',
    'employer_name',
    'job_state',
    'job_country',
    'job_city',
    'job_latitude',
    'job_longitude',
    'job_employment_type',
    'job_is_remote',
    'job_posted_at_datetime_utc',
    'job_description',
    'job_apply_link',
    'job_min_salary',
    'job_max_salary',
    'job_salary_currency',
    'job_salary_period',
]

TRACKING_FIELDS = [
    'source',
    'source_job_id',
    'role_family',
    'role_query',
    'search_level',
    'search_query',
    'page_number',
    'collected_at_utc'
]

OUTPUT = API_FIELDS + TRACKING_FIELDS

SENIORITY_EXCLUDE_KEYWORDS = [
    'senior',
    'sr.',
    'sr',
    'lead',
    'manager',
    'director',
    'principal',
    'staff',
    'head',
]

START_PAGE = 1
MAX_PAGES = 1
REQUEST_DELAY_SECONDS = 1

PROVINCE_MAP = {
    'ALBERTA': 'AB',
    'BRITISH COLUMBIA': 'BC',
    'MANITOBA': 'MB',
    'NEW BRUNSWICK': 'NB',
    'NEWFOUNDLAND AND LABRADOR': 'NL',
    'NOVA SCOTIA': 'NS',
    'NUNAVUT': 'NU',
    'NORTHWEST TERRITORIES': 'NT',
    'ONTARIO': 'ON',
    'PRINCE EDWARD ISLAND': 'PE',
    'QUEBEC': 'QC',
    'SASKATCHEWAN': 'SK',
    'YUKON': 'YT',
}

VALID_CANADIAN_PROVINCES = {
    'AB',
    'BC',
    'MB',
    'NB',
    'NL',
    'NU',
    'NS',
    'NT',
    'ON',
    'PE',
    'QC',
    'SK',
    'YT',
}

CITY_NAME_MAP = {
    'Montréal': 'Montreal',
    'Montréal-Ouest': 'Montreal-Ouest',
    'Toronto On': 'Toronto',
}

# Accents, hyphens and capitals are ignored when these lists are matched.
MONTREAL_METRO_CITIES = [
    'Montreal', 'Greater Montreal', 'Montreal-Ouest', 'Montreal West', 'Montreal-Est', 'Montreal East',
    'Mont-Royal', 'Mount Royal', 'Westmount', 'Hampstead', 'Cote-Saint-Luc', 'Dorval', 'Pointe-Claire',
    'Kirkland', 'Beaconsfield', 'Dollard-des-Ormeaux',
    'Ville-Marie', 'Saint-Laurent', 'LaSalle', 'Lachine', 'Verdun', 'Saint-Leonard', 'Anjou',
    'Laval', 'Longueuil', 'Saint-Hubert', 'Brossard', 'Boucherville', 'Saint-Lambert',
    'Saint-Bruno-de-Montarville', 'Saint-Bruno', 'La Prairie', 'Candiac', 'Chateauguay', 'Terrebonne',
    'Repentigny', 'Blainville', 'Boisbriand', 'Mirabel', 'Saint-Eustache', 'Vaudreuil-Dorion',
]

TORONTO_GTA_CITIES = [
    'Toronto', 'Old Toronto', 'Downtown Toronto', 'Greater Toronto Area',
    'Scarborough', 'North York', 'East York', 'Etobicoke', 'York',
    'Mississauga', 'Brampton', 'Caledon',
    'Markham', 'Thornhill', 'Unionville', 'Vaughan', 'Concord', 'Woodbridge', 'Maple', 'Richmond Hill', 'Aurora',
    'Newmarket', 'King', 'King City', 'Stouffville', 'Whitchurch-Stouffville', 'East Gwillimbury', 'Georgina',
    'Oakville', 'Burlington', 'Milton', 'Halton Hills', 'Georgetown',
    'Pickering', 'Ajax', 'Whitby', 'Oshawa', 'Clarington', 'Bowmanville', 'Uxbridge',
]

# Places that identify a region when they appear in a title or job link. Names that are also
# ordinary words, technologies or other cities (York, Maple, Ajax, London) are left out.
STATED_PLACES = {
    'Toronto GTA': [
        'Toronto', 'Scarborough', 'North York', 'Etobicoke', 'Mississauga', 'Brampton', 'Markham', 'Thornhill',
        'Vaughan', 'Richmond Hill', 'Newmarket', 'Oakville', 'Halton Hills', 'Pickering', 'Whitby', 'Oshawa',
    ],
    'Montreal Metro': ['Montreal', 'Laval', 'Longueuil', 'Brossard'],
    'Other Canada': [
        'Ottawa', 'Kitchener', 'Waterloo', 'Guelph', 'Vancouver', 'Burnaby', 'Kelowna', 'Abbotsford', 'Calgary',
        'Edmonton', 'Winnipeg', 'Saskatoon', 'Regina', 'Halifax', 'Fredericton', 'Moncton', 'Gatineau',
        'Quebec City', 'British Columbia', 'Alberta', 'Manitoba', 'Saskatchewan', 'Nova Scotia', 'New Brunswick',
    ],
}

# JSearch labels that mean one of the types below.
EMPLOYMENT_TYPE_MAP = {
    'Contractor': 'Contract',
    'Full-time and Internship': 'Internship',
    'Part-time and Internship': 'Internship',
    'Full-time and Part-time': 'Full-time',
    'Full-time and Contractor': 'Full-time',
}

JOB_EMPLOYMENT = [
    'Full-time',
    'Internship',
    'Part-time',
    'Contract',
]

MIN_DESCRIPTION_LENGTH = 500

OLD_POSTING_DAYS = 35


TECHNICAL_SKILLS_KEYWORDS = {
    'python': ['python', 'py'],
    'r': ['r programming', 'r language'],
    'sql': ['sql', 'structured query language'],
    'excel': ['excel', 'microsoft excel'],
    'tableau': ['tableau'],
    'power_bi': ['power bi', 'microsoft power bi', 'powerbi'],
    'pandas': ['pandas'],
    'numpy': ['numpy'],
    'matplotlib': ['matplotlib'],
    'scikit_learn': ['scikit-learn', 'sklearn'],
    'tensorflow': ['tensorflow'],
    'pytorch': ['pytorch', 'torch'],
    'spark': ['apache spark', 'spark', 'pyspark'],
    'aws': ['aws', 'amazon web services'],
    'azure': ['azure', 'microsoft azure'],
    'gcp': ['google cloud platform', 'gcp'],
    'snowflake': ['snowflake'],
    'databricks': ['databricks'],
    'git': ['git', 'github', 'gitlab'],
}

# Job descriptions are matched by whole words. Instagram extraction matches substrings,
# so it keeps the shorter list above.
# Everyday uses of words that are also tool names: "excel in your role", "spark new ideas".
ORDINARY_TOOL_WORDS = (
    r"\b(?:can|will|to|you|and|who)\s+excel(?=\s+(?:in|at|as|within|under|both)\b)"
    r"|\b(?:can|will|to|you)\s+excel(?=\s*[.!,])"
    r"|\b[Ss][Pp][Aa][Rr][Kk]\s+(?=(?:your|a|an|the|some|new|joy|change|ideas?|interest|curiosity|creativity"
    r"|conversations?|excitement|inspiration|innovation|connections?|(?:long-)?lasting|friendships?)\b)"
)

MARKET_SKILLS_KEYWORDS = {
    **TECHNICAL_SKILLS_KEYWORDS,
    'r': ['r programming', 'r language', 'r studio', 'rstudio', 'r shiny', 'tidyverse', 'ggplot2',
          'python r', 'r python', 'python or r', 'r or python', 'python and r', 'r and python',
          'sql r', 'r sql', 'sql or r', 'r or sql', 'sql and r', 'r and sql', 'sas r', 'r sas',
          'sas or r', 'r or sas', 'sas and r', 'r and sas', 'r matlab', 'matlab r', 'r stata', 'stata r',
          'r spss', 'spss r', 'r excel', 'excel r', 'r tableau', 'tableau r'],
    'java': ['java'],
    'javascript': ['javascript', 'ecmascript'],
    'typescript': ['typescript'],
    'sql': [*TECHNICAL_SKILLS_KEYWORDS['sql'], 'mysql', 'postgresql', 'postgres'],
    'gcp': [*TECHNICAL_SKILLS_KEYWORDS['gcp'], 'google cloud'],
    'powerpoint': ['powerpoint'],
    'jira': ['jira'],
    'etl': ['etl', 'elt'],
    'airflow': ['airflow'],
    'dbt': ['dbt'],
    'bigquery': ['bigquery'],
    'react': ['reactjs', 'react js', 'react native', 'javascript react', 'typescript react', 'react typescript',
              'react javascript', 'react angular', 'angular react', 'react vue', 'react node', 'react redux'],
    'node_js': ['node.js', 'nodejs'],
    'html_css': ['html', 'html5', 'css', 'css3'],
    'cpp': ['c++'],
    'csharp': ['c#'],
    'dotnet': ['.net', 'asp.net'],
    'linux': ['linux', 'unix'],
    'docker': ['docker'],
    'kubernetes': ['kubernetes', 'k8s'],
    'rest_api': ['rest api', 'rest apis', 'restful'],
    'sas': ['sas'],
    'stata': ['stata'],
    'spss': ['spss'],
    'matlab': ['matlab'],
    'vba': ['vba', 'visual basic for applications'],
    'actuarial_exams': ['actuarial exam', 'actuarial exams', 'exam p', 'exam fm', 'society of actuaries',
                        'casualty actuarial society'],
    'siem': ['siem', 'splunk'],
    'active_directory': ['active directory'],
    'tcp_ip': ['tcp/ip'],
}

SOFT_SKILL_KEYWORDS = {
    'communication': ['communication skills', 'communicate effectively', 'written communication',
                      'verbal communication', 'communication skill'],
    'teamwork': ['teamwork', 'collaboration', 'collaborative', 'team player', 'cross-functional team'],
    'problem_solving': ['problem solving', 'analytical thinking', 'critical thinking'],
    'attention_to_detail': ['attention to detail', 'detail-oriented', 'meticulous'],
    'time_management': ['time management', 'prioritization', ',manage multiple priorities'],
    'stakeholder_management': ['stakeholder management', 'stakeholder engagement', 'manage stakeholders',
                               'work with stakeholders'],
    'presentation': ['presentation skills', 'present effectively', 'public speaking', 'present findings',
                     'communicate insights'],
}

LANGUAGE_KEYWORDS = {
    'english': [
        'english',
        'anglais',
    ],
    'french': [
        'french',
        'français',
        'francais',
        'fran?ais',
        'français requis',
        'french required',
    ],
    'spanish': ['spanish', 'espagnol'],
    'mandarin': ['mandarin', 'chinese mandarin'],
    'cantonese': ['cantonese'],
    'punjabi': ['punjabi'],
    'hindi': ['hindi'],
    'arabic': ['arabic', 'arabe'],
    'japanese': ['japanese'],
    'korean': ['korean'],
    'portuguese': ['portuguese'],
    'italian': ['italian'],
    'german': ['german'],
    'russian': ['russian'],
    'ukrainian': ['ukrainian'],
    'latvian': ['latvian'],
    'odia': ['odia'],
    'bilingual': [
        'bilingual',
        'bilingualism',
        'fluently bilingual',
        'english and french',
        'french and english',
        'anglais et français',
        'français et anglais',
    ],
}

MAJOR_KEYWORDS = {
    'computer_science': [
        'computer science', 'computing science', 'computer sciences',
        'software engineering', 'information technology', 'information systems',
    ],
    'statistics': ['statistics', 'statistical science'],
    'mathematics': ['mathematics', 'applied mathematics'],
    'data_science': [
        'data science', 'data analytics', 'data-related', 'data related',
        'analytics', 'artificial intelligence', 'ai',
    ],
    'engineering': [
        'engineering', 'industrial engineering', 'computer engineering',
        'electrical engineering', 'systems engineering',
    ],
    'business': [
        'business', 'business administration', 'business management',
        'business analytics', 'accounting', 'commerce', 'mba',
    ],
    'management': [
        'management', 'management science', 'management studies',
        'management information systems',
    ],
    'economics': ['economics', 'econometrics'],
    'finance': [
        'finance', 'financial engineering', 'financial mathematics',
        'financial analytics',
    ],
}

EDUCATION_CONTEXT_KEYWORDS = [
    'degree in',
    'degree',
    'bachelor',
    'bachelor\'s',
    'undergraduate',
    'master',
    'master\'s',
    'phd',
    'college',
    'university',
    'post-secondary',
    'master',
    'field of study',
    'educational background',
    'academic background',
    'diploma in',
]

NUMBER_WORDS = {
    'zero': 0,
    'one': 1,
    'two': 2,
    'three': 3,
    'four': 4,
    'five': 5,
    'six': 6,
    'seven': 7,
    'eight': 8,
    'nine': 9,
    'ten': 10,
}

EXPERIENCE_YEARS_PATTERN = (
    r'(?<![\d.])\b(?:(?:a\s+)?minimum\s+of\s+|at\s+least\s+)?'
    r'(?P<min_years>\d+(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten)'
    r'(?:\s*(?:-|–|—|to)\s*'
    r'(?P<max_years>\d+(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten))?'
    r'\s*\+?\s*(?:years?|yrs?)\b'
    r'(?:\s*(?:of\s+)?'
    r'(?:relevant\s+|professional\s+|work\s+|industry\s+|related\s+)?'
    r'experience\b|\s+(?:as|in)\b(?!\s+(?:college|university|school|business)\b))'
)

NO_EXPERIENCE_PATTERN = (
    r'\b(?:no|zero)\s+'
    r'(?:(?:prior|previous|professional|work|relevant)\s+)*'
    r'experience\s+'
    r'(?:is\s+)?'
    r'(?:required|necessary|needed)\b'
    r'|'
    r'\b(?:prior|previous)\s+experience\s+'
    r'(?:is\s+)?not\s+'
    r'(?:required|necessary|needed)\b'
)

MAJOR_GROUPS = {
    'Computing and Data': {'computer_science', 'data_science'},
    'Mathematics and Statistics': {'mathematics', 'statistics'},
    'Engineering': {'engineering'},
    'Business and Management': {'business', 'management', 'finance', 'economics'}
}