"""Render and check the delivered prompt against an evidence-reviewed plan.

This checks delivery integrity. The plan still needs visual/audio review.
"""
import argparse
import difflib
import json
import math
import re
from pathlib import Path


# Project editing policy. A shorter model limit takes precedence.
TAKE_LIMIT = 30


def require_single_take(plan):
    if plan['duration'] > TAKE_LIMIT:
        raise ValueError(f"全片 {plan['duration']} 秒超过 {TAKE_LIMIT} 秒，请用 segment_plan.py 和交接证据逐段导出。")


NO_TEXT = '严禁出现字幕及任何画面叠加文案。对白仅通过声音呈现，保留产品实物包装原有印刷。'
DEFAULT_PROHIBITIONS_PATH = Path(__file__).resolve().parents[1] / 'assets' / 'default-prohibitions.txt'
PERFORMANCE_FIELDS = ('meaning', 'emotion', 'voice', 'action', 'focus')
PERFORMANCE_BASES = ('source_reviewed', 'user_direction', 'text_reconstruction')


VOLUME = {
    'normal': '正常交谈音量，清晰实声',
    'soft': '轻声实说，吐字清楚',
    'whisper': '耳语，气声近讲',
    'raised': '提高音量，清楚送声',
    'unknown': '自然交谈音量，清晰实声',
}
MOTION = {
    'hold': '保持现有姿态，保留自然微反应',
    'ongoing': '动作按自身节奏继续，不随重音重新起手',
    'independent': '按画面时点完成动作，不逐词比划',
    'sync': '只在标注的字音触发对应动作，每个标记一次',
}


def directed(pattern, text):
    for match in re.finditer(pattern, text, re.I):
        if not re.search(r'(?:不要|不必|禁止|避免|严禁|别|不用|不|never |no )(?:改成|变成|再|用|额外)?$',
                         text[:match.start()], re.I):
            return True
    return False


def check_modes(line, beat, label, errors):
    volume, motion = beat.get('volume'), beat.get('motion')
    if volume not in tuple(VOLUME) or motion not in tuple(MOTION):
        errors.append(label + ': specify volume and motion for every beat')
        return
    if volume != 'unknown' and beat.get('basis') != 'user_direction' and line.get('audio_status') != 'audio_verified':
        errors.append(label + ': verify original audio or use unknown volume')
    for key in ('delivery', 'voice', 'emotion', 'expression', 'action'):
        value = line[key] if key == 'delivery' else beat.get(key)
        if not isinstance(value, str):
            continue
        if ((volume != 'whisper' and directed(r'耳语|(?<!生)气声|悄悄话|悄声|低语|贴耳说|whisper', value))
                or (volume in ('normal', 'unknown') and directed(
                    r'压低(?:了)?(?:声|嗓|音)|低声|轻声|小声|放低声音', value))
                or (volume != 'raised' and directed(r'大喊|喊叫|吼叫|提高音量|shout', value))
                or (volume in ('soft', 'raised', 'whisper') and directed(r'正常(?:交谈|说话)?音量', value))):
            errors.append(f"{label}: {key} conflicts with volume {volume}")
    if bool(beat.get('sync')) != (motion == 'sync'):
        errors.append(label + ': only sync motion requires word events')
    if motion == 'sync' and beat.get('basis') == 'text_reconstruction':
        errors.append(label + ': word actions require observed or requested timing')
    if motion == 'hold' and isinstance(beat.get('action'), str) and directed(
            r'抬手|举起|挥手|伸手|指向|转身|点头|摇头|摊手|比划|凑近', beat['action']):
        errors.append(label + ': hold conflicts with added movement')


