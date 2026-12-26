"""Package independent generation takes at reviewed cuts or continuous-action boundaries."""
import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from prompt_contract import TAKE_LIMIT, check, render, fit_fifteen, units, PromptOverflow
import segment_continuity as continuity_v2
import segment_delivery
import source_audit
from segment_continuity import offset
from revise_plan import loads


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def fingerprint(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def evidence(items, base):
    if not isinstance(items, list) or not items:
        raise ValueError('continuity requires file SHA-256 evidence')
    receipts = []
    base = base.resolve()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('file'), str) or not item['file']:
            raise ValueError('evidence item requires a file')
        path = Path(item['file'])
        if not path.is_absolute():
            path = base / path
        path = path.resolve()
        if not path.is_relative_to(base):
            raise ValueError('continuity evidence must stay within its declared base directory')
        if not path.is_file() or fingerprint(path) != item.get('sha256'):
            raise ValueError('continuity evidence file missing or changed')
        receipts.append(copy.deepcopy(item))
    return receipts


def validate_continuity(value, raw, cuts, base):
    if not isinstance(value, dict) or value.get('base_sha256') != digest(raw):
        raise ValueError('continuity base_sha256 must bind the exact source plan bytes')
    entities = value.get('entities')
    if not isinstance(entities, dict) or not entities:
        raise ValueError('continuity entities must describe stable identities')
    for entity, description in entities.items():
        if not isinstance(entity, str) or not entity or not isinstance(description, str) or not description.strip():
            raise ValueError('entity ids and identity descriptions must be nonempty strings')
    evidence(value.get('entity_evidence'), base)
    boundaries = value.get('boundaries')
    if not isinstance(boundaries, list):
        raise ValueError('continuity boundaries must be a list')
    result = {}
    for boundary in boundaries:
        if not isinstance(boundary, dict):
            raise ValueError('continuity boundary must be an object')
        time = boundary.get('time')
        if not number(time) or time not in cuts or time in result:
            raise ValueError('continuity time must be a unique real interior shot cut')
        for direction in ('outgoing', 'incoming'):
            states = boundary.get(direction)
            if (not isinstance(states, dict) or set(states) != set(entities)
                    or any(not isinstance(state, str) or not state.strip() for state in states.values())):
                raise ValueError('each boundary must state outgoing/incoming for every entity, including absence')
        evidence(boundary.get('evidence'), base)
        result[time] = copy.deepcopy(boundary)
    return entities, result


def choose_cuts(duration, maximum, minimum, usable, blocked, interior, fits=None):
    """Choose the fewest takes, then the fewest internal joins, then later cuts."""
    # Keep one successor per boundary. Only examine the next take's time window.
    points = [0, *usable, duration]
    paths = {duration: (0, 0, None)}
    for i in range(len(points) - 2, -1, -1):
        start = points[i]
        best = None
        for j in range(i + 1, len(points)):
            stop = points[j]
            span = offset(stop, start)
            if span > maximum:
                break
            if span < minimum or stop not in paths:
                continue
            if fits and not fits(start, stop):
                continue
            count, joins, _ = paths[stop]
            score = (count + 1, joins + int(stop in interior))
            if best is None or score <= best[:2]:
                best = (*score, stop)
        if best:
            paths[start] = best
    if 0 not in paths:
        raise ValueError(f'no generation-ready split within {minimum:g}–{maximum:g}s; '
                         f'need an evidence-backed handoff outside speech; '
                         f'available={usable}, speech-blocked cuts={blocked}')
    selected = [0]
    while selected[-1] != duration:
        selected.append(paths[selected[-1]][2])
    return selected


