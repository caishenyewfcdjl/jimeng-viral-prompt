"""Immutable candidate/validated learning snapshots with explicit activation and rollback."""
import argparse
import hashlib
import json
from pathlib import Path

from sync_case import read_json, save_json, state_lock

CONTRACT = ['brand_only_dialogue', 'original_shots_and_performance', 'no_overlay_text', 'minimal_product_use_adaptation']


def snapshot(root, report, evaluation=None):
    """Evaluation is supplied by a trusted maintainer/Agent; this is not a semantic judge."""
    if not isinstance(report.get('candidates'), list):
        raise ValueError('Expected a learning report')
    value = dict(schema_version=1, report=report, status='candidate', protected_contract=CONTRACT)
    if evaluation is not None:
        if evaluation.get('verdict') != 'pass' or evaluation.get('protected_contract') != CONTRACT:
            raise ValueError('Protected contract failed or incomplete')
        rows = evaluation.get('comparisons', [])
        # Holdouts and independent genres are necessary; structural tests are not comparisons.
        if not isinstance(rows, list) or len(rows) < 2:
            raise ValueError('At least two evidence-linked held-out comparisons required')
        cases, genres = set(), set()
        for row in rows:
            if row.get('held_out') is not True or row.get('regression') is not False:
                raise ValueError('Held-out results must have no observed regression')
            if not all(isinstance(row.get(k), str) and row[k].strip() for k in ('case_id', 'genre', 'before', 'after', 'conclusion')):
                raise ValueError('Comparison needs case, genre, before/after and conclusion')
            row = dict(row)
            for key in ('before', 'after'):
                row[key] = dict(sha256=hashlib.sha256(Path(row[key]).read_bytes()).hexdigest())
            cases.add(row['case_id']); genres.add(row['genre'])
        if len(cases) < 2 or len(genres) < 2:
            raise ValueError('Repeated revisions or one genre are not cross-genre validation')
        # Store digests, not private evidence paths, in version metadata.
        sanitized = json.loads(json.dumps(evaluation))
        for row in sanitized['comparisons']:
            for key in ('before', 'after'):
                row[key] = dict(sha256=hashlib.sha256(Path(row[key]).read_bytes()).hexdigest())
        value.update(status='validated', evaluation=sanitized)
    identifier = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    target = Path(root) / 'versions' / (identifier + '.json')
    with state_lock(target):
        if target.exists() and read_json(target) != value: raise ValueError('Version changed')
        if not target.exists(): save_json(target, value)
    return identifier


def activate(root, version):
    if not isinstance(version, str) or len(version) != 24 or any(c not in '0123456789abcdef' for c in version):
        raise ValueError('Invalid version')
    root = Path(root)
    value = read_json(root / 'versions' / (version + '.json'))
    if value.get('status') != 'validated':
        raise ValueError('Candidate reports cannot become active rules')
    expected = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    if version != expected: raise ValueError('Version fingerprint changed')
    pointer = root / 'active.local.json'
    with state_lock(pointer):
        state = read_json(pointer) if pointer.exists() else dict(history=[])
        if state.get('version') == version: return state
        if state.get('version'): state['history'].append(state['version'])
        state['version'] = version
        save_json(pointer, state)
    return state


def rollback(root):
    pointer = Path(root) / 'active.local.json'
    with state_lock(pointer):
        state = read_json(pointer)
        if not state.get('history'): raise ValueError('No previous validated version')
        previous = state['history'].pop()
        value = read_json(Path(root) / 'versions' / (previous + '.json'))
        expected = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        if value.get('status') != 'validated' or previous != expected:
            raise ValueError('Previous version is not intact')
        state['version'] = previous
        save_json(pointer, state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['snapshot', 'activate', 'rollback'])
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--evaluation', type=Path)
    parser.add_argument('--version')
    args = parser.parse_args()
    if args.action == 'snapshot':
        if not args.report: parser.error('--report required')
        result = dict(version=snapshot(args.root, read_json(args.report), read_json(args.evaluation) if args.evaluation else None))
    elif args.action == 'activate': result = activate(args.root, args.version)
    else: result = rollback(args.root)
    print(json.dumps(result))


if __name__ == '__main__': main()
