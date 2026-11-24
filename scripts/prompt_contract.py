"""Render and check the delivered prompt against an evidence-reviewed plan.

This checks delivery integrity. The plan still needs visual/audio review.
"""
import argparse
import difflib
import json
import math
import re
from pathlib import Path


NO_TEXT = '严禁出现字幕及任何画面叠加文案。对白仅通过声音呈现，保留产品实物包装原有印刷。'


def interval(item, duration):
    start, end = item.get('start'), item.get('end')
    return (all(isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) for v in (start, end))
            and 0 <= start < end <= duration)


def check(plan):
    errors, warnings = [], []
    duration = plan.get('duration')
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
        return ['invalid duration'], warnings
    shots, lines = plan.get('shots', []), plan.get('lines', [])
    if not isinstance(shots, list) or not shots or not all(isinstance(s, dict) for s in shots):
        return ['shots must be nonempty object list'], warnings
    if not isinstance(lines, list) or not all(isinstance(l, dict) for l in lines):
        return ['lines must be object list'], warnings
    if not isinstance(plan.get('setup'), str) or not plan['setup'].strip():
        errors.append('setup missing')
    if not isinstance(plan.get('authoritative_copy'), str):
        errors.append('authoritative_copy required, empty allowed for silent video')
    elif ''.join(l.get('text', '') for l in lines if isinstance(l.get('text'), str)) != plan['authoritative_copy']:
        errors.append('dialogue missing, extra, reordered or rewritten')
    ids, previous = set(), 0
    for shot in shots:
        sid = shot.get('id')
        if not isinstance(sid, str) or not sid or sid in ids:
            errors.append('shot id missing or duplicate')
        ids.add(sid)
        if not interval(shot, duration) or abs(shot['start'] - previous) > .001:
            errors.append(f'{sid}: invalid shot coverage')
        previous = shot.get('end', previous)
        for field in ('visual', 'camera'):
            if not isinstance(shot.get(field), str) or not shot[field].strip():
                errors.append(f'{sid}: {field} missing')
            elif re.search(r'同原片|与原片一致|如原片|参考视频|保持原片', shot[field]):
                errors.append(f'{sid}: describe {field} without video reference')
    if abs(previous - duration) > .001:
        errors.append('shots do not cover duration')
    line_ids, previous_start = set(), -1
    for line in lines:
        lid = line.get('id')
        if not isinstance(lid, str) or not lid or lid in line_ids:
            errors.append('line id missing or duplicate')
        line_ids.add(lid)
        if not interval(line, duration):
            errors.append(f'{lid}: invalid speech interval')
            continue
        if line['start'] < previous_start:
            errors.append(f'{lid}: speech order changed')
        previous_start = line['start']
        for field in ('speaker', 'text', 'delivery'):
            if not isinstance(line.get(field), str) or not line[field].strip():
                errors.append(f'{lid}: {field} missing')
        if line.get('audio_status') != 'audio_verified':
            warnings.append(f'{lid}: audio not directly verified')
        # Cross-cut speech is stored once. Each intersected shot has a visibility entry.
        covered = [s['id'] for s in shots if interval(s, duration)
                   and s['start'] < line['end'] and s['end'] > line['start']]
        visible = line.get('visibility', {})
        if not isinstance(visible, dict) or set(visible) != set(covered) or any(v not in ('画内', '画外') for v in visible.values()):
            errors.append(f'{lid}: visibility must cover exactly {covered}')
        syllables = len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9]+', line.get('text', '')))
        # Conservative flag, not a universal speaking-rate limit or an auto-rewrite.
        if syllables / (line['end'] - line['start']) > 7:
            warnings.append(f'{lid}: speech may be crowded; review pauses and source pace')
    return errors, warnings


def format_time(value):
    """Keep the stored numeric instant; :g silently rounds to six significant digits."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def render(plan):
    errors, _ = check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    parts = [NO_TEXT, plan['setup']]
    for shot in plan['shots']:
        parts.append(f"【{format_time(shot['start'])}—{format_time(shot['end'])}秒】\n{shot['visual']}\n{shot['camera']}")
    if plan['lines']:
        parts.append('对白时间轴。每句仅说一次，跨镜连续说话。')
    for line in plan['lines']:
        visibility = '，'.join(f"{format_time(max(s['start'], line['start']))}—{format_time(min(s['end'], line['end']))}秒{line['visibility'][s['id']]}"
                              for s in plan['shots'] if s['id'] in line['visibility'])
        parts.append(f"【{format_time(line['start'])}—{format_time(line['end'])}秒】{line['speaker']}，{visibility}，{line['delivery']}\n“{line['text']}”")
    return '\n\n'.join(parts) + '\n'


def check_delivery(plan, prompt):
    errors, warnings = check(plan)
    if not errors:
        expected = render(plan)
        if expected != prompt.replace('\r\n', '\n'):
            diff = list(difflib.unified_diff(expected.splitlines(), prompt.splitlines(),
                                           fromfile='reviewed plan', tofile='delivered prompt'))
            errors.append('delivered text differs from reviewed plan\n' + '\n'.join(diff[:40]))
    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['render', 'check'])
    parser.add_argument('plan', type=Path)
    parser.add_argument('prompt', type=Path)
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding='utf-8-sig'))
        if args.action == 'render':
            text = render(plan)
            # Exclusive creation keeps previously submitted versions immutable.
            with args.prompt.open('x', encoding='utf-8', newline='\n') as target:
                target.write(text)
        errors, warnings = check_delivery(plan, args.prompt.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        errors, warnings = [str(exc)], []
    print(json.dumps(dict(errors=errors, warnings=warnings,
                         scope='delivery integrity; source semantics require evidence review'), ensure_ascii=False, indent=2))
    raise SystemExit(bool(errors))


if __name__ == '__main__':
    main()