def local_plan(plan, continuity, start, end, version, boundaries, legacy_states=False):
    """Use the same clock conversion for complete takes and safe storyboard retakes."""
    source_shots = (continuity_v2.local_shots(plan, continuity, start, end) if version == 2 else
                    [s for s in plan['shots'] if start <= s['start'] and s['end'] <= end])
    source_lines = [line for line in plan['lines'] if start <= line['start'] < end]
    local = {key: copy.deepcopy(plan[key]) for key in ('setup',)}
    if 'director_contract' in plan:
        local['director_contract'] = plan['director_contract']
    if 'performance_contract' in plan:
        local['performance_contract'] = plan['performance_contract']
    local.update(duration=offset(end, start), shots=copy.deepcopy(source_shots), lines=copy.deepcopy(source_lines),
                 authoritative_copy=''.join(line['text'] for line in source_lines))
    state_parts = []
    if legacy_states:
        state_parts.append('本段独立生成，人物和物品稳定身份如下。\n' + '\n'.join(
            f'{entity}。{description}' for entity, description in continuity['entities'].items()))
        if start:
            state_parts.append('本段首帧采用以下人物与物品状态；仅约束首帧。\n' + '\n'.join(
                f'{entity}。{state}' for entity, state in boundaries[start]['incoming'].items()))
        if end != plan['duration']:
            state_parts.append('本段末帧采用以下人物与物品状态；仅约束末帧。\n' + '\n'.join(
                f'{entity}。{state}' for entity, state in boundaries[end]['outgoing'].items()))
        local['setup'] += '\n\n' + '\n\n'.join(state_parts)
    # v2 already rebases embedded source timestamps in local_shots.
    if version == 1 and start:
        for shot in local['shots']:
            for key in ('visual', 'camera'):
                if continuity_v2.STAMP.search(shot[key]):
                    shot[key] = continuity_v2.rebase(shot[key], shot, start)
    for item in local['shots'] + local['lines']:
        item['start'] = offset(item['start'], start)
        item['end'] = offset(item['end'], start)
    for line in local['lines']:
        for key in ('performance', 'performance_en'):
            for beat in line.get(key, []):
                beat['start'] = offset(beat['start'], start)
                beat['end'] = offset(beat['end'], start)
                for point in beat.get('sync', []):
                    point['time'] = offset(point['time'], start)
    return local


