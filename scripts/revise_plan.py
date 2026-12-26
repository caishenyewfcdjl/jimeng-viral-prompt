"""Apply declared leaf changes to a frozen plan; no semantic approval or upload."""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path

from prompt_contract import check, render


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key: ' + key)
        result[key] = value
    return result


def _constant(value):
    raise ValueError('non-finite JSON value: ' + value)


def loads(raw):
    value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_object,
                       parse_constant=_constant)
    _finite(value)
    return value


def _finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('non-finite JSON number')
    if isinstance(value, dict):
        for child in value.values():
            _finite(child)
    elif isinstance(value, list):
        for child in value:
            _finite(child)


def _same(a, b):
    return type(a) is type(b) and a == b


def _parent(root, path):
    if not isinstance(path, list) or not path:
        raise ValueError('path must be a nonempty array')
    current = root
    for part in path:
        if isinstance(current, dict):
            if not isinstance(part, str) or part not in current:
                raise ValueError('unknown dictionary path')
        elif isinstance(current, list):
            if type(part) is not int or not 0 <= part < len(current):
                raise ValueError('list path requires an existing nonnegative integer index')
        else:
            raise ValueError('path traverses a scalar')
        parent, key = current, part
        current = current[part]
    if isinstance(current, (list, dict)):
        raise ValueError('only existing scalar leaves may change')
    return parent, key, current


def revise(raw, patch):
    """Return (new plan, receipt); request/feedback quotes are unverified declarations."""
    plan = loads(raw)
    if not isinstance(plan, dict) or not isinstance(patch, dict):
        raise ValueError('plan and patch must be objects')
    _finite(patch)
    errors, _ = check(plan)
    if errors:
        raise ValueError('invalid base plan: ' + '\n'.join(errors))
    if patch.get('base_sha256') != digest(raw):
        raise ValueError('stale or incorrect base_sha256')
    changes = patch.get('changes')
    if not isinstance(changes, list) or not changes:
        raise ValueError('changes must be a nonempty list')
    result, touched, audit = copy.deepcopy(plan), [], []
    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            raise ValueError(f'change[{i}] must be an object')
        path = change.get('path')
        # Resolve against the original so a preceding edit cannot create a new scope.
        _, _, original = _parent(plan, path)
        parent, key, _ = _parent(result, path)
        frozen = tuple(path)
        if any(frozen[:len(p)] == p or p[:len(frozen)] == frozen for p in touched):
            raise ValueError('duplicate or overlapping change path')
        if 'before' not in change or not _same(original, change['before']):
            raise ValueError('before does not exactly match the base leaf')
        if 'after' not in change or isinstance(change['after'], (dict, list)):
            raise ValueError('after must be a JSON scalar')
        if _same(original, change['after']):
            raise ValueError('no-op change')
        if not isinstance(change.get('reason'), str) or not change['reason'].strip():
            raise ValueError('reason required')
        kind = change.get('kind')
        quote_key = 'request_quote' if kind == 'user_edit' else 'feedback_quote'
        if kind not in ('user_edit', 'feedback'):
            raise ValueError('kind must be feedback or user_edit')
        if not isinstance(change.get(quote_key), str) or not change[quote_key].strip():
            raise ValueError(quote_key + ' required')
        if kind == 'feedback' and not (len(path) == 3 and path[0] == 'shots'
                and type(path[1]) is int and path[2] in ('visual', 'camera')
                and isinstance(change['after'], str)):
            raise ValueError('feedback may only revise a shot visual or camera string; use a declared user_edit for other fields')
        parent[key] = copy.deepcopy(change['after'])
        touched.append(frozen)
        audit.append(copy.deepcopy(change))
    errors, warnings = check(result)
    if errors:
        raise ValueError('invalid revised plan: ' + '\n'.join(errors))
    # Explicitly prove every undeclared leaf/container survives the patch unchanged.
    restored = copy.deepcopy(result)
    for path in touched:
        target, key, _ = _parent(restored, list(path))
        _, _, before = _parent(plan, list(path))
        target[key] = copy.deepcopy(before)
    if restored != plan:
        raise ValueError('undeclared change detected')
    if 'source_audit' in result:
        result['source_audit']['pending'] = True
        warnings.append('Source comparison invalidated by revision. Repeat independent review before delivery.')
    receipt = dict(schema_version=1, base_sha256=digest(raw), changes=audit,
                   semantic_review='unreviewed', authorization_verified=False,
                   generation_quality='not_evaluated', automatic_upload=False,
                   warnings=warnings,
                   scope='declared leaf integrity only; quoted requests and source fidelity need review')
    return result, receipt


def write_revision(base, patch_file, output):
    base, patch_file, output = Path(base), Path(patch_file), Path(output)
    raw, patch_raw = base.read_bytes(), patch_file.read_bytes()
    plan, receipt = revise(raw, loads(patch_raw))
    plan_raw = (json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    prompt_raw = None if 'source_audit' in plan else render(plan).encode('utf-8')
    receipt.update(patch_sha256=digest(patch_raw), plan_sha256=digest(plan_raw),
                   prompt_sha256=digest(prompt_raw) if prompt_raw is not None else None)
    outputs = {'plan.json': plan_raw,
               'revision.json': (json.dumps(receipt, ensure_ascii=False, indent=2,
                                             allow_nan=False) + '\n').encode('utf-8')}
    if prompt_raw is not None:
        outputs['prompt.md'] = prompt_raw
    # Exclusive directory creation leaves old revisions untouched, even if empty.
    output.mkdir(exist_ok=False)
    try:
        for name, content in outputs.items():
            with (output / name).open('xb') as handle:
                handle.write(content)
    except BaseException:
        # Only the exact files in this newly created directory belong to this operation.
        for name in outputs:
            target = output / name
            if target.is_file():
                target.unlink()
        output.rmdir()
        raise
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--patch', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        receipt = write_revision(args.plan, args.patch, args.output)
        print(json.dumps(dict(output=str(args.output.resolve()),
                              plan_sha256=receipt['plan_sha256'],
                              semantic_review=receipt['semantic_review'],
                              warnings=receipt['warnings']), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
