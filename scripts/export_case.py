"""Export immutable local case revisions and an explicitly selected share payload."""
import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


SLUG = re.compile(r'[a-z0-9][a-z0-9_-]{0,79}\Z')
SHARE_FIELDS = ('title', 'category', 'target_model', 'prompt', 'feedback', 'observations', 'learning', 'authorized_links', 'outcome', 'skill_version', 'generation_parameters')
LEARNING_TYPES = ('prompt_change', 'candidate_rule', 'reference_update', 'regression_case', 'tooling', 'withdrawal')
SECRET = re.compile(r'(?i)(?:bearer\s+[a-z0-9._-]{12,}|gh[pousr]_[a-z0-9_]{12,}|github_pat_[a-z0-9_]+|sk-[a-z0-9_-]{16,}|(?:token|password|secret|api[_-]?key)\s*[:=]\s*["\']?[^\s"\']{8,})')
LOCAL_PATH = re.compile(r'(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|file://|\\\\[a-z0-9]|/(?:Users|home|tmp|opt|mnt|private)/)')


def validate(case):
    if not isinstance(case, dict):
        raise ValueError('Case root must be an object')
    for key in ('case_id', 'revision'):
        if not isinstance(case.get(key), str) or not SLUG.fullmatch(case[key]):
            raise ValueError(f'{key} must be a safe lowercase slug')
    for key in ('title', 'prompt', 'target_model'):
        if not isinstance(case.get(key), str) or not case[key].strip():
            raise ValueError(f'{key} must be nonempty text')
    if case.get('outcome') not in ('not_generated', 'generated_unreviewed', 'reviewed_partial', 'failed', 'mixed', 'improved', 'accepted'):
        raise ValueError('outcome must describe the observed generation state')
    observations = case.get('observations', [])
    if not isinstance(observations, list):
        raise ValueError('observations must be a list')
    for entry in observations:
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip()
                                                 for k in ('shot', 'observed', 'evidence')):
            raise ValueError('Each observation requires shot, observed and evidence text')
    learning = case.get('learning', [])
    if not isinstance(learning, list):
        raise ValueError('learning must be a list')
    for entry in learning:
        if not isinstance(entry, dict) or entry.get('type') not in LEARNING_TYPES:
            raise ValueError('Invalid learning type')
        if not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ('rule', 'evidence', 'limitations')):
            raise ValueError('Learning requires rule, evidence and limitations')
    if case['outcome'] in ('generated_unreviewed', 'reviewed_partial', 'failed', 'mixed', 'improved', 'accepted'):
        if not case.get('generated_evidence') or not observations:
            raise ValueError('Generated outcome requires generated_evidence and observations')
    if case['outcome'] == 'accepted':
        acceptance = case.get('acceptance')
        if not isinstance(acceptance, dict) or acceptance.get('basis') not in ('user_confirmed', 'authorized_criteria'):
            raise ValueError('Accepted outcome requires user confirmation or pre-authorized acceptance criteria')
        if not isinstance(acceptance.get('evidence'), str) or not acceptance['evidence'].strip():
            raise ValueError('Acceptance requires evidence of confirmation or fulfilled authorized criteria')
    links = case.get('authorized_links', [])
    if not isinstance(links, list) or any(not isinstance(u, str) or not u.startswith('https://') for u in links):
        raise ValueError('authorized_links must be an explicit HTTPS link list')


def markdown(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)


def make_payload(case, fields):
    unknown = set(fields) - set(SHARE_FIELDS)
    if unknown:
        raise ValueError('Unsupported share field')
    title = f"Case {case['case_id']} / {case['revision']}"
    if 'title' in fields:
        title = case['title']
    body = f"Case: {case['case_id']}\nRevision: {case['revision']}\n"
    for key in SHARE_FIELDS:
        if key in fields and key in case:
            body += f'\n## {key}\n\n{markdown(case[key])}\n'
    if SECRET.search(body) or LOCAL_PATH.search(body):
        raise ValueError('Selected share fields contain a credential-like value or local path; redact before exporting')
    return {'schema_version': 1, 'case_id': case['case_id'], 'revision': case['revision'],
            'title': title, 'body': body,
            'content_sha256': hashlib.sha256(body.encode('utf-8')).hexdigest(), 'attachments': []}


def export(case, destination, fields=()):
    validate(case)
    payload = make_payload(case, fields)
    parent = Path(destination).resolve() / case['case_id']
    target = parent / case['revision']
    if target.exists():
        raise ValueError('Revision already exists; use a new revision instead of overwriting evidence')
    parent.mkdir(parents=True, exist_ok=True)
    case_text = json.dumps(case, ensure_ascii=False, indent=2)
    card = f"# {case['title']}\n\nCase: {case['case_id']} / {case['revision']}\n\nOutcome: {case['outcome']}\n"
    card += '\n## Observations\n\n' + markdown(case.get('observations', []))
    card += '\n\n## Learning\n\n' + markdown(case.get('learning', [])) + '\n'
    # No source media or arbitrary source files are copied into the export.
    with tempfile.TemporaryDirectory(prefix='.case-', dir=parent) as temp:
        staging = Path(temp) / 'revision'
        staging.mkdir()
        (staging / 'case.json').write_text(case_text, encoding='utf-8')
        (staging / 'learning.md').write_text(card, encoding='utf-8')
        (staging / 'share-payload.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        (staging / 'manifest.json').write_text(json.dumps({
            'schema_version': 1, 'case_sha256': hashlib.sha256(case_text.encode('utf-8')).hexdigest(),
            'share_fields': sorted(set(fields)), 'shared_body_sha256': payload['content_sha256'],
            'media_included': False}, indent=2), encoding='utf-8')
        os.rename(staging, target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--share-field', choices=SHARE_FIELDS, action='append', default=[])
    args = parser.parse_args()
    try:
        case = json.loads(args.input.read_text(encoding='utf-8-sig'))
        path = export(case, args.output, args.share_field)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'Export failed: {exc}\n')
    print(json.dumps({'directory': str(path), 'uploaded': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
