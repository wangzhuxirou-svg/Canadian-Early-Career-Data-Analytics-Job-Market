"""Summarize a market candidate against the exact published baseline."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
from urllib.request import Request, urlopen


PRODUCTION_SITE = 'https://utsc-career-navigator.3601167166.workers.dev'


def _load_jobs(records: object, source: str) -> dict[str, dict]:
    if not isinstance(records, list):
        raise ValueError(f'{source} must contain a list of market jobs.')

    result = {}
    for row in records:
        key = row.get('job_key') if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip() or key in result:
            raise ValueError(f'{source} contains a missing or duplicate job key.')
        result[key] = row
    return result


def _read_public_file(relative_path: str, max_bytes: int) -> bytes:
    url = f'{PRODUCTION_SITE}/{relative_path}'
    request = Request(url, headers={
        'User-Agent': 'UTSC-Market-Review/1.0',
        'Accept': 'application/json',
    })
    with urlopen(request, timeout=20) as response:
        if response.geturl() != url:
            raise ValueError('Unexpected redirect while reading the production baseline.')
        content = response.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError('Production baseline file exceeds the download limit.')
    return content


def _production_baseline() -> tuple[object, str, str]:
    metadata = json.loads(_read_public_file('deployment.json', 64 * 1024))
    version = metadata.get('datasetVersion', '')
    digest = metadata.get('bundleSha256', '')
    if (
        metadata.get('target') != 'production'
        or not re.fullmatch(r'\d+\.\d+\.\d+', version)
        or not re.fullmatch(r'[0-9a-f]{64}', digest)
    ):
        raise ValueError('Invalid production deployment metadata.')

    bundle = _read_public_file(f'releases/{version}-{digest}/bundle.json', 32 * 1024 * 1024)
    if sha256(bundle).hexdigest() != digest:
        raise ValueError('Production bundle SHA-256 does not match deployment metadata.')
    return json.loads(bundle)['market_jobs'], digest, version


def _normalized(value: object) -> str:
    if not isinstance(value, str):
        return ''
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _duplicates(jobs: dict[str, dict]) -> list[list[str]]:
    groups = defaultdict(list)
    for key, row in jobs.items():
        signature = tuple(
            _normalized(row.get(field))
            for field in ('job_title', 'employer_name', 'market_area', 'posted_date')
        )
        if all(signature):
            groups[signature].append(key)
    return sorted(sorted(keys) for keys in groups.values() if len(keys) > 1)


def _issues(path: Path) -> tuple[list[dict], list[dict]]:
    counts = Counter()
    records = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip():
            row = json.loads(line)
            issue_type = str(row.get('issue_type') or 'unspecified')
            counts[issue_type] += 1
            records.append({
                'source': row.get('source'),
                'source_job_id': row.get('source_job_id') or row.get('job_id'),
                'type': issue_type,
                'reason': row.get('issue_reason'),
            })
    return [{'type': name, 'count': counts[name]} for name in sorted(counts)], records


def summarize(baseline: Path | None, candidate: Path, issues: Path) -> dict:
    if baseline is None:
        before_records, before_hash, baseline_version = _production_baseline()
        baseline_digest_scope = 'bundle.json'
    else:
        before_bytes = baseline.read_bytes()
        before_records, before_hash = json.loads(before_bytes), sha256(before_bytes).hexdigest()
        baseline_version = None
        baseline_digest_scope = 'market_jobs.json'
    before = _load_jobs(before_records, 'Baseline market jobs')
    after_bytes = candidate.read_bytes()
    after = _load_jobs(json.loads(after_bytes), 'Candidate market jobs')
    new_keys = after.keys() - before.keys()
    absent_keys = before.keys() - after.keys()
    issue_counts, issue_records = _issues(issues)
    return {
        'baseline_sha256': before_hash,
        'baseline_digest_scope': baseline_digest_scope,
        'baseline_version': baseline_version,
        'candidate_sha256': sha256(after_bytes).hexdigest(),
        'baseline_count': len(before),
        'candidate_count': len(after),
        'added_job_keys': sorted(new_keys),
        'absent_from_candidate_job_keys': sorted(absent_keys),
        'absence_note': 'Absence from this export does not verify a posting was taken down.',
        'possible_duplicate_job_key_groups': _duplicates(after),
        'collection_issue_counts': issue_counts,
        'collection_issue_records': issue_records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    baseline = parser.add_mutually_exclusive_group(required=True)
    baseline.add_argument('--baseline', type=Path)
    baseline.add_argument('--production-baseline', action='store_true')
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--issues', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = summarize(args.baseline, args.candidate, args.issues)
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(report, file, indent=2, ensure_ascii=False)
        file.write('\n')


if __name__ == '__main__':
    main()