def check_performance(plan):
    """Check bindings, not whether natural-language acting directions make sense."""
    errors = []
    version = plan.get('performance_contract')
    if version is None:
        if any('performance' in line for line in plan['lines']):
            errors.append('performance requires performance_contract: 1')
        return errors
    if type(version) is not int or version != 1:
        return ['performance_contract must be integer 1']
    shots = {shot['id']: shot for shot in plan['shots']}
    modes = any('volume' in b or 'motion' in b for line in plan['lines']
                for b in (line.get('performance') if isinstance(line.get('performance'), list) else [])
                if isinstance(b, dict))
    for line in plan['lines']:
        lid = line['id']
        beats = line.get('performance')
        if not isinstance(beats, list) or not beats or not all(isinstance(b, dict) for b in beats):
            errors.append(f'{lid}: performance must be a nonempty beat list')
            continue
        word_offsets = {}
        previous = line['start']
        for index, beat in enumerate(beats):
            label = f'{lid}.performance[{index}]'
            sid = beat.get('shot_id')
            shot = shots.get(sid) if isinstance(sid, str) else None
            if (not interval(beat, plan['duration']) or shot is None
                    or beat['start'] < max(line['start'], shot['start'])
                    or beat['end'] > min(line['end'], shot['end'])
                    or abs(beat['start'] - previous) > 1e-9):
                errors.append(label + ': beat must continuously cover speech within its bound shot')
                continue
            previous = beat['end']
            required = PERFORMANCE_FIELDS + (('expression',) if line['visibility'][sid] == '画内' else ())
            for field in required:
                if not isinstance(beat.get(field), str) or not beat[field].strip():
                    errors.append(label + ': ' + field + ' missing')
            for field in ('expression', 'listener'):
                if field in beat and (not isinstance(beat[field], str) or not beat[field].strip()):
                    errors.append(label + ': ' + field + ' must be nonempty text when provided')
            if beat.get('basis') not in PERFORMANCE_BASES:
                errors.append(label + ': basis must distinguish source, user direction or text reconstruction')
            if modes:
                check_modes(line, beat, label, errors)
            emphasis = beat.get('emphasis', [])
            spoken = line.get('speech_by_shot', {}).get(sid, line['text'])
            if (not isinstance(emphasis, list) or any(not isinstance(word, str) or not word.strip()
                    or word not in spoken for word in emphasis)):
                errors.append(label + ': emphasis must quote words from this line')
            points = beat.get('sync', [])
            if not isinstance(points, list) or not all(isinstance(p, dict) for p in points):
                errors.append(label + ': sync must be an event list')
                continue
            previous_point = -1
            for point in points:
                time = point.get('time')
                if (type(time) not in (int, float) or not math.isfinite(time)
                        or not beat['start'] <= time < beat['end'] or time <= previous_point):
                    errors.append(label + ': sync time must be ordered and inside this beat')
                else:
                    previous_point = time
                word = point.get('word')
                if not isinstance(word, str) or not word.strip() or word not in spoken:
                    errors.append(label + ': sync word must occur in this line')
                elif modes:
                    scope = sid if line.get('speech_by_shot') else lid
                    pos = spoken.find(word, word_offsets.get(scope, 0))
                    if pos < 0:
                        errors.append(label + ': sync words out of order or repeated beyond spoken occurrences')
                    else:
                        word_offsets[scope] = pos + len(word)
                if not isinstance(point.get('action'), str) or not point['action'].strip():
                    errors.append(label + ': sync action missing')
        if abs(previous - line['end']) > 1e-9:
            errors.append(f'{lid}: performance does not cover the entire speech interval')
    return errors


def performance_text(beat, prior=None):
    """The same linked direction is reused by native, exported and audio routes."""
    parts = [f"【{format_time(beat['start'])}—{format_time(beat['end'])}秒表演】"]
    if 'volume' in beat:
        parts.append('发声：' + VOLUME[beat['volume']] + '。动作节奏：' + MOTION[beat['motion']] + '。')
    for key, label in (('meaning', '句意与动机'), ('emotion', '情绪变化'), ('voice', '语气与节奏'),
                       ('action', '对应动作'), ('focus', '注视或画面焦点')):
        if prior is None or prior.get(key) != beat[key]:
            parts.append(label + '：' + beat[key])
    if beat.get('expression'):
        parts.append('表情：' + beat['expression'])
    if beat.get('listener'):
        parts.append('听者反应：' + beat['listener'])
    if beat.get('emphasis'):
        parts.append('原句重音：' + '、'.join(beat['emphasis']))
    for point in beat.get('sync', []):
        parts.append(f"字音动作同步：{format_time(point['time'])}秒，字词「{point['word']}」；{point['action']}")
    return '\n'.join(parts)


