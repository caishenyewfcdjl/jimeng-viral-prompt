"""Render and check the delivered prompt against an evidence-reviewed plan.

This checks delivery integrity. The plan still needs visual/audio review.
"""
import argparse
import copy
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


NO_TEXT = '严禁出现任何字幕。严禁出现任何字幕。严禁出现任何字幕。对白仅通过声音呈现，保留产品实物包装原有印刷。'
DEFAULT_PROHIBITIONS_PATH = Path(__file__).resolve().parents[1] / 'assets' / 'default-prohibitions.txt'
PERFORMANCE_FIELDS = ('meaning', 'emotion', 'voice', 'action', 'focus')
PERFORMANCE_BASES = ('source_reviewed', 'user_direction', 'text_reconstruction')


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
    for line in plan['lines']:
        lid = line['id']
        beats = line.get('performance')
        if not isinstance(beats, list) or not beats or not all(isinstance(b, dict) for b in beats):
            errors.append(f'{lid}: performance must be a nonempty beat list')
            continue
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
                if not isinstance(point.get('action'), str) or not point['action'].strip():
                    errors.append(label + ': sync action missing')
        if abs(previous - line['end']) > 1e-9:
            errors.append(f'{lid}: performance does not cover the entire speech interval')
    return errors


def performance_text(beat, prior=None):
    """The same linked direction is reused by native, exported and audio routes."""
    parts = [f"【{format_time(beat['start'])}—{format_time(beat['end'])}秒表演】"]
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


def camera_errors(shot):
    """Bind framing AND motion to the same reviewed source interval."""
    sid = shot['id']
    proof = shot.get('camera_proof')
    if not isinstance(proof, dict) or proof.get('basis') != 'observed':
        return [f'{sid}: 景别和运镜缺少原片实证 camera_proof']
    # The segmenter changes only local clock prefixes, never camera wording.
    camera = re.sub(r'^\([\d.]+–[\d.]+s\) ', '', shot['camera'])
    if proof.get('description') != camera:
        return [f'{sid}: 景别或运镜与核对稿不一致']
    duration = shot['end'] - shot['start']
    frames = proof.get('frames')
    if not isinstance(frames, list) or len(frames) < 3:
        return [f'{sid}: 需要起、中、落帧核对景别与运镜']
    previous = -1
    for frame in frames:
        t = frame.get('offset') if isinstance(frame, dict) else None
        if (type(t) not in (float, int) or not previous < t < duration
                or t < 0 or not isinstance(frame.get('sha256'), str)
                or not re.fullmatch('[0-9a-f]{64}', frame['sha256'])):
            return [f'{sid}: invalid source frame timing or hash']
        previous = t
    if len({f['sha256'] for f in frames}) < 2:
        return [f'{sid}: 不得重复使用同一张图片证明运镜']
    margin = min(.25, duration * .25)
    if (frames[0]['offset'] > margin or duration - previous > margin + 1e-8
            or not any(.25 <= f['offset']/duration <= .75 for f in frames)):
        return [f'{sid}: 原片帧未覆盖起、中、落']
    return []


def check_direction(plan):
    """Check the reviewed shot notes, never infer events from a product label."""
    if 'director_contract' not in plan:
        if any('camera_proof' in s for s in plan['shots']):
            return ['camera_proof requires director_contract: 1']
        return []
    if type(plan['director_contract']) is not int or plan['director_contract'] != 1:
        return ['director_contract must be integer 1']
    errors = []
    if plan.get('lines') and plan.get('performance_contract') != 1:
        errors.append('director dialogue requires performance_contract: 1')
    for section in ('拍摄', '场景', '声音'):
        if not re.search('【' + section + '】' + r'\s*[^【\s]', plan['setup']):
            errors.append('setup missing 【' + section + '】')
    for shot in plan['shots']:
        sid = shot['id']
        errors.extend(camera_errors(shot))
        for field, names in [('camera', ('景别', '机位', '构图', '取景边界', '主体占比', '运镜', '背景参照', '焦点', '衔接')),
                             ('visual', ('首态', '过程', '末态'))]:
            for name in names:
                match = re.search(name + r'：([^；\n]+)', shot[field])
                if (not match or match[1].strip(' 。') in ('', '同上', '待定', '略', '不变', '无', '未知', '待核')
                        or re.search(r'(?:景别|机位|构图|取景边界|主体占比|运镜|背景参照|焦点|衔接|首态|过程|末态)：', match[1])):
                    errors.append(f'{sid}: {name} missing')
        anchors = shot.get('anchors')
        if not isinstance(anchors, list) or not anchors:
            errors.append(f'{sid}: ordered visual anchors missing')
            continue
        pos = 0
        for anchor in anchors:
            if not isinstance(anchor, str) or not anchor.strip():
                errors.append(f'{sid}: empty visual anchor')
                continue
            hit = shot['visual'].find(anchor, pos)
            if hit < 0:
                errors.append(f'{sid}: missing or reordered visual anchor {anchor}')
            else:
                pos = hit + len(anchor)
    for line in plan.get('lines', []):
        if len(line['visibility']) > 1 and 'speech_by_shot' not in line:
            errors.append(line['id'] + ': split speech_by_shot at each visible or offscreen change')
        for beat in line.get('performance', []):
            if line['visibility'][beat['shot_id']] == '画内' and beat.get('mouth') not in ('可见', '遮挡'):
                errors.append(line['id'] + ': specify mouth 可见 or 遮挡')
    return errors


