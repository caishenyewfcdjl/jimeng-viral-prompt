"""Package an evidence-bound plan at real shot cuts without splitting speech."""
import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from prompt_contract import check, render
from revise_plan import loads


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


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
        if not path.is_file() or digest(path.read_bytes()) != item.get('sha256'):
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


def segment(raw, maximum, continuity=None, continuity_base=None):
    """Return draft plans and a receipt. Semantic truth of cuts/states needs review."""
    plan = loads(raw)
    if not isinstance(plan, dict):
        raise ValueError('plan must be an object')
    if not number(maximum) or maximum <= 0:
        raise ValueError('max-duration must be a positive finite number')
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
    blocked = [cut for cut in cuts if any(line['start'] < cut < line['end'] for line in plan['lines'])]
    entities, boundaries = {}, {}
    if continuity is not None:
        entities, boundaries = validate_continuity(continuity, raw, cuts, Path(continuity_base or '.'))
    duration = plan['duration']
    usable = [cut for cut in cuts if cut not in blocked and cut in boundaries]
    selected, start = [0], 0
    while duration - start > maximum:
        candidates = [cut for cut in usable if start < cut <= start + maximum]
        if not candidates:
            raise ValueError(f'no generation-ready split after {start:g}s within {maximum:g}s; '
                             f'need a real cut without crossing speech and evidence-backed handoff; '
                             f'speech-blocked cuts={blocked}')
        start = max(candidates)
        selected.append(start)
    selected.append(duration)
    segments, mappings = [], []
    for index, (start, end) in enumerate(zip(selected, selected[1:]), 1):
        source_shots = [s for s in plan['shots'] if start <= s['start'] and s['end'] <= end]
        source_lines = [line for line in plan['lines'] if start <= line['start'] < end]
        local = {key: copy.deepcopy(plan[key]) for key in ('setup',)}
        local.update(duration=end-start, shots=copy.deepcopy(source_shots), lines=copy.deepcopy(source_lines),
                     authoritative_copy=''.join(line['text'] for line in source_lines))
        state_parts = []
        if len(selected) > 2:
            state_parts.append('本段独立生成，人物和物品稳定身份如下。\n' + '\n'.join(
                f'{entity}。{description}' for entity, description in entities.items()))
            if start:
                state_parts.append('本段首帧采用以下人物与物品状态；仅约束首帧。\n' + '\n'.join(
                    f'{entity}。{state}' for entity, state in boundaries[start]['incoming'].items()))
            if end != duration:
                state_parts.append('本段末帧采用以下人物与物品状态；仅约束末帧。\n' + '\n'.join(
                    f'{entity}。{state}' for entity, state in boundaries[end]['outgoing'].items()))
            local['setup'] += '\n\n' + '\n\n'.join(state_parts)
        for item in local['shots'] + local['lines']:
            item['start'] -= start
            item['end'] -= start
        # Visibility references stay on original shot IDs; no sentence is duplicated.
        local_errors, local_warnings = check(local)
        if local_errors:
            raise ValueError('invalid local plan: ' + '\n'.join(local_errors))
        segments.append(local)
        mappings.append(dict(segment=index, source_start=start, source_end=end,
                             local_start=0, local_end=end-start,
                             shot_ids=[s['id'] for s in source_shots],
                             line_ids=[line['id'] for line in source_lines],
                             incoming=boundaries[start] if start else None,
                             outgoing=boundaries[end] if end != duration else None,
                             status='draft', semantic_review='unreviewed',
                             setup_review='Source setup is inherited verbatim. Review whole-video timing, shot counts and global poses for this local segment.',
                             warnings=local_warnings))
    if [line['id'] for local in segments for line in local['lines']] != [line['id'] for line in plan['lines']]:
        raise ValueError('speech mapping lost, repeated or reordered a source line')
    receipt = dict(schema_version=1, status='draft', semantic_review='unreviewed',
                   generation_quality='not_evaluated', automatic_upload=False,
                   structural_handoff_ready=True,
                   source_plan_sha256=digest(raw), max_duration=maximum,
                   selected_cuts=selected[1:-1], speech_blocked_cuts=blocked,
                   segments=mappings, warnings=warnings,
                   scope='real-cut and handoff integrity; source cuts, identities and state semantics require review')
    if len(segments) > 1:
        receipt['warnings'].append('Review preserved setup for whole-video timing or shot-count wording before generation.')
    return segments, receipt


def write_segments(plan_file, output, maximum, continuity_file=None):
    plan_file, output = Path(plan_file), Path(output).absolute()
    raw = plan_file.read_bytes()
    continuity_raw = Path(continuity_file).read_bytes() if continuity_file else None
    continuity = loads(continuity_raw) if continuity_raw is not None else None
    plans, receipt = segment(raw, maximum, continuity,
                             Path(continuity_file).resolve().parent if continuity_file else None)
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
                receipt['segments'][i-1].update(plan_sha256=digest(plan_raw), prompt_sha256=digest(prompt_raw))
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
    parser.add_argument('--max-duration', type=float, required=True)
    parser.add_argument('--continuity', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        receipt = write_segments(args.plan, args.output, args.max_duration, args.continuity)
        print(json.dumps(dict(output=str(args.output.resolve()), status=receipt['status'],
                              semantic_review=receipt['semantic_review'],
                              segments=len(receipt['segments'])), ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
