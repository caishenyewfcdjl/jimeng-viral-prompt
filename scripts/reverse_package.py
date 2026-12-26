"""Compile evidence-linked observations into the existing strict delivery contract.

No vision, translation, model call, upload, or semantic approval is performed.
"""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile

import prompt_contract
import source_audit
from revise_plan import loads


ROLES = {'initial', 'action', 'ending', 'performance', 'state', 'scene', 'camera', 'sound', 'transition'}
CHANNELS = {'frame', 'clip', 'audio', 'request', 'product_image'}
STATUSES = {'observed', 'inferred', 'unknown', 'user_requested'}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def read_json(path):
    return loads(Path(path).read_bytes())


def object_list(data, key, errors):
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        errors.append(key + ' must be object list')
        return []
    return value


def indexed(items, label, errors):
    result = {}
    for item in items:
        key = item.get('id')
        if not text(key) or key in result:
            errors.append(label + ': missing/duplicate id')
        else:
            result[key] = item
    return result


def check_details(shot, facts, verified, tolerance):
    """Bind scene, contact and sound notes to this shot, not generic defaults."""
    sid = shot['id']
    review = shot.get('details')
    if not isinstance(review, dict):
        return [f'{sid}: missing details review']
    errors = []
    def observed(key, role, fields):
        fid = review.get(key)
        fact = facts.get(fid) if isinstance(fid, str) else None
        if (not fact or fid not in shot['fact_ids'] or fact['status'] != 'observed'
                or fact['role'] != role):
            errors.append(f'{sid}: {key} needs observed {role}')
            return
        for field in fields:
            match = re.search(field + r'：([^；\n]+)', fact['text'])
            if not match or match[1].strip(' 。') in ('', '未知', '待核', '同上'):
                errors.append(f'{sid}: {key} missing {field}')
        return fact

    observed('light', 'scene', ['光源', '投影', '明暗', '反光'])
    observed('space', 'scene', ['前景', '背景', '朝向'])
    for key, fields in [('hands', ['手指', '轨迹', '接触', '收势']),
                        ('entry', ['起点', '入画', '落点'])]:
        if key not in review:
            errors.append(f'{sid}: review {key}, use null only if absent')
        elif review[key] is not None:
            observed(key, 'action', fields)
    events = review.get('contacts')
    if not isinstance(events, list):
        return errors + [f'{sid}: contacts must be a list']
    if type(review.get('contact_count')) is not int or review['contact_count'] != len(events):
        errors.append(f'{sid}: contact count differs from the reviewed action')
    previous = -1
    for event in events:
        if not isinstance(event, dict):
            errors.append(f'{sid}: invalid contact')
            continue
        at, sound = event.get('time'), event.get('sound')
        hand = facts.get(review.get('hands')) if isinstance(review.get('hands'), str) else None
        if (not hand or hand.get('shot_id') != sid or hand.get('role') != 'action'
                or hand.get('status') != 'observed' or not number(at) or not hand['start'] <= at < hand['end'] or at <= previous):
            errors.append(f'{sid}: contact must be ordered inside hand action')
            continue
        previous = at
        views = [verified[k] for k in hand['evidence_ids']]
        if not any(e['channel'] == 'frame' and abs(e['start']-at) <= min(tolerance, .05)
                   or e['channel'] == 'clip' and e['start'] <= at < e['end'] for e in views):
            errors.append(f'{sid}: no image at contact {at}')
        if sound is None:
            if event.get('silent') is not True:
                errors.append(f'{sid}: missing sound or explicit silent contact')
            continue
        f = facts.get(sound) if isinstance(sound, str) else None
        if (not f or sound not in shot['fact_ids'] or f['role'] != 'sound'
                or f['status'] != 'observed' or event.get('silent')
                or abs(f['start'] - at) > min(tolerance, .05)
                or not any(verified[k]['channel'] == 'audio'
                           and verified[k]['start'] <= f['start'] < verified[k]['end']
                           for k in f['evidence_ids'])):
            errors.append(f'{sid}: contact {at} needs synchronized source audio')
    sounds = [e.get('sound') for e in events if isinstance(e, dict) and isinstance(e.get('sound'), str)]
    if len(sounds) != len(set(sounds)):
        errors.append(f'{sid}: do not reuse a single impact for several contacts')
    return errors


