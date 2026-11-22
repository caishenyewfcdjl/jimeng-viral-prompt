"""Check a source/target ledger, not the truth of source evidence or model output."""
import argparse
import copy
import json
import re
from pathlib import Path


PRODUCT_FIELDS = {'application_site', 'contact_surface', 'dispensing_method'}
DEPENDENT_FIELDS = {'orientation', 'contact_point', 'display_surface', 'support', 'cap'}


def product_targets(data, shots, replace, evidence, errors, warnings):
    """Apply only evidence-backed object-state deltas; never unlock whole shots."""
    originals = {s.get('id'): s.get('source') for s in shots
                 if isinstance(s, dict) and isinstance(s.get('id'), str)}
    expected = {key: copy.deepcopy(replace(value)) for key, value in originals.items()}
    changes = data.get('product_adaptations', [])
    if not isinstance(changes, list):
        errors.append('product_adaptations must be list')
        return expected
    accepted, touched = {}, set()
    for change in changes:
        label = 'product adaptation'
        if not isinstance(change, dict):
            errors.append(label + ' must be object')
            continue
        identity, shot_id, path = change.get('id'), change.get('shot_id'), change.get('path')
        if not isinstance(identity, str) or not identity or identity in accepted:
            errors.append(label + ' id missing or duplicate')
            continue
        label = identity
        if (not isinstance(shot_id, str) or shot_id not in originals or
                not isinstance(path, list) or len(path) != 4 or
                not all(isinstance(p, str) and p for p in path) or
                path[0] != 'objects' or path[2] not in ('start', 'end') or
                path[3] not in PRODUCT_FIELDS | DEPENDENT_FIELDS):
            errors.append(label + ': only named product-use object-state fields may change')
            continue
        key = (shot_id, tuple(path))
        if key in touched:
            errors.append(label + ': duplicate adapted path')
            continue
        if (not isinstance(change.get('reason'), str) or not change['reason'].strip() or
                not evidence(change.get('evidence'))):
            errors.append(label + ': product-use reason and existing evidence required')
            continue
        basis, cause = change.get('basis'), change.get('depends_on')
        if basis == 'product_reference':
            if path[3] not in PRODUCT_FIELDS or cause is not None:
                errors.append(label + ': direct change must be a product use site or dispensing method')
                continue
        elif basis == 'usage_dependency':
            parent = accepted.get(cause) if isinstance(cause, str) else None
            if (not parent or parent['shot_id'] != shot_id or
                    path[3] not in DEPENDENT_FIELDS):
                errors.append(label + ': dependency needs an earlier use change in the same shot')
                continue
        else:
            errors.append(label + ': invalid product-use basis')
            continue
        original, patched = originals[shot_id], expected[shot_id]
        try:
            for part in path[:-1]:
                original, patched = original[part], patched[part]
            before, after = change.get('source'), change.get('target')
            if (not isinstance(before, str) or not before.strip() or
                    not isinstance(after, str) or not after.strip() or
                    original[path[-1]] != before or patched[path[-1]] == after):
                raise ValueError('mismatched or empty change')
            patched[path[-1]] = after
        except (KeyError, TypeError, ValueError):
            errors.append(label + ': exact source field missing or change does not match')
            continue
        touched.add(key)
        accepted[identity] = change
        warnings.append(label + ': product evidence and necessity require manual review')
    return expected