def directed_dialogue(plan, shot):
    sid = shot['id']
    parts = []
    for line in plan['lines']:
        if sid not in line['visibility']:
            continue
        mode = line['visibility'][sid]
        words = line['speech_by_shot'][sid] if 'speech_by_shot' in line else line['text']
        start = format_time(max(line['start'], shot['start']))
        end = format_time(min(line['end'], shot['end']))
        first = line['start'] >= shot['start']
        verb = ('亲口说' if mode == '画内' else '画外说') if first else (
            '画内接着说' if mode == '画内' else '同一人声画外继续')
        parts.append(f"【{start}—{end}秒】{line['speaker']}{verb}“{words}”")
        beats = [b for b in line['performance'] if b['shot_id'] == sid]
        if first:
            parts.append(line['delivery'])
        for beat in beats:
            when = (f"{format_time(beat['start'])}—{format_time(beat['end'])}秒，"
                    if len(beats) > 1 else '')
            notes = [beat.get(k) for k in ('meaning', 'emotion', 'voice', 'expression', 'focus', 'action')]
            if beat.get('emphasis'):
                notes.append('仅用声音加重' + '、'.join(beat['emphasis']))
            if mode == '画内':
                notes.append('本人对口型，唇颌随字音开合' if beat['mouth'] == '可见'
                             else '保持遮挡，依字音表现下颌和面颊细动，不露嘴')
            if beat.get('listener'):
                notes.append('听者反应为' + beat['listener'])
            parts.append(when + '，'.join(dict.fromkeys(n.rstrip('。，；') for n in notes if n)) + '。')
            for point in beat.get('sync', []):
                parts.append(f"{format_time(point['time'])}秒说到「{point['word']}」时，{point['action']}")
    return '\n'.join(parts)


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
    if not errors:
        errors.extend(check_direction(plan))
        if 'director_contract' not in plan:
            warnings.append('Legacy plan: framing and camera motion not evidence-checked; not verified for strict replication.')
    if not errors:
        conflict = direction_conflict(plan)
        if conflict:
            errors.append(conflict)
    return errors, warnings