def segment(raw, maximum=TAKE_LIMIT, continuity=None, continuity_base=None, minimum=0):
    """Return draft plans and a receipt. Semantic truth of cuts/states needs review."""
    plan = loads(raw)
    if not isinstance(plan, dict):
        raise ValueError('plan must be an object')
    source_audit.verify_plan(plan)
    if 'source_audit' in plan and continuity is not None:
        if plan['source_audit'].get('continuity_sha256') != source_audit.continuity_signature(continuity):
            raise ValueError('agent_review: verify continuity against original before splitting')
    if not number(maximum) or maximum <= 0:
        raise ValueError('max-duration must be a positive finite number')
    maximum = min(maximum, TAKE_LIMIT)
    if not number(minimum) or not 0 <= minimum <= maximum:
        raise ValueError('min-duration must be between 0 and max-duration')
    try:
        errors, warnings = check(plan)
    except (TypeError, KeyError, AttributeError) as exc:
        raise ValueError('invalid source plan structure') from exc
    if errors:
        raise ValueError('invalid source plan: ' + '\n'.join(errors))
    # The upstream checker allows tiny timing tolerances. Splitting must not conceal gaps.
    previous = 0
    for shot in plan['shots']:
        if shot['start'] != previous:
            raise ValueError('source shots need exact contiguous boundaries; do not round or retime')
        previous = shot['end']
    if previous != plan['duration']:
        raise ValueError('source shots must end at the exact source duration')
    cuts = [shot['end'] for shot in plan['shots'][:-1]]
    version = continuity.get('schema_version', 1) if isinstance(continuity, dict) else 1
    if type(version) is not int or version not in (1, 2):
        raise ValueError('unsupported continuity schema_version')
    inside = continuity_v2.split_points(continuity, plan) if version == 2 else set()
    cuts = sorted(set(cuts) | inside)
    blocked = [cut for cut in cuts if any(line['start'] < cut < line['end'] for line in plan['lines'])]
    boundaries = {}
    if continuity is not None:
        base = Path(continuity_base or '.')
        _, boundaries = validate_continuity(continuity, raw, cuts, base)
        if version == 2:
            continuity_v2.validate(continuity, plan, boundaries, inside, base, evidence)
    duration = plan['duration']
    usable = sorted(boundaries.keys() - set(blocked))
    fitted = fit_fifteen(plan) if maximum == 15 and 15 < duration <= 17.1 else None

    def candidate(a, b):
        take = local_plan(plan, continuity, a, b, version, boundaries, legacy_states=version == 1
                          and (a != 0 or b != duration))
        if version == 2:
            entry = dict(source_start=a, source_end=b, incoming=copy.deepcopy(boundaries.get(a)),
                         outgoing=boundaries.get(b), warnings=[])
            # For sizing only. The selected join still requires a verified frame below.
            incoming = entry['incoming']
            if incoming and incoming.get('anchor', {}).get('kind') == 'review':
                incoming['anchor'] = {'kind': 'image'}
            continuity_v2.configure(take, continuity, entry)
        return take

    def within_budget(a, b):
        try:
            render(candidate(a, b))
        except PromptOverflow:
            return False
        return True

    if fitted and usable:
        try:
            render(fitted)
        except PromptOverflow:
            fitted = None
    if fitted:
        selected = [0, duration]
    else:
        selected = choose_cuts(duration, maximum, minimum, usable, blocked, inside)
        if usable and any(not within_budget(a, b) for a, b in zip(selected, selected[1:])):
            warnings.append('4000 character limit: reselected reviewed boundaries')
            selected = choose_cuts(duration, maximum, minimum, usable, blocked, inside, within_budget)
    segments, mappings = [], []
    for index, (start, end) in enumerate(zip(selected, selected[1:]), 1):
        local = local_plan(plan, continuity, start, end, version, boundaries,
                           legacy_states=version == 1 and len(selected) > 2)
        if fitted:
            local = fit_fifteen(local)
            if local is None:
                raise ValueError('cannot safely retime this take')
        # Visibility references stay on original shot IDs; no sentence is duplicated.
        local_errors, local_warnings = check(local)
        if local_errors:
            raise ValueError('invalid local plan: ' + '\n'.join(local_errors))
        segments.append(local)
        mappings.append(dict(segment=index, source_start=start, source_end=end,
                             local_start=0, local_end=local['duration'],
                             shot_ids=[s['id'] for s in local['shots']],
                             line_ids=[line['id'] for line in local['lines']],
                             incoming=copy.deepcopy(boundaries[start]) if start else None,
                             outgoing=copy.deepcopy(boundaries[end]) if end != duration else None,
                             status='draft', semantic_review='unreviewed',
                             setup_review='Source setup is inherited verbatim. Review whole-video timing, shot counts and global poses for this local segment.',
                             warnings=local_warnings))
        if version == 2:
            edge = mappings[-1]['incoming']
            if edge and edge.get('anchor', {}).get('kind') == 'review':
                edge['review'] = edge['anchor']
                edge['anchor'] = continuity_v2.reviewed_frame(edge['review'], base, segments[-2], evidence)
            continuity_v2.configure(local, continuity, mappings[-1])
        if 'source_audit' in plan:
            # The next take may bind a review of these exact serialized bytes.
            local['source_audit'] = dict(plan['source_audit'], plan_sha256=source_audit.seal(local))
    if [line['id'] for local in segments for line in local['lines']] != [line['id'] for line in plan['lines']]:
        raise ValueError('speech mapping lost, repeated or reordered a source line')
    receipt = dict(schema_version=version, status='draft', semantic_review='unreviewed',
                   generation_quality='not_evaluated', automatic_upload=False,
                   structural_handoff_ready=True,
                   source_plan_sha256=digest(raw), max_duration=maximum, source_duration=duration,
                   selected_cuts=selected[1:-1], speech_blocked_cuts=blocked,
                   segments=mappings, warnings=warnings,
                   scope='real-cut and handoff integrity; source cuts, identities and state semantics require review')
    if fitted:
        receipt['timing_scale'] = 15 / duration
        receipt['warnings'].append(f'Retimed {duration}s to 15s. Recheck all speech, hand contacts and sound cues.')
    if version == 2:
        receipt.update(min_duration=minimum, continuous_joins=[t for t in selected if t in inside],
                       scope='local timing, media bindings and speech integrity; compare each rendered take')
    elif len(segments) > 1:
        receipt['warnings'].append('Review preserved setup for whole-video timing or shot-count wording before generation.')
    source_audit.verify_split(plan, segments, receipt)
    return segments, receipt