def check(data, base):
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ['root must be object'], warnings
    if data.get('schema_version') != 1:
        errors.append('schema_version must be 1')
    duration = data.get('duration')
    if not number(duration) or duration <= 0:
        return errors + ['invalid duration'], warnings
    tolerance = data.get('time_tolerance', .12)
    if not number(tolerance) or not 0 < tolerance <= .25:
        return errors + ['time_tolerance must be in (0, .25] seconds'], warnings
    if data.get('delivery', 'direct') not in ('direct', 'review_first'):
        errors.append('invalid delivery mode')
    if data.get('reference_mode') not in ('product_image_only', 'multimodal', 'text_only'):
        errors.append('invalid reference_mode')
    if not text(data.get('setup')):
        errors.append('setup missing')
    evidence = indexed(object_list(data, 'evidence', errors), 'evidence', errors)
    verified = {}
    for eid, item in evidence.items():
        channel, a, b = item.get('channel'), item.get('start'), item.get('end')
        if channel not in CHANNELS:
            errors.append(eid + ': invalid evidence channel')
        if channel in ('frame', 'clip', 'audio'):
            if not number(a) or not number(b) or not 0 <= a <= b <= duration:
                errors.append(eid + ': invalid evidence interval')
            elif channel != 'frame' and a == b:
                errors.append(eid + ': clip/audio needs nonzero interval')
            elif channel == 'frame' and a != b:
                errors.append(eid + ': a frame is one instant')
        try:
            path = base / item['path']
            if not path.is_file() or digest(path) != item.get('sha256'):
                raise ValueError('file missing or hash changed')
            verified[eid] = item
        except (OSError, KeyError, TypeError, ValueError) as exc:
            errors.append(eid + ': ' + str(exc))
    shots = object_list(data, 'shots', errors)
    shot_map = indexed(shots, 'shots', errors)
    for sid in shot_map:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', sid):
            errors.append('shot ids must be safe filenames')
    facts = indexed(object_list(data, 'facts', errors), 'facts', errors)
    entities = indexed(object_list(data, 'entities', errors), 'entities', errors)
    for eid, entity in entities.items():
        if entity.get('kind') not in ('person', 'prop', 'scene') or not text(entity.get('identity')):
            errors.append(eid + ': entity kind/identity missing')
        refs = entity.get('shot_ids')
        if not isinstance(refs, list) or not refs or not all(isinstance(s, str) and s in shot_map for s in refs):
            errors.append(eid + ': entity shot_ids invalid')
    used = set()
    previous = 0
    for shot in shots:
        sid = shot.get('id')
        if not prompt_contract.interval(shot, duration):
            errors.append(str(sid) + ': invalid shot time')
            continue
        if abs(shot['start'] - previous) > .001:
            errors.append(str(sid) + ': gap/overlap')
        previous = shot['end']
        refs = shot.get('fact_ids')
        if not isinstance(refs, list) or not refs or not all(isinstance(f, str) for f in refs):
            errors.append(str(sid) + ': fact_ids required')
            continue
        if len(refs) != len(set(refs)):
            errors.append(str(sid) + ': repeated fact')
        for fid in refs:
            if fid not in facts or facts[fid].get('shot_id') != sid:
                errors.append(str(sid) + ': fact does not belong to this shot: ' + fid)
            used.add(fid)
        emitted_roles = {facts[f].get('role') for f in refs if f in facts
                         and facts[f].get('status') in ('observed', 'user_requested')}
        if not {'initial', 'camera', 'ending'} <= emitted_roles:
            errors.append(str(sid) + ': initial/camera/ending needs supported facts')
    if abs(previous - duration) > .001:
        errors.append('shots do not cover duration')
    if used != set(facts):
        errors.append('orphan facts must be assigned to their shot or removed')
    for fid, fact in facts.items():
        sid = fact.get('shot_id')
        status, role = fact.get('status'), fact.get('role')
        if (not isinstance(sid, str) or sid not in shot_map or not isinstance(status, str)
                or status not in STATUSES or not isinstance(role, str) or role not in ROLES or not text(fact.get('text'))):
            errors.append(fid + ': invalid shot/status/role/text')
            continue
        entity_refs = fact.get('entity_ids', [])
        if (not isinstance(entity_refs, list) or not all(isinstance(e, str) and e in entities
                and sid in entities[e].get('shot_ids', []) for e in entity_refs)):
            errors.append(fid + ': entity reference missing or not present in this shot')
        if not isinstance(fact.get('temporal'), bool):
            errors.append(fid + ': temporal must explicitly distinguish change from static state')
        if role == 'action' and fact.get('temporal') is not True:
            errors.append(fid + ': actions require temporal evidence')
        shot = shot_map[sid]
        if (not prompt_contract.interval(fact, duration) or
                fact['start'] < shot['start'] or fact['end'] > shot['end']):
            errors.append(fid + ': fact interval escapes shot')
            continue
        if status in ('inferred', 'unknown'):
            warnings.append(fid + ': quarantined ' + status + '; excluded from prompt')
            continue
        refs = fact.get('evidence_ids')
        if (not isinstance(refs, list) or not refs or
                not all(isinstance(e, str) and e in verified for e in refs)):
            errors.append(fid + ': missing verified evidence')
            continue
        items = [verified[e] for e in refs]
        if status == 'user_requested':
            if not text(fact.get('request_quote')) or not any(e['channel'] == 'request' for e in items):
                errors.append(fid + ': user_requested needs quote and request evidence')
            continue
        expected = {'audio'} if role == 'sound' else {'frame', 'clip', 'product_image'}
        direct = [e for e in items if e['channel'] in expected]
        if not direct:
            errors.append(fid + ': evidence channel does not support fact')
        timed = [e for e in direct if e['channel'] != 'product_image']
        if not timed and direct and role != 'state':
            errors.append(fid + ': product image only supports product state, not source actions')
        for e in timed:
            if e['start'] < shot['start'] or e['end'] > shot['end']:
                errors.append(fid + ': evidence escapes shot')
            elif e['end'] < fact['start'] or e['start'] > fact['end']:
                errors.append(fid + ': evidence outside fact interval')
        visual_times = [t for e in timed if e['channel'] in ('frame', 'clip') for t in (e['start'], e['end'])]
        if role == 'initial' and (not visual_times or min(visual_times) > shot['start'] + tolerance):
            errors.append(fid + ': initial state needs evidence near shot start')
        if role == 'ending' and (not visual_times or max(visual_times) < shot['end'] - tolerance):
            errors.append(fid + ': ending state needs evidence near shot end')
        if fact.get('temporal') is True:
            clips = [e for e in timed if e['channel'] in ('clip', 'audio')
                     and e['start'] <= fact['start'] and e['end'] >= fact['end']]
            frames = [e for e in timed if e['channel'] == 'frame']
            if not clips and (len({e['start'] for e in frames}) < 2 or
                              len({e['sha256'] for e in frames}) < 2):
                errors.append(fid + ': temporal change needs covering clip or distinct frame times/bytes')
            elif not clips and (min(e['start'] for e in frames) > fact['start'] + tolerance
                                or max(e['end'] for e in frames) < fact['end'] - tolerance):
                errors.append(fid + ': temporal frames do not bracket the declared interval')
    required = data.get('required_anchors', [])
    if not isinstance(required, list) or not all(isinstance(f, str) and f in facts for f in required):
        errors.append('required_anchors must reference existing facts')
    else:
        for fid in required:
            if facts[fid].get('status') not in ('observed', 'user_requested'):
                errors.append(fid + ': required anchor unresolved')
    assets = object_list(data, 'assets', errors)
    indexed(assets, 'assets', errors)
    slots = set()
    for asset in assets:
        kind, slot, role = asset.get('kind'), asset.get('slot'), asset.get('role')
        if kind not in ('image', 'video', 'audio') or not isinstance(slot, int) or isinstance(slot, bool) or slot < 1:
            errors.append('asset kind/slot invalid')
            continue
        if (kind, slot) in slots:
            errors.append('duplicate upload slot')
        slots.add((kind, slot))
        if (not text(role) or not text(asset.get('description')) or not isinstance(asset.get('evidence_id'), str)
                or asset['evidence_id'] not in verified):
            errors.append('asset role/description/evidence missing')
        else:
            channel = verified[asset['evidence_id']]['channel']
            compatible = {'image': {'frame', 'product_image'}, 'video': {'clip'}, 'audio': {'audio'}}
            if channel not in compatible[kind]:
                errors.append('asset kind does not match evidence channel')
            if data.get('reference_mode') == 'product_image_only' and channel != 'product_image':
                errors.append('product_image_only requires product_image evidence, not a source frame')
        if data.get('reference_mode') == 'product_image_only' and (kind != 'image' or role != 'product'):
            errors.append('product_image_only forbids video/audio/scene/face reference assets')
        if data.get('reference_mode') == 'text_only':
            errors.append('text_only cannot declare uploaded assets')
    for kind in ('image', 'video', 'audio'):
        values = sorted(slot for k, slot in slots if k == kind)
        if values != list(range(1, len(values) + 1)):
            errors.append(kind + ': upload slots must be contiguous actual order')
    for q in object_list(data, 'open_questions', errors):
        if (not isinstance(q.get('shot_id'), str) or q['shot_id'] not in shot_map
                or not text(q.get('question')) or not text(q.get('next_evidence'))):
            errors.append('open question needs shot/question/next_evidence')
        elif (not prompt_contract.interval(q, duration) or q['start'] < shot_map[q['shot_id']]['start']
              or q['end'] > shot_map[q['shot_id']]['end']):
            errors.append('open question interval escapes shot')
    if not errors and ('detail_contract' in data or any('details' in s for s in shots)):
        if type(data.get('detail_contract')) is not int or data['detail_contract'] != 1:
            errors.append('detail_contract must be 1')
        else:
            for shot in shots:
                errors.extend(check_details(shot, facts, verified, tolerance))
    if not errors:
        try:
            plan = build_plan(data)
        except ValueError as exc:
            return [str(exc)], warnings
        e, w = prompt_contract.check(plan)
        errors.extend(e)
        warnings.extend(w)
        errors.extend(check_references(plan, slots))
        errors.extend(check_self_contained(plan, data['reference_mode']))
    warnings.append('Hashes/types validate declarations only; observation, translation and fidelity need review')
    return errors, warnings