def format_time(value):
    """Keep the stored numeric instant; :g silently rounds to six significant digits."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


PROMPT_LIMIT = 4000
SHORT_GUARDS = (
    '【默认禁止项】保持摄影原画，禁止字幕、自动转写、关键词高亮、贴纸、水印、分格线。'
    '保留实物印刷。身份、服装、肤色、光影与场景连贯。五指结构完整，允许自然遮挡，禁止穿模、粘连、瞬移。'
    '保持接触位置、次数、手势、同期声和物理顺序，不增动作或音效。包装、材质、结构、出料和状态连续。'
    '说话人、音量与语气不串，口型同步，听者不跟读，不改漏台词。按镜头维持构图与运镜，禁止额外跳切、倍速、定格。'
)


def units(text):
    # Conservative for interfaces counting UTF-16 code units.
    return len(text.encode('utf-16-le')) // 2


class PromptOverflow(ValueError):
    pass


def fit_prompt(text):
    if units(text) <= PROMPT_LIMIT:
        return text
    full = default_prohibitions()
    if text.endswith(full + '\n'):
        body = text[:-len(full)-1].rstrip('\n')
        for guard in (SHORT_GUARDS, '【默认禁止项】防止手部变形、人物换脸、包装漂移、声画错位。', '保持声画同步。'):
            candidate = body + '\n\n' + guard + '\n'
            if units(candidate) <= PROMPT_LIMIT:
                return candidate
        text = body
    if units(text) > PROMPT_LIMIT:
        raise PromptOverflow(f'prompt exceeds 4000 after compact guards ({units(text)}); '
                         'reduce repeated directions or split at a reviewed boundary')
    return text


def fit_fifteen(plan):
    """Adapt only short overruns for a 15s target. Never modify source evidence."""
    source = plan['duration']
    if not 15 < source <= 17.1 or plan.get('preserve_timing'):
        return None
    # Free-text timecodes cannot be safely rewritten (they may describe media).
    descriptions = [plan['setup']] + [s[k] for s in plan['shots'] for k in ('visual', 'camera')]
    if any(re.search(r'\d\s*秒|\d:\d\d', s) for s in descriptions):
        return None
    errors, warnings = check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    if any('crowded' in w for w in warnings):
        return None
    if 'source_audit' in plan:
        from source_audit import verify_plan, seal
        verify_plan(plan)
    local = copy.deepcopy(plan)
    def clock(t):
        return round(t * 15 / source, 6)
    def span(item):
        item.update(start=clock(item['start']), end=clock(item['end']))
    def stamp(match):
        label, start, end = match.groups()
        return ('(' + (label or '') + format_time(clock(float(start))) +
                ('' if not end else '–' + format_time(clock(float(end)))) + 's)')
    local['duration'] = 15
    for shot in local['shots']:
        old = shot['start']
        span(shot)
        for field in ('visual', 'camera'):
            shot[field] = re.sub(r'\((首态 |末态 )?(\d+(?:\.\d+)?)(?:–(\d+(?:\.\d+)?))?s\)', stamp, shot[field])
        if 'camera_proof' in shot:
            for frame in shot['camera_proof']['frames']:
                frame['offset'] = round(clock(old + frame['offset']) - shot['start'], 6)
    for line in local.get('lines', []):
        span(line)
        for key in ('performance', 'performance_en'):
            for beat in line.get(key, []):
                span(beat)
                for point in beat.get('sync', []):
                    point['time'] = clock(point['time'])
    errors, warnings = check(local)
    if errors or any('crowded' in w for w in warnings):
        return None
    if 'source_audit' in plan:
        local['source_audit']['plan_sha256'] = seal(local)
    return local


def direction_conflict(plan):
    """Check staged directions, never the words being spoken or emphasis quotes."""
    def directions(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from directions(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in ('text', 'text_en', 'word', 'emphasis', 'authoritative_copy', 'source_audit'):
                    yield from directions(item)
    positive = re.compile(r'(?:配上?|添加|加上?|叠加|打出|显示|附上|生成|插入|带上|开启|保留|翻译成)'
                          r'[^。；，、\n]{0,9}字幕|(?:打出|叠加|显示)[^。；，、\n]{0,6}(?:台词|对白|口播文案)|字幕(?:放在|居中|位于|显示|开启|跟随|同步|置于|颜色|为黄色)'
                          r'|(?:add|display|show|include|generate|burn in)\s+(?:\w+\s+){0,3}(?:captions|subtitles)\b', re.I)
    negative = re.compile(r'禁止|严禁|不要|不用|不许|不得|不可|无需|避免|去掉|取消|不再|不$|do not |never ', re.I)
    for instruction in directions(plan):
        for piece in re.split(r'[。；，、\n]|但是|但要|同时|然后', instruction):
            for match in positive.finditer(piece):
                if not negative.search(piece[:match.start()]):
                    return 'conflicting subtitle instruction'
    return None


def render(plan):
    if 'source_audit' in plan:
        from source_audit import verify_plan
        verify_plan(plan)
    errors, _ = check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    require_single_take(plan)
    return fit_prompt(_render_checked(plan))


def _render_checked(plan):
    # Historical long prompts remain auditable, even though new takes are capped.
    if plan.get('director_contract') == 1:
        parts = [NO_TEXT, f"生成一条{format_time(plan['duration'])}秒的视频。", plan['setup'],
                 '【逐秒镜头、动作、神情、语气与对白】连续跟拍内的时间标注仅标动作节拍。']
        for shot in plan['shots']:
            parts.append(f"【{format_time(shot['start'])}—{format_time(shot['end'])}秒】\n"
                         + shot['camera'] + '\n' + shot['visual'])
            speech = directed_dialogue(plan, shot)
            if speech:
                parts.append(speech)
        if plan['lines']:
            parts.append('【对白锁定】只说时间轴中指定的台词，每处一次。沿用各自声线、音量和说话距离，听者不跟读。')
        parts.append(default_prohibitions())
        return '\n\n'.join(parts) + '\n'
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
    if 'source_audit' in plan:
        from source_audit import verify_plan
        try:
            verify_plan(plan)
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(str(exc))
    if not errors:
        expected = _render_checked(plan)
        if plan['duration'] <= TAKE_LIMIT:
            try:
                expected = fit_prompt(expected)
            except ValueError as exc:
                return [str(exc)], warnings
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
