"""Independent takes, local clocks and explicit media/voice bindings for continuity v2."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import math
import re

from model_export import adapt, audio_text, json_bytes
from prompt_contract import format_time as sec, interval
from revise_plan import loads

KINDS = {'image': '图片', 'video': '视频', 'audio': '音频'}
STALE = re.compile(r'上一[段条]|上段|前一段|接上(?:一|段)|前段结尾|(?:图片|视频|音频|图|@(?:image|video|audio))\s*\d+'
                   r'|previous (?:clip|segment)|同上|全片\s*\d+\s*秒', re.I)
STAMP = re.compile(r'\((?:(首态|末态) )?(\d+(?:\.\d+)?)(?:–(\d+(?:\.\d+)?))?s\)')


def offset(value, origin):
    return float(Decimal(str(value)) - Decimal(str(origin)))


def plain(value):
    if not isinstance(value, str) or not value.strip() or STALE.search(value):
        raise ValueError('describe this take directly, without stale references or prior segment memory')
    return value


def rebase(text, shot, origin):
    def stamp(match):
        label, a, b = match.groups()
        if not shot['start'] <= float(a) <= float(b or a) <= shot['end']:
            raise ValueError('shot clock outside the assigned action interval')
        return ('(' + (label + ' ' if label else '') + sec(offset(a, origin))
                + ('–' + sec(offset(b, origin)) if b else '') + 's)')
    return STAMP.sub(stamp, plain(text))


def split_points(data, plan):
    """Only authored sub-actions may supply additional boundaries inside a single take."""
    shots = {s['id']: s for s in plan['shots']}
    parts = data.get('parts', {})
    if not isinstance(parts, dict) or parts.keys() - shots.keys():
        raise ValueError('parts require known shot ids')
    interior = set()
    for sid, pieces in parts.items():
        shot = shots[sid]
        previous = shot['start']
        if not isinstance(pieces, list) or len(pieces) < 2:
            raise ValueError('parts require at least two sequential action intervals')
        for part in pieces:
            if (not isinstance(part, dict) or not interval(part, shot['end'])
                    or part['start'] != previous):
                raise ValueError('parts must cover the entire shot without gaps')
            plain(part.get('camera'))
            plain(part.get('visual'))
            if plan.get('director_contract') == 1:
                if not isinstance(part.get('anchors'), list) or not part['anchors']:
                    raise ValueError('each part needs ordered anchors')
            previous = part['end']
            if previous < shot['end']:
                interior.add(previous)
        if plan.get('director_contract') == 1 and [w for part in pieces for w in part['anchors']] != shot['anchors']:
            raise ValueError('part anchors must reconstruct the reviewed action chain')
        if previous != shot['end']:
            raise ValueError('parts must end at the shot end')
    return interior


def validate(data, plan, boundaries, inside, base, evidence):
    plain(data.get('stable_setup'))
    mode = data.get('reference_mode')
    if mode not in ('multimodal', 'text_only', 'product_image_only'):
        raise ValueError('declare reference_mode for this task')
    people = {line['speaker'] for line in plan['lines']}
    entities = data['entities']
    voices, visible = data.get('voices'), data.get('on_screen')
    if not isinstance(voices, dict) or set(voices) != people or not people <= entities.keys():
        raise ValueError('voices must bind every speaker to a stable entity')
    if not isinstance(visible, dict) or set(visible) != {s['id'] for s in plan['shots']}:
        raise ValueError('on_screen must cover every shot')
    for names in visible.values():
        if (not isinstance(names, list) or not all(isinstance(n, str) and n in entities for n in names)
                or len(set(names)) != len(names)):
            raise ValueError('on_screen must contain unique declared entity names')
    for text in [*entities, *entities.values(), *voices.values()]:
        plain(text)
    if plan['lines'] and plan.get('performance_contract') != 1:
        raise ValueError('long-form dialogue requires performance_contract: 1')
    for line in plan['lines']:
        plain(line['delivery'])
        for beat in line['performance']:
            for key in ('meaning', 'emotion', 'voice', 'action', 'focus', 'expression', 'listener'):
                if key in beat:
                    plain(beat[key])
            for point in beat.get('sync', []):
                plain(point['action'])
        if len(line['visibility']) > 1 and 'speech_by_shot' not in line:
            raise ValueError(f"{line['id']}: mark the exact speech_by_shot at each camera cut")
        for sid, view in line['visibility'].items():
            if (line['speaker'] in visible[sid]) != (view == '画内'):
                raise ValueError(f"{line['id']}/{sid}: speaker visibility conflicts with on_screen")
    for time, edge in boundaries.items():
        for state in [*edge['incoming'].values(), *edge['outgoing'].values()]:
            plain(state)
        if time in inside:
            if edge.get('mode') != 'continue' or edge['outgoing'] != edge['incoming']:
                raise ValueError('continuous shot requires identical handoff states and mode continue')
            plain(edge.get('motion'))
        elif edge.get('mode', 'cut') != 'cut' or 'anchor' in edge:
            raise ValueError('a true camera cut must use cut mode without a continuation anchor')
    for edge in [*boundaries.values(), data]:
        if 'anchor' not in edge:
            continue
        anchor = edge['anchor']
        evidence([anchor], base)
        if mode != 'multimodal' or anchor.get('kind') not in ('video', 'image', 'review'):
            raise ValueError('anchor requires multimodal image, video or segment review')
        if anchor['kind'] == 'review' and edge is data:
            raise ValueError('review must belong to a preceding take of this plan')
        if anchor['kind'] == 'video' and not interval(anchor, math.inf):
            raise ValueError('video anchor needs a clean start/end range in reference seconds')
    assets = data.get('assets')
    if not isinstance(assets, list):
        raise ValueError('declare assets, including an empty array when using only text')
    if assets:
        evidence(assets, base)
    bound, used = set(), set()
    shot_order = [s['id'] for s in plan['shots']]
    for item in assets:
        role, who = item.get('role'), item.get('entity')
        if mode == 'text_only' or mode == 'product_image_only' and role != 'product':
            raise ValueError('asset violates reference mode')
        if role == 'storyboard':
            cells = item.get('cells')
            if not isinstance(cells, dict) or not cells or cells.keys() - visible.keys() or used.intersection(cells):
                raise ValueError('storyboard cells require unique assigned shots')
            used.update(cells)
            numbers = []
            for sid in shot_order:
                if sid in cells:
                    if not isinstance(cells[sid], list) or not cells[sid]:
                        raise ValueError('storyboard requires cell numbers')
                    numbers.extend(cells[sid])
            size = item.get('grid_size', 12)
            if type(size) is not int or size not in (12, 16):
                raise ValueError('storyboard grid_size must be 12 or 16')
            if (not all(type(n) is int and 1 <= n <= size for n in numbers)
                    or sorted(set(numbers)) != numbers):
                raise ValueError(f'storyboard cells must follow viewing order from 1 to {size}')
        elif role in ('product', 'character', 'sound'):
            if who not in entities or (role == 'sound' and who not in people) or (role, who) in bound:
                raise ValueError('bind one master reference per role and entity')
            bound.add((role, who))
        else:
            raise ValueError('unknown master reference role')
        expected = 'audio' if role == 'sound' else 'image'
        if item.get('kind', expected) != expected:
            raise ValueError('reference type conflicts with role')


def local_shots(plan, data, start, end):
    result = []
    for source in plan['shots']:
        a, b = max(source['start'], start), min(source['end'], end)
        if a >= b:
            continue
        shot = deepcopy(source)
        if a == source['start'] and b == source['end']:
            for key in ('visual', 'camera'):
                shot[key] = rebase(source[key], source, start)
        else:
            parts = [p for p in data['parts'][source['id']] if a <= p['start'] and p['end'] <= b]
            if not parts or parts[0]['start'] != a or parts[-1]['end'] != b:
                raise ValueError('cannot infer action inside a continuous shot')
            if ('source_audit' in plan and plan.get('director_contract') != 1
                    and any(p['camera'] != source['camera'] for p in parts)):
                raise ValueError('camera changes need separate observed framing beats')
            if plan.get('director_contract') == 1:
                # Use only source samples inside this take, never the whole-shot endpoints.
                proof = shot['camera_proof']
                if any(p['camera'] != proof['description'] for p in parts):
                    raise ValueError('camera changes need separate observed framing beats')
                proof['frames'] = [dict(f, offset=offset(f['offset'], offset(a, source['start'])))
                                   for f in proof['frames']
                                   if offset(a, source['start']) <= f['offset'] < offset(b, source['start'])]
                shot['anchors'] = [word for part in parts for word in part['anchors']]
                if any(not p['anchors'] for p in parts):
                    raise ValueError('missing part action anchors')
            for key in ('visual', 'camera'):
                if key == 'camera' and plan.get('director_contract') == 1:
                    shot[key] = proof['description']
                    continue
                shot[key] = '同一镜头连续完成。' + ' '.join(
                    f"{sec(offset(p['start'], start))}—{sec(offset(p['end'], start))}秒 "
                    + rebase(p[key], p, start) for p in parts)
        shot.update(start=a, end=b)
        result.append(shot)
    return result


def reviewed_frame(anchor, base, previous, evidence):
    """Follow an explicit inspection receipt only if it covers the intended, unchanged take."""
    path = (base / anchor['file']).resolve()
    raw = path.read_bytes()
    report = loads(raw)
    expected = hashlib.sha256(json_bytes(previous)).hexdigest()
    if (not isinstance(report, dict) or hashlib.sha256(raw).hexdigest() != anchor['sha256']
            or report.get('plan_sha256') != expected):
        raise ValueError('review is for a different preceding segment plan')
    handoff = report.get('handoff', {})
    frame = handoff.get('frame')
    if (not frame or handoff.get('crossing_lines') != [] or handoff.get('cut_at') != previous['duration']
            or handoff['cut_at'] != handoff.get('requested') or frame.get('file') != 'handoff.png'
            or not 0 <= frame['time'] < handoff['cut_at']):
        raise ValueError('review has no clean frame at the planned join or cuts through speech')
    image = (path.parent / 'handoff.png').relative_to(base.resolve())
    item = dict(kind='image', file=image.as_posix(), sha256=frame['sha256'], review_time=frame['time'])
    evidence([item], base)
    return item


def configure(local, data, mapping):
    """Rebuild the scope from this segment alone. Never copy global upload numbers."""
    shots = local['shots']
    ids = [s['id'] for s in shots]
    visible = data['on_screen']
    present = {n for sid in ids for n in visible[sid]}
    spoken = {line['speaker'] for line in local['lines']}
    stock = data['entities']
    sections = [f"独立生成{sec(local['duration'])}秒，从0秒开始，共{len(shots)}个镜头。"
                + data['stable_setup']]
    mapping['voices'] = {name: data['voices'][name] for name in stock if name in spoken}
    for name, desc in stock.items():
        if name in present:
            sections.append(f'{name}。{desc}')
        if name in spoken:
            sections.append(f"{name}的声音。{data['voices'][name]}")
    refs, counts = [], {}

    def bind(item, kind, role, directive):
        slot = counts[kind] = counts.get(kind, 0) + 1
        token = f'@{KINDS[kind]}{slot}'
        refs.append(dict(item, token=token, kind=kind, role=role, slot=slot, purpose=directive))
        sections.append(f'{token} {directive}')

    incoming, outgoing = mapping['incoming'], mapping['outgoing']
    anchor = (incoming if incoming else data).get('anchor')
    if anchor:
        usage = '用作首帧构图、姿态、光线依据。首帧后动作继续。'
        if anchor['kind'] == 'video':
            usage = (f"仅取素材内{sec(anchor['start'])}—{sec(anchor['end'])}秒的运动和结束前最后一帧，"
                     '从此状态向前运动，忽略其余内容、原声及黑场，不回放。')
        bind(anchor, anchor['kind'], 'motion', usage)
    for name in sorted(spoken):
        if not any(x.get('entity') == name and x['role'] == 'sound' for x in data['assets']):
            mapping['warnings'].append(f'{name} 仅有声音文字描述，需听音比对或统一配音。')
    for ref in data['assets']:
        name, role = ref.get('entity'), ref['role']
        if role == 'sound' and name in spoken:
            bind(ref, 'audio', role, f'只参考{name}的音色、口音和气息，不复述素材台词。')
        elif role in ('product', 'character') and name in present:
            usage = '只取实物外形、比例和包装印刷，不能增加台词或操作。' if role == 'product' else '仅锁定长相、体型和服饰。'
            bind(ref, 'image', role, name + '。' + usage)
        elif role == 'storyboard':
            cells = {sid: ref['cells'][sid] for sid in ids if sid in ref['cells']}
            if not cells:
                continue
            for sid in cells:
                actions = data.get('parts', {}).get(sid, [])
                selected = [p for p in actions if mapping['source_start'] <= p['start']
                            and p['end'] <= mapping['source_end']]
                if len(actions) == len(selected):
                    continue
                if (any(not isinstance(p.get('cells'), list) or not p['cells']
                        or not all(type(n) is int for n in p['cells']) for p in actions)
                        or [n for p in actions for n in p['cells']] != cells[sid]):
                    raise ValueError('split take requires action-specific cells matching the storyboard')
                cells[sid] = [n for p in selected for n in p['cells']]
            links = '，'.join(f"{sec(s['start'])}—{sec(s['end'])}秒用第"
                             + '、'.join(map(str, cells[s['id']])) + '格'
                             for s in shots if s['id'] in cells)
            bind(dict(ref, cells=cells), 'image', 'scene', links + '。按行从左至右，格子是动作节点，镜内不切。')
    for edge, direction, sid, label in ((incoming, 'incoming', ids[0], '首帧'),
                                         (outgoing, 'outgoing', ids[-1], '末帧')):
        if not edge:
            continue
        states = ' '.join(f'{n}。{edge[direction][n]}' for n in visible[sid])
        if edge.get('mode') == 'continue':
            states += ' 连续镜头保持运动方向、速度和焦点。' + edge['motion']
            if direction == 'incoming' and not anchor:
                mapping['warnings'].append('续拍缺少实拍接点素材，先核对接点和运动再生成。')
        if states:
            sections.append(f'仅约束{label}。' + states)
    for shot in shots:
        names = visible[shot['id']]
        shot['visual'] = ('本镜出场主体为' + '、'.join(names) + '。' if names else
                          '本镜无登记人物或产品出场。') + shot['visual']
    local['setup'] = '\n'.join(sections)
    adapt(local, 'jimeng', assets=refs, reference_mode=data['reference_mode'])
    mapping.update(assets=refs, reference_mode=data['reference_mode'],
                   setup_review='本段已按局部时间、实际出场和上传顺序编排，核对动作与声音后使用。')


def handoff_files(local, mapping):
    rows = ['# 本段上传清单', '', '路径相对交接表所在目录。只上传下列文件，编号按素材类型分别从 1 开始。']
    for ref in mapping['assets']:
        rows.append(f"- {ref['token']}  {ref['file']}  {ref['purpose']}")
    if not mapping['assets']:
        rows.append('本段无需上传素材。')
    rows.extend(['', '## 交接检查', '', *['- ' + w for w in mapping['warnings']]])
    tracks = {a['entity']: a['file'] for a in mapping['assets'] if a['role'] == 'sound'}
    voice_sheet = [f"{name}　{description}　{tracks.get(name, '仅文字描述')}"
                   for name, description in mapping['voices'].items()]
    voice_sheet.append(audio_text(local))
    return {'assets.json': json_bytes(mapping['assets']),
            'uploads.md': ('\n'.join(rows) + '\n').encode(),
            'audio.md': '\n\n'.join(voice_sheet).encode()}


def timeline(plans, receipt):
    """A cutting sheet for editors, never pasted into a generation request."""
    rows = ['# 全片交接和校对', '', '按全片时间拼接。各段单独生成，使用各自的上传清单和局部时间。',
            '每次接画先核对两侧姿态、手指、握持点、镜头速度、光线和声音。听一遍整句，确认没有重说或吞字。']
    rows.extend(['', f"全片 {sec(receipt['source_duration'])} 秒，单段上限 {sec(receipt['max_duration'])} 秒，"
                 f"共 {len(plans)} 段，逐一复核 {len(plans)-1} 个接点。", '',
                 '|段号|全片秒数|段内秒数|起点|交付文件|', '|---|---|---|---|---|'])
    for entry in receipt['segments']:
        n, start = entry['segment'], entry['source_start']
        folder = f'segment-{n:03d}'
        join = '开场' if n == 1 else ('同镜续拍' if start in receipt['continuous_joins'] else '切镜')
        rows.append(f"|{n}|{sec(start)}—{sec(entry['source_end'])}|0—{sec(entry['local_end'])}|{join}|"
                    f"[提示词]({folder}/prompt.md) · [上传]({folder}/uploads.md) · [配音]({folder}/audio.md)|")
    for local, entry in zip(plans, receipt['segments']):
        origin = entry['source_start']
        def clock(t):
            return sec(offset(round(t / receipt['timing_scale'], 6) if 'timing_scale' in receipt else t, -origin))
        rows.extend(['', f"## 第 {entry['segment']} 段 · 全片 {sec(origin)}—{sec(entry['source_end'])} 秒", ''])
        if origin:
            rows.append('同镜续拍，按接点前的有效画面和运动接入。' if origin in receipt['continuous_joins']
                        else '此处按计划切镜，核对切换后的机位和站位。')
        for shot in local['shots']:
            a, b, sid = shot['start'], shot['end'], shot['id']
            rows.append(f"- {sid}　全片 {clock(a)}—{clock(b)} 秒　段内 {sec(a)}—{sec(b)} 秒　{shot['camera']}")
            for line in local['lines']:
                if sid not in line['visibility']:
                    continue
                text = line.get('speech_by_shot', {}).get(sid, line['text'])
                x, y = max(a, line['start']), min(b, line['end'])
                rate = len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9]+', text)) / (y-x)
                rows.append(f"  - {sec(x)}—{sec(y)} 秒　{line['speaker']} {line['visibility'][sid]} “{text}”"
                            f"　约 {rate:.1f} 字/秒" + ('　偏密，请试听并复核时长' if rate > 7 else ''))
        rows.extend('- 待核对　' + w for w in entry['warnings'])
    return '\n'.join(rows) + '\n'