def check(data, base):
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ['ledger must be object'], warnings
    def fail(message):
        errors.append(message)
    def evidence(paths):
        return (isinstance(paths, list) and bool(paths) and
                all(isinstance(p, str) and (base / p).is_file() for p in paths))
    # Explicit user edits override only the named line or shot field.
    # Evidence is reviewed separately; file existence is not proof of authorization.
    overrides = {}
    edits = data.get('user_edits', [])
    if not isinstance(edits, list):
        fail('user_edits must be list')
        edits = []
    for edit in edits:
        if (not isinstance(edit, dict) or not isinstance(edit.get('id'), str)
                or edit.get('kind') not in ('line', 'shot')
                or not isinstance(edit.get('path'), list)
                or not edit['path'] or not all(isinstance(k, str) for k in edit['path'])
                or not edit.get('request_quote') or not evidence(edit.get('evidence'))
                or 'source' not in edit or 'target' not in edit
                or isinstance(edit['source'], (dict, list)) or isinstance(edit['target'], (dict, list))):
            fail('user edit requires exact scope, request quote and evidence')
            continue
        key = (edit['kind'], edit['id'], tuple(edit['path']))
        if key in overrides:
            fail('duplicate user edit scope')
        overrides[key] = edit
    used_edits = set()

    def apply_edits(kind, identity, original, expected):
        result = copy.deepcopy(expected)
        for key, edit in overrides.items():
            if key[:2] != (kind, identity):
                continue
            path = key[2]
            if kind == 'line' and path != ('text',):
                fail(f'{identity}: line edit path must be text')
                continue
            before, after = original, result
            try:
                for part in path[:-1]:
                    before, after = before[part], after[part]
                if before[path[-1]] != edit['source']:
                    raise ValueError('source mismatch')
                after[path[-1]] = edit['target']
                used_edits.add(key)
                warnings.append(f'{identity}: explicit user edit evidence requires review')
            except (KeyError, TypeError, ValueError):
                fail(f'{identity}: user edit source/path mismatch')
        return result
    mapping = {}
    replacements = data.get('brand_replacements')
    if not isinstance(replacements, list):
        fail('brand_replacements must be list (empty allowed)')
        replacements = []
    for item in replacements:
        if (not isinstance(item, dict) or set(item) != {'source', 'target'} or
                not all(isinstance(item.get(k), str) and item[k] for k in ('source', 'target'))):
            fail('invalid brand replacement')
            continue
        if item['source'] in mapping:
            fail('duplicate source brand')
        mapping[item['source']] = item['target']
    # One pass: a target that is also a source brand must not be replaced twice.
    pattern = re.compile('|'.join(re.escape(k) for k in sorted(mapping, key=len, reverse=True))) if mapping else None
    def replace(value):
        if isinstance(value, str):
            return pattern.sub(lambda m: mapping[m.group()], value) if pattern else value
        if isinstance(value, dict):
            return {k: replace(v) for k, v in value.items()}
        if isinstance(value, list):
            return [replace(v) for v in value]
        return value
    if data.get('on_screen_text') != 'forbidden':
        fail('on_screen_text must be forbidden')
    lines = data.get('lines')
    if not isinstance(lines, list):
        fail('lines must be list (empty allowed for silent video)')
        lines = []
    ids = []
    for line in lines:
        if not isinstance(line, dict):
            fail('line must be object')
            continue
        identity = line.get('id')
        if not isinstance(identity, str) or not identity or identity in ids:
            fail('line id missing or duplicate')
        else:
            ids.append(identity)
        source = line.get('source')
        expected_line = apply_edits('line', identity, {'text': source}, {'text': replace(source)})
        if not isinstance(source, str) or not source.strip() or line.get('target') != expected_line['text']:
            fail(f'{identity}: dialogue differs beyond exact brand replacement')
        if line.get('delivery') != 'speech':
            fail(f'{identity}: dialogue must be speech, never screen text')
        status = line.get('evidence_status')
        if status not in ('audio_verified', 'asr_unverified', 'subtitle_only'):
            fail(f'{identity}: missing reliable source text; do not invent dialogue')
        elif status != 'audio_verified':
            warnings.append(f'{identity}: source audio not verified')
        if not evidence(line.get('evidence')):
            fail(f'{identity}: source evidence missing')
    shots = data.get('shots')
    if not isinstance(shots, list) or not shots:
        return errors + ['shots must be nonempty list'], warnings
    expected_targets = product_targets(data, shots, replace, evidence, errors, warnings)
    shot_ids, first_seen = set(), []
    for shot in shots:
        if not isinstance(shot, dict):
            fail('shot must be object')
            continue
        identity = shot.get('id')
        if not isinstance(identity, str) or not identity or identity in shot_ids:
            fail('shot id missing or duplicate')
        else:
            shot_ids.add(identity)
        source, target = shot.get('source'), shot.get('target')
        if not isinstance(source, dict):
            fail(f'{identity}: source states missing')
            continue
        for key in ('start', 'end', 'phase', 'framing', 'camera', 'action', 'expression', 'objects'):
            if key not in source or source[key] is None or source[key] == '':
                fail(f'{identity}: missing source {key}')
        objects = source.get('objects')
        if not isinstance(objects, dict):
            fail(f'{identity}: objects must be object (empty allowed)')
        else:
            for name, states in objects.items():
                if not isinstance(states, dict) or not all(isinstance(states.get(k), dict) and states[k] for k in ('start', 'end')):
                    fail(f'{identity}/{name}: explicit start and end states required')
        expected_target = apply_edits('shot', identity, source, expected_targets.get(identity))
        if target != expected_target:
            fail(f'{identity}: protected shot facts/states changed or leaked from another phase')
        if not evidence(shot.get('evidence')):
            fail(f'{identity}: shot evidence missing')
        refs = shot.get('line_ids')
        if not isinstance(refs, list):
            fail(f'{identity}: line_ids must be list')
            continue
        for ref in refs:
            if not isinstance(ref, str) or ref not in ids:
                fail(f'{identity}: unknown line id')
            elif ref not in first_seen:
                first_seen.append(ref)
    if first_seen != ids:
        fail('dialogue omitted or first-occurrence order changed')
    if set(overrides) != used_edits:
        fail('unused or invalid user edit scope')
    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger', type=Path)
    args = parser.parse_args()
    try:
        errors, warnings = check(json.loads(args.ledger.read_text(encoding='utf-8-sig')), args.ledger.resolve().parent)
    except (OSError, ValueError) as exc:
        errors, warnings = [str(exc)], []
    print(json.dumps({'errors': errors, 'warnings': warnings,
                      'scope': 'ledger differences only; source, final prompt and generated video need review'}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if errors else 0)


if __name__ == '__main__':
    main()