def shot_dialogue(plan, shot, *, include_speech=True):
    """Keep literal dialogue once, while placing every acting beat beside its shot."""
    parts = []
    for line in plan['lines']:
        if shot['id'] not in line['visibility']:
            continue
        first = next(s['id'] for s in plan['shots'] if s['id'] in line['visibility'])
        a, b = max(shot['start'], line['start']), min(shot['end'], line['end'])
        fragments = line.get('speech_by_shot')
        if include_speech and fragments:
            label = '起句' if first == shot['id'] else '接着说'
            parts.append(f"【{format_time(a)}—{format_time(b)}秒｜{line['speaker']}｜{label}】\n"
                         f"“{fragments[shot['id']]}”")
            if first == shot['id']:
                parts.append('整体说法：' + line['delivery'])
        elif include_speech and first == shot['id']:
            parts.append(f"【对白{format_time(line['start'])}—{format_time(line['end'])}秒｜{line['speaker']}｜台词{line['id']}】\n"
                         f"“{line['text']}”\n整体说法：{line['delivery']}")
        elif include_speech:
            parts.append(f"接续台词{line['id']}；只续说未完成部分，不重说整句。")
        parts.append(f"本镜{format_time(a)}—{format_time(b)}秒：{line['speaker']}，{line['visibility'][shot['id']]}。"
                     + ('' if include_speech else '对白按独立声音时间轴后期制作。'))
        if include_speech and line['visibility'][shot['id']] == '画内':
            parts.append('本人对口型，首字起音即开口，嘴唇与下颌随字音变化，听者只做反应。')
        elif include_speech and fragments:
            parts.append('同一人声画外继续，切镜时不重复起句。' if first != shot['id'] else '从画外起音。')
        prior = None
        for beat in line['performance']:
            if beat['shot_id'] == shot['id']:
                parts.append(performance_text(beat, prior))
            prior = beat
    return '\n'.join(parts)


def default_prohibitions():
    """One shared prompt block; missing/empty assets must not silently drop it."""
    text = DEFAULT_PROHIBITIONS_PATH.read_text(encoding='utf-8-sig').strip()
    if not text:
        raise ValueError('default prohibitions asset is empty')
    return text


def interval(item, duration):
    start, end = item.get('start'), item.get('end')
    return (all(isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) for v in (start, end))
            and 0 <= start < end <= duration)


def check_fragments(line, covered, shots, warnings):
    """A visual cut can change who is visible, never the spoken words or their order."""
    parts = line['speech_by_shot']
    if (not isinstance(parts, dict) or set(parts) != set(covered)
            or any(not isinstance(part, str) or not any(c.isalnum() for c in part) for part in parts.values())
            or ''.join(parts[sid] for sid in covered) != line['text']):
        return [f"{line['id']}: speech_by_shot must reconstruct the exact line in shot order"]
    for shot in shots:
        sid = shot['id']
        if sid in parts:
            span = min(line['end'], shot['end']) - max(line['start'], shot['start'])
            if len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9]+', parts[sid])) > 7 * span:
                warnings.append(f"{line['id']}/{sid}: speech may be crowded in this shot")
    return []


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
        if 'speech_by_shot' in line:
            if plan.get('performance_contract') != 1:
                errors.append(f'{lid}: speech_by_shot requires performance_contract: 1')
            elif not errors:
                errors.extend(check_fragments(line, covered, shots, warnings))
        syllables = len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9]+', line.get('text', '')))
        # Conservative flag, not a universal speaking-rate limit or an auto-rewrite.
        if syllables / (line['end'] - line['start']) > 7:
            warnings.append(f'{lid}: speech may be crowded; review pauses and source pace')
    if not errors:
        errors.extend(check_performance(plan))
        if not errors and plan.get('performance_contract') == 1:
            for line in lines:
                for beat in line['performance']:
                    if beat.get('volume', 'unknown') == 'unknown':
                        warnings.append(f"{line['id']}@{beat['start']}: verify voice level and action timing")
    return errors, warnings


def format_time(value):
    """Keep the stored numeric instant; :g silently rounds to six significant digits."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def render(plan):
    errors, _ = check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    require_single_take(plan)
    return _render_checked(plan)


def _render_checked(plan):
    # Historical long prompts remain auditable, even though new takes are capped.
    parts = [NO_TEXT, plan['setup']]
    for shot in plan['shots']:
        parts.append(f"【{format_time(shot['start'])}—{format_time(shot['end'])}秒】\n{shot['visual']}\n{shot['camera']}")
        if plan.get('performance_contract') == 1:
            linked = shot_dialogue(plan, shot)
            if linked:
                parts.append(linked)
    if plan.get('performance_contract') == 1:
        parts.append(default_prohibitions())
        return '\n\n'.join(parts) + '\n'
    if plan['lines']:
        parts.append('对白时间轴。每句仅说一次，跨镜连续说话。')
    for line in plan['lines']:
        visibility = '，'.join(f"{format_time(max(s['start'], line['start']))}—{format_time(min(s['end'], line['end']))}秒{line['visibility'][s['id']]}"
                              for s in plan['shots'] if s['id'] in line['visibility'])
        parts.append(f"【{format_time(line['start'])}—{format_time(line['end'])}秒】{line['speaker']}，{visibility}，{line['delivery']}\n“{line['text']}”")
    parts.append(default_prohibitions())
    return '\n\n'.join(parts) + '\n'


def check_delivery(plan, prompt):
    errors, warnings = check(plan)
    if not errors:
        expected = _render_checked(plan)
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
