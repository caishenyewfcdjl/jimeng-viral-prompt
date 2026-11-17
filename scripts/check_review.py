"""Validate evidence and timeline structure; does not approve creative fidelity."""
import argparse
import json
import math
from pathlib import Path


def check(data, base):
    errors, warnings = [], []
    def existing(value):
        return isinstance(value, str) and bool(value) and (base / value).is_file()
    def number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if not data.get('version'):
        errors.append('version missing')
    if data.get('status') not in ('draft', 'reviewed', 'approved'):
        errors.append('invalid status')
    if data.get('status') == 'approved' and not data.get('user_confirmation'):
        errors.append('approved requires explicit user_confirmation')
    audio = data.get('audio_status')
    if audio not in ('audio_verified', 'asr_unverified', 'subtitle_only', 'unavailable', 'no_audio'):
        errors.append('invalid audio_status')
    if audio == 'audio_verified':
        evidence = data.get('audio_evidence', {})
        if not isinstance(evidence, dict) or not evidence.get('method') or not existing(evidence.get('file')):
            errors.append('audio_verified requires method and existing verification evidence file')
    if audio in ('asr_unverified', 'subtitle_only', 'unavailable'):
        warnings.append('Audio is not verified; disclose limitation in delivery')
    duration = data.get('duration')
    if not number(duration) or duration <= 0:
        errors.append('invalid duration')
    shots = data.get('shots')
    if not isinstance(shots, list) or not shots:
        return errors + ['shots must be nonempty list'], warnings
    previous, ids = 0.0, set()
    for i, shot in enumerate(shots):
        label = f'shot[{i}]'
        if not isinstance(shot, dict):
            errors.append(label + ' must be object')
            continue
        identity = shot.get('id')
        if not isinstance(identity, str) or not identity or identity in ids:
            errors.append(label + ' id missing or duplicate')
        else:
            ids.add(identity)
        start, end = shot.get('start'), shot.get('end')
        if not number(start) or not number(end) or end <= start:
            errors.append(label + ' invalid interval')
        else:
            if abs(start - previous) > 0.06:
                errors.append(label + ' timeline gap or overlap')
            previous = end
        for field in ('framing', 'motion', 'action', 'emotion', 'dialogue', 'product_state', 'adaptation'):
            if not isinstance(shot.get(field), str) or not shot[field].strip():
                errors.append(label + ' missing ' + field)
        if not isinstance(shot.get('uncertainties'), list):
            errors.append(label + ' uncertainties must be list')
        paths = shot.get('evidence')
        if not isinstance(paths, list) or not paths or not all(existing(p) for p in paths):
            errors.append(label + ' missing evidence file')
    if number(duration) and abs(previous - duration) > 0.06:
        errors.append('Timeline does not cover full duration')
    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('review', type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.review.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('Review root must be object')
        errors, warnings = check(data, args.review.resolve().parent)
    except (OSError, ValueError) as exc:
        errors, warnings = [str(exc)], []
    print(json.dumps({'errors': errors, 'warnings': warnings,
                      'scope': 'structure only, not semantic verification'}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if errors else 0)


if __name__ == '__main__':
    main()