def check_references(plan, slots):
    names = {'图片': 'image', '视频': 'video', '音频': 'audio', 'image': 'image', 'video': 'video', 'audio': 'audio'}
    return ['undeclared reference: @' + name + slot
            for name, slot in re.findall(r'@(图片|视频|音频|Image|Video|Audio)\s*(\d+)',
                                         json.dumps(plan, ensure_ascii=False), re.IGNORECASE)
            if (names[name.lower()], int(slot)) not in slots]


def check_self_contained(plan, mode):
    if mode != 'multimodal' and re.search(r'原片|原视频|源视频|参考视频|reference\s+video|source\s+video',
                                         json.dumps(plan, ensure_ascii=False), re.IGNORECASE):
        return ['describe all instructions without relying on an unprovided source/reference video']
    return []


def build_plan(data, english=False):
    """Both language routes use the same fact IDs, times, and literal dialogue."""
    key = 'text_en' if english else 'text'
    facts = {f['id']: f for f in data['facts']}
    setup = data['setup_en' if english else 'setup']
    names = {'image': '图片', 'video': '视频', 'audio': '音频'}
    assets = []
    for asset in data.get('assets', []):
        assets.append(f"@{names[asset['kind']]}{asset['slot']}：" + asset['description_en' if english else 'description'])
    if assets:
        setup += '\n' + '\n'.join(assets)
    shots = []
    evidence = {item['id']: item for item in data.get('evidence', [])}
    for shot in data['shots']:
        supported = [facts[f] for f in shot['fact_ids'] if facts[f]['status'] in ('observed', 'user_requested')]
        def timed(f):
            if f['role'] == 'initial':
                return f"(首态 {shot['start']:g}s) " + f[key]
            if f['role'] == 'ending':
                return f"(末态 {shot['end']:g}s) " + f[key]
            return f"({f['start']:g}–{f['end']:g}s) " + f[key]
        visual = '\n'.join(timed(f) for f in supported if f['role'] != 'camera')
        if 'details' in shot:
            for contact in shot['details']['contacts']:
                label = '接触瞬间，无额外拟音' if contact.get('silent') else '接触与现场声同步'
                visual += f"\n({contact['time']:g}–{contact['time']:g}s) {label}"
        camera = '\n'.join(timed(f) for f in supported if f['role'] == 'camera')
        shots.append(dict(id=shot['id'], start=shot['start'], end=shot['end'], visual=visual, camera=camera))
    lines = copy.deepcopy(data.get('lines', []))
    if english:
        for line in lines:
            line['speaker'], line['delivery'] = line['speaker_en'], line['delivery_en']
            if data.get('performance_contract') == 1:
                translated = line['performance_en']
                original = line['performance']
                if (not isinstance(translated, list) or len(translated) != len(original)
                        or not all(isinstance(b, dict) for b in translated)):
                    raise ValueError('performance_en must translate every original beat')
                for source_beat, target_beat in zip(original, translated):
                    structural = copy.deepcopy(target_beat)
                    for field in prompt_contract.PERFORMANCE_FIELDS + ('expression', 'listener'):
                        if field in source_beat:
                            if not text(target_beat.get(field)):
                                raise ValueError('performance_en needs explicit ' + field)
                            structural[field] = source_beat[field]
                    target_sync = structural.get('sync', [])
                    if not isinstance(target_sync, list) or len(target_sync) != len(source_beat.get('sync', [])):
                        raise ValueError('performance_en cannot change synchronization')
                    for source_point, target_point in zip(source_beat.get('sync', []), target_sync):
                        if not isinstance(target_point, dict) or not text(target_point.get('action')):
                            raise ValueError('performance_en needs explicit sync action')
                        target_point['action'] = source_point['action']
                    if structural != source_beat:
                        raise ValueError('performance_en cannot change beat timing, bindings or literal emphasis')
                line['performance'] = copy.deepcopy(translated)
    plan = dict(duration=data['duration'], setup=setup, authoritative_copy=data['authoritative_copy'], shots=shots, lines=lines)
    if data.get('preserve_timing'):
        plan['preserve_timing'] = True
    if 'director_contract' in data and not english:
        plan['director_contract'] = data['director_contract']
        for source, target in zip(data['shots'], shots):
            target['anchors'] = copy.deepcopy(source.get('anchors'))
            cams = [facts[k] for k in source['fact_ids'] if facts[k]['role'] == 'camera'
                    and facts[k]['status'] in ('observed', 'user_requested')]
            if len(cams) != 1 or (cams[0]['start'], cams[0]['end']) != (source['start'], source['end']):
                raise ValueError('one full observed camera fact per framing beat required')
            cam = cams[0]
            frames = [evidence[k] for k in cam['evidence_ids'] if evidence[k]['channel'] == 'frame']
            target['camera_proof'] = dict(basis=cam['status'], description=cam['text'], frames=[
                dict(offset=round(f['start'] - source['start'], 9), sha256=f['sha256'])
                for f in sorted(frames, key=lambda f: f['start'])])
    if 'performance_contract' in data:
        plan['performance_contract'] = data['performance_contract']
    return plan


