"""Check a source/target ledger, not the truth of source evidence or model output."""
import argparse
import json
import re
from pathlib import Path


def check(data, base):
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ['ledger must be object'], warnings
    def fail(message):
        errors.append(message)
    def evidence(paths):
        return (isinstance(paths, list) and bool(paths) and
                all(isinstance(p, str) and (base / p).is_file() for p in paths))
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
        if not isinstance(source, str) or not source.strip() or line.get('target') != replace(source):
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
        if target != replace(source):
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