def write_segments(plan_file, output, maximum=TAKE_LIMIT, continuity_file=None, minimum=0):
    plan_file, output = Path(plan_file), Path(output).absolute()
    raw = plan_file.read_bytes()
    continuity_raw = Path(continuity_file).read_bytes() if continuity_file else None
    continuity = loads(continuity_raw) if continuity_raw is not None else None
    plans, receipt = segment(raw, maximum, continuity,
                             Path(continuity_file).resolve().parent if continuity_file else None, minimum)
    if continuity_raw is not None:
        receipt['continuity_sha256'] = digest(continuity_raw)
    # Cooperative exclusive publication lock protects simultaneous calls of this tool.
    lock = output.parent / ('.' + output.name + '.segment.lock')
    descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(descriptor)
    try:
        if output.exists() or output.is_symlink():
            raise FileExistsError('output directory already exists')
        with tempfile.TemporaryDirectory(prefix='.segment-', dir=output.parent) as temporary:
            folder = Path(temporary)
            for i, local in enumerate(plans, 1):
                directory = folder / f'segment-{i:03d}'
                directory.mkdir()
                plan_raw = (json.dumps(local, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
                prompt_raw = render(local).encode('utf-8')
                (directory / 'plan.json').write_bytes(plan_raw)
                (directory / 'prompt.md').write_bytes(prompt_raw)
                receipt['segments'][i-1].update(plan_sha256=digest(plan_raw), prompt_sha256=digest(prompt_raw),
                                                prompt_units=units(prompt_raw.decode('utf-8')))
                if receipt['schema_version'] == 2:
                    entry = receipt['segments'][i-1]
                    files = continuity_v2.handoff_files(local, entry)
                    for name, raw_file in files.items():
                        (directory / name).write_bytes(raw_file)
                    entry['handoff_sha256'] = {name: digest(payload) for name, payload in files.items()}
            if receipt['schema_version'] == 2:
                (folder / 'timeline.md').write_text(continuity_v2.timeline(plans, receipt), encoding='utf-8')
            if receipt['source_duration'] > TAKE_LIMIT:
                source = loads(raw)
                def subset(start, end):
                    return local_plan(source, continuity, start, end, 2, {})
                receipt['delivery'] = segment_delivery.publish(
                    folder, plans, receipt, continuity, Path(continuity_file).resolve().parent, subset)
            (folder / 'segments.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2,
                                                            allow_nan=False) + '\n', encoding='utf-8')
            if output.exists() or output.is_symlink():
                raise FileExistsError('output directory already exists')
            os.rename(folder, output)
    finally:
        lock.unlink()
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--max-duration', type=float, default=TAKE_LIMIT, help='Model limit in seconds, capped at 30')
    parser.add_argument('--min-duration', type=float, default=0)
    parser.add_argument('--continuity', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        receipt = write_segments(args.plan, args.output, args.max_duration, args.continuity, args.min_duration)
        print(json.dumps(dict(output=str(args.output.resolve()), status=receipt['status'],
                              semantic_review=receipt['semantic_review'],
                              duration=receipt['source_duration'], max_duration=receipt['max_duration'],
                              segments=len(receipt['segments']), joins=len(receipt['selected_cuts']),
                              **receipt.get('delivery', {})), ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