def compile_package(source, output, english=False, audit=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    data = read_json(source)
    report = None
    if output.exists():
        raise ValueError('output already exists')
    if audit is None and data.get('detail_contract') == 1 and data.get('delivery', 'direct') == 'direct':
        return source_audit.start_review(source, output)
    if audit is not None:
        data, report = source_audit.preflight(source, audit, output, check)
        if data is None:
            return report
    errors, warnings = check(data, source.parent)
    if errors:
        raise ValueError('\n'.join(errors))
    plans = {'zh': build_plan(data)}
    if english:
        try:
            plans['en'] = build_plan(data, english=True)
            # Require meaningful supplied translations; never machine-fill omissions.
            if not text(plans['en']['setup']):
                raise KeyError('setup_en')
            for item in data['facts']:
                if item['status'] in ('observed', 'user_requested') and not text(item.get('text_en')):
                    raise KeyError(item['id'] + '.text_en')
            for asset in data.get('assets', []):
                if not text(asset.get('description_en')):
                    raise KeyError('description_en')
            for line in plans['en']['lines']:
                if not text(line['speaker']) or not text(line['delivery']):
                    raise KeyError('speaker_en/delivery_en')
            e, w = prompt_contract.check(plans['en'])
            if e:
                raise ValueError('\n'.join(e))
            ref_errors = check_references(plans['en'], {(a['kind'], a['slot']) for a in data.get('assets', [])})
            if ref_errors:
                raise ValueError('\n'.join(ref_errors))
            self_errors = check_self_contained(plans['en'], data['reference_mode'])
            if self_errors:
                raise ValueError('\n'.join(self_errors))
            warnings.extend(w)
        except KeyError as exc:
            raise ValueError('English route needs explicit complete translations: ' + str(exc)) from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.reverse-', dir=output.parent))
    try:
        direct = data.get('delivery', 'direct') == 'direct'
        limit = data.get('max_duration_seconds', prompt_contract.TAKE_LIMIT)
        if not number(limit) or limit <= 0:
            raise ValueError('invalid max_duration_seconds')
        limit = min(limit, prompt_contract.TAKE_LIMIT)
        long_form = plans['zh']['duration'] > limit
        if direct and limit == 15 and long_form:
            fitted = {locale: prompt_contract.fit_fifteen(plan) for locale, plan in plans.items()}
            if all(fitted.values()):
                source_plans = plans
                plans = fitted
                long_form = False
                warnings.append(f"Retimed {data['duration']}s to 15s. Compare source timing in timeline.md.")
            else:
                source_plans = None
        else:
            source_plans = None
        if direct and not long_form:
            try:
                for plan in plans.values():
                    prompt_contract.render(plan)
            except prompt_contract.PromptOverflow:
                if source_plans:
                    plans, source_plans = source_plans, None
                    warnings.pop()  # Revert the tentative 15-second fit before splitting.
                warnings.append('Prompt exceeds 4000 after compaction. Split on reviewed boundaries.')
                long_form = True
        status = 'waiting_for_review' if not direct else ('needs_segmentation' if long_form else 'draft')
        if long_form:
            warnings.append(f'Use segment_plan.py --max-duration {limit:g} with verified boundaries before delivery.')
        files = {}
        def write(name, value):
            path = temporary / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding='utf-8', newline='\n')
            files[name] = digest(path)
        if report:
            for lang, plan in plans.items():
                plan['source_audit'] = dict(source_sha256=report['source_sha256'],
                    review_sha256=report['review_sha256'], plan_sha256=source_audit.seal(plan))
                if 'continuity_sha256' in report:
                    plan['source_audit']['continuity_sha256'] = report['continuity_sha256']
            report.update(status='checked' if status == 'draft' else status, prompts={})
        if source_plans:
            write('source-plan.json', json.dumps(source_plans['zh'], ensure_ascii=False, indent=2) + '\n')
        write('plan.json', json.dumps(plans['zh'], ensure_ascii=False, indent=2) + '\n')
        if direct:
            if not long_form:
                write('prompt.md', prompt_contract.render(plans['zh']))
            if english:
                write('plan-en.json', json.dumps(plans['en'], ensure_ascii=False, indent=2) + '\n')
                if not long_form:
                    write('prompt-en.md', prompt_contract.render(plans['en']))
        if report:
            for lang, filename in [('zh', 'prompt.md'), ('en', 'prompt-en.md')]:
                if filename in files:
                    report['prompts'][lang] = source_audit.final_check(
                        plans[lang], (temporary / filename).read_text(encoding='utf-8'))
            write('audit.json', json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        timeline = ['# Timeline', '', 'Evidence-linked index; not a visual approval or VIDEO.md standard certification.', '']
        facts = {f['id']: f for f in data['facts']}
        bindings = {}
        for shot in data['shots']:
            sid = shot['id']
            timeline.append(f"- {shot['start']:g}–{shot['end']:g}s [{sid}](shots/{sid}.md)")
            rows = [f'# {sid}', '', f"{shot['start']:g}–{shot['end']:g}s", '']
            for fid in shot['fact_ids']:
                f = facts[fid]
                emitted = f['status'] in ('observed', 'user_requested')
                rows.append(f"- {fid} [{f['start']:g}–{f['end']:g}s; {f['status']}; {f['role']}; "
                            f"entities={','.join(f.get('entity_ids', []))}; emitted={emitted}]: {f['text']}")
                bindings[fid] = dict(shot_id=sid, role=f['role'], emitted=emitted,
                                     start=f['start'], end=f['end'], entity_ids=f.get('entity_ids', []),
                                     evidence_ids=f.get('evidence_ids', []), text_sha256=hashlib.sha256(f['text'].encode()).hexdigest())
                if english and emitted:
                    bindings[fid]['text_en_sha256'] = hashlib.sha256(f['text_en'].encode()).hexdigest()
            write(f'shots/{sid}.md', '\n'.join(rows) + '\n')
        write('timeline.md', '\n'.join(timeline) + '\n')
        write('entities.json', json.dumps(data.get('entities', []), ensure_ascii=False, indent=2) + '\n')
        questions = data.get('open_questions', [])
        write('open-questions.json', json.dumps(questions, ensure_ascii=False, indent=2) + '\n')
        focus = sorted({t for q in questions for t in (q['start'], (q['start'] + q['end']) / 2, q['end'])})
        write('focus-times.json', json.dumps(focus) + '\n')
        write('VIDEO.md', '# Reverse package\n\nStatus: ' + status +
              '\n\nRead [timeline](timeline.md), then only the shot files needed.\n'
              '\nThis is a local navigation index, not a claim of videomd schema compatibility.\n'
              '\nNo model, translation service, upload, or generation was invoked.\n')
        receipt = dict(schema_version=1, status=status,
                       source_sha256=digest(source), files=files, facts=bindings,
                       evidence={e['id']: dict(sha256=e['sha256'], channel=e['channel']) for e in data['evidence']},
                       semantic_review='agent_source_reviewed' if report else 'pending', translation_review='pending' if english else 'not_requested',
                       warnings=warnings, generation_called=False, uploaded=False)
        (temporary / 'manifest.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n',
                                                encoding='utf-8', newline='\n')
        # Rename is atomic for one local filesystem; never merge into an old result.
        if output.exists():
            raise ValueError('output appeared during compilation')
        temporary.rename(output)
        return receipt
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--english', action='store_true', help='Use explicitly supplied translations; preserve spoken words')
    parser.add_argument('--audit', type=Path, help='Independent source comparison by the Agent')
    args = parser.parse_args()
    try:
        source = read_json(args.source)
        if not isinstance(source, dict):
            raise ValueError('root must be object')
        if source.get('detail_contract') != 1:
            raise ValueError('缺少光影、空间、手部与同期声核对，见 references/jimeng-prompt.md detail_contract: 1')
        if source.get('director_contract') != 1:
            raise ValueError('新原片复刻须先核对景别和运镜，见 references/jimeng-prompt.md 及 director_contract: 1')
        result = compile_package(args.source, args.output, args.english, args.audit)
        print(json.dumps(dict(status=result['status'], warnings=result['warnings']), ensure_ascii=False, indent=2))
    except (ValueError, TypeError, OSError, KeyError, RuntimeError) as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
