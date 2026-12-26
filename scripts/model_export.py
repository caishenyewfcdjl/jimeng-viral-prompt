"""Export a frozen plan into model-oriented copy surfaces, without calling an API."""
import argparse
import copy
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile

import prompt_contract
from revise_plan import loads


TARGETS = ('jimeng', 'generic', 'veo', 'sora', 'kling', 'wan')
KINDS = {'图片': 'image', '视频': 'video', '音频': 'audio',
         'image': 'image', 'video': 'video', 'audio': 'audio'}
REF = re.compile(r'@(图片|视频|音频|Image|Video|Audio)\s*([1-9]\d*)', re.I)
REF_CANDIDATE = re.compile(r'@(图片|视频|音频|Image|Video|Audio)\s*([0-9]+)', re.I)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')


def reference_key(match):
    word = match.group(1)
    return KINDS.get(word, KINDS.get(word.lower())), int(match.group(2))


def validate_profile(profile, target, plan):
    if (not isinstance(profile, dict) or type(profile.get('schema_version')) is not int
            or profile['schema_version'] != 1 or profile.get('target') != target):
        raise ValueError('profile target/schema mismatch')
    for key in ('model_version', 'source_url'):
        if not isinstance(profile.get(key), str) or not profile[key].strip():
            raise ValueError('profile requires ' + key)
    if not profile['source_url'].startswith('https://'):
        raise ValueError('profile requires an HTTPS capability source')
    try:
        checked = datetime.date.fromisoformat(profile.get('checked_on', ''))
    except (ValueError, TypeError) as exc:
        raise ValueError('checked_on must be an ISO date') from exc
    if checked > datetime.datetime.now(datetime.timezone.utc).date():
        raise ValueError('checked_on cannot be in the future')
    limit = profile.get('max_duration_seconds')
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0:
        raise ValueError('profile max_duration_seconds must be positive')
    if plan['duration'] > limit:
        raise ValueError('duration exceeds declared profile; segment explicitly, never compress')
    if type(profile.get('supports_audio')) is not bool or profile.get('negative_prompt') not in ('inline', 'separate'):
        raise ValueError('profile requires supports_audio and negative_prompt placement')
    if type(profile.get('available')) is not bool:
        raise ValueError('profile must declare current availability')


def adapt(plan, target, profile=None, assets=None, reference_mode='product_image_only'):
    if target not in TARGETS:
        raise ValueError('unknown target')
    if not isinstance(plan, dict):
        raise ValueError('plan must be an object')
    from source_audit import verify_plan, seal
    verify_plan(plan)
    errors, warnings = prompt_contract.check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    prompt_contract.require_single_take(plan)
    if reference_mode not in ('product_image_only', 'text_only', 'multimodal'):
        raise ValueError('unknown reference mode')
    if profile is not None:
        if (target == 'jimeng' and isinstance(profile, dict)
                and profile.get('max_duration_seconds') == 15):
            fitted = prompt_contract.fit_fifteen(plan)
            if fitted:
                warnings.append(f"Retimed {plan['duration']}s to 15s; review speech and contact timing")
                plan = fitted
        validate_profile(profile, target, plan)
    assets = [] if assets is None else assets
    if not isinstance(assets, list):
        raise ValueError('assets must be an array in actual upload order')
    bindings, tokens, counts = {}, set(), {}
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError('asset must be an object')
        kind, slot, token = asset.get('kind'), asset.get('slot'), asset.get('token')
        if kind not in ('image', 'video', 'audio') or type(slot) is not int or slot != counts.get(kind, 0) + 1:
            raise ValueError('asset slots must follow actual per-kind upload order')
        if not isinstance(token, str) or not token.strip() or token in tokens or '\n' in token or '\r' in token:
            raise ValueError('asset tokens must be nonempty unique single-line strings')
        for candidate in REF_CANDIDATE.finditer(token):
            if candidate.group(2).startswith('0'):
                raise ValueError('reference slots must be canonical positive integers')
        match = REF.fullmatch(token)
        if (REF.search(token) and not match) or (match and reference_key(match) != (kind, slot)):
            raise ValueError('asset token changes the actual kind or upload slot')
        if reference_mode == 'text_only' or (reference_mode == 'product_image_only'
                and (kind != 'image' or asset.get('role') != 'product')):
            raise ValueError('asset violates reference mode')
        if asset.get('role') not in ('product', 'character', 'scene', 'motion', 'sound'):
            raise ValueError('asset role missing')
        counts[kind] = slot
        tokens.add(token)
        bindings[kind, slot] = token
    converted = copy.deepcopy(plan)
    def replace(text):
        if any(match.group(2).startswith('0') for match in REF_CANDIDATE.finditer(text)):
            raise ValueError('reference slots must be canonical positive integers')
        def sub(match):
            key = reference_key(match)
            if key not in bindings:
                raise ValueError('undeclared uploaded reference: ' + match.group())
            return bindings[key]
        return REF.sub(sub, text)
    converted['setup'] = replace(plan['setup'])
    for shot in converted['shots']:
        for key in ('visual', 'camera'):
            shot[key] = replace(shot[key])
    for line in converted['lines']:
        # Delivery stays verbatim, but cannot bypass asset binding validation.
        if replace(line['delivery']) != line['delivery']:
            raise ValueError('delivery requires asset remapping; put reference bindings in setup instead')
        for beat in line.get('performance', []):
            for field in prompt_contract.PERFORMANCE_FIELDS + ('expression', 'listener'):
                if field in beat and replace(beat[field]) != beat[field]:
                    raise ValueError('performance requires asset remapping; put reference bindings in setup instead')
            for point in beat.get('sync', []):
                if replace(point['action']) != point['action']:
                    raise ValueError('performance sync requires asset remapping; put reference bindings in setup instead')
    instructions = '\n'.join([converted['setup']]
        + [s[k] for s in converted['shots'] for k in ('visual', 'camera')]
        + [line['delivery'] for line in converted['lines']]
        + [prompt_contract.performance_text(beat) for line in converted['lines']
           for beat in line.get('performance', [])])
    video_dependency = re.search(
            r'原片|源片|原视频|源视频|参考视频|(?:reference|source|original)\s+(?:video|clip|footage)',
            instructions, re.I)
    if video_dependency and (reference_mode != 'multimodal' or not counts.get('video')):
        raise ValueError('copy surface depends on an unprovided source video')
    audio_dependency = re.search(
        r'参考音频|源音频|原音频|(?:reference|source|original)\s+audio',
        instructions, re.I)
    if audio_dependency and (reference_mode != 'multimodal' or not counts.get('audio')):
        raise ValueError('copy surface depends on unprovided reference audio')
    # Literal speech, speakers, delivery, visibility and all times are never transformed.
    assert converted['lines'] == plan['lines']
    audio_supported = None if profile is None else profile['supports_audio']
    sound_handoff = audio_supported is False and bool(plan['lines'])
    if profile is None:
        warnings.append('model capability/version not supplied; export is a draft')
    elif not profile['available']:
        warnings.append('declared model unavailable; do not submit this package')
    if sound_handoff:
        warnings.append('model declared without native audio; literal dialogue is handed off separately')
    if 'source_audit' in converted:
        converted['source_audit']['plan_sha256'] = seal(converted)
    return converted, warnings, sound_handoff


def audio_text(plan):
    time = prompt_contract.format_time
    parts = ['声音交接；保持以下台词原字、角色、时点和语气。每句仅一次。']
    for line in plan['lines']:
        if 'speech_by_shot' in line:
            parts.append(f"【{line['speaker']}】{line['delivery']}。跨镜连续，画内本人开口。")
            for shot in plan['shots']:
                sid = shot['id']
                if sid in line['visibility']:
                    a, b = max(shot['start'], line['start']), min(shot['end'], line['end'])
                    parts.append(f"【{time(a)}—{time(b)}秒｜{sid}｜{line['visibility'][sid]}】"
                                 f"“{line['speech_by_shot'][sid]}”")
            parts.extend(prompt_contract.performance_text(beat, line['performance'][i-1] if i else None)
                         for i, beat in enumerate(line['performance']))
            continue
        visible = '，'.join(
            f"{time(max(shot['start'], line['start']))}—{time(min(shot['end'], line['end']))}秒"
            f"{line['visibility'][shot['id']]}（{shot['id']}）"
            for shot in plan['shots'] if shot['id'] in line['visibility'])
        parts.append(f"【{time(line['start'])}—{time(line['end'])}秒】{line['speaker']}，{visible}，{line['delivery']}\n“{line['text']}”")
        parts.extend(prompt_contract.performance_text(beat, line['performance'][i-1] if i else None)
                     for i, beat in enumerate(line.get('performance', [])))
    return '\n\n'.join(parts) + '\n'


def render_target(plan, target, sound_handoff=False):
    time = prompt_contract.format_time
    if target in ('jimeng', 'generic') and not sound_handoff:
        return prompt_contract.render(plan)
    parts = [prompt_contract.NO_TEXT]
    if target != 'wan':
        parts.append(plan['setup'])
    for shot in plan['shots']:
        label = (f"[镜头 {shot['id']} | {time(shot['end'] - shot['start'])}秒 | "
                 f"{time(shot['start'])}—{time(shot['end'])}秒]" if target == 'kling'
                 else f"【{time(shot['start'])}—{time(shot['end'])}秒】")
        if target == 'veo':
            body = '画面与动作：\n' + shot['visual'] + '\n摄影：\n' + shot['camera']
        elif target == 'wan':
            body = shot['visual'] + '\n' + shot['camera']
        else:
            body = shot['visual'] + '\n' + shot['camera']
        parts.append(label + '\n' + body)
        if plan.get('performance_contract') == 1:
            linked = prompt_contract.shot_dialogue(plan, shot, include_speech=not sound_handoff)
            if linked:
                parts.append(linked)
    if target == 'wan':
        parts.append('稳定场景与身份：\n' + plan['setup'])
    if plan['lines']:
        if sound_handoff:
            parts.append('声音由独立时间轴后期交接，此画面任务不生成对白。')
        elif plan.get('performance_contract') != 1:
            parts.append(audio_text(plan).rstrip())
    return '\n\n'.join(parts) + '\n'


def export(plan_file, output, target='jimeng', profile_file=None, assets_file=None,
           reference_mode='product_image_only'):
    plan_file, output = Path(plan_file).resolve(), Path(output).absolute()
    raw = plan_file.read_bytes()
    plan = loads(raw)
    profile_raw = Path(profile_file).read_bytes() if profile_file else None
    asset_raw = Path(assets_file).read_bytes() if assets_file else None
    profile = loads(profile_raw) if profile_raw is not None else None
    assets = loads(asset_raw) if asset_raw is not None else None
    if profile_raw is not None and not isinstance(profile, dict):
        raise ValueError('profile file must contain an object')
    if asset_raw is not None and not isinstance(assets, list):
        raise ValueError('assets file must contain an array')
    converted, warnings, sound_handoff = adapt(plan, target, profile, assets, reference_mode)
    prompt = render_target(converted, target, sound_handoff)
    if target == 'jimeng':
        prompt = prompt_contract.fit_prompt(prompt)
    payload = dict(schema_version=1, target=target, model_version=profile['model_version'] if profile else None,
                   format='local prompt package, not an executable API request', api_ready=False,
                   reference_mode=reference_mode, plan=converted, assets=assets if assets is not None else [],
                   audio_route='postproduction' if sound_handoff else 'native_audio_requested_or_unverified',
                   capability_profile=profile, capability_independently_verified=False)
    files = {'prompt.md': prompt.encode('utf-8'), 'package.json': json_bytes(payload),
             'audio.md': audio_text(converted).encode('utf-8')}
    if profile and profile['negative_prompt'] == 'separate':
        # This is a copy surface for interfaces with a separate field, not a guessed API key.
        files['negative.md'] = '字幕、标题、贴纸、角标、水印、悬浮文字。\n'.encode('utf-8')
    receipt = dict(schema_version=1, target=target, source_plan_sha256=digest(raw),
                   profile_sha256=digest(profile_raw) if profile_raw is not None else None,
                   assets_sha256=digest(asset_raw) if asset_raw is not None else None,
                   status='draft', semantic_review='unreviewed', generation_called=False,
                   source_dialogue_sha256=digest(json_bytes(plan['lines'])),
                   output_dialogue_sha256=digest(json_bytes(converted['lines'])),
                   warnings=warnings, files={name: digest(value) for name, value in files.items()})
    files['manifest.json'] = json_bytes(receipt)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.parent / ('.' + output.name + '.model-export.lock')
    descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(descriptor)
    temporary = None
    try:
        if output.exists() or output.is_symlink():
            raise ValueError('output already exists')
        temporary = Path(tempfile.mkdtemp(prefix='.model-export-', dir=output.parent))
        for name, value in files.items():
            (temporary / name).write_bytes(value)
        if output.exists() or output.is_symlink():
            raise ValueError('output already exists')
        temporary.rename(output)
    finally:
        if temporary is not None and temporary.exists():
            shutil.rmtree(temporary)
        lock.unlink()
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--target', choices=TARGETS, default='jimeng')
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--assets', type=Path)
    parser.add_argument('--reference-mode', choices=('product_image_only', 'text_only', 'multimodal'), default='product_image_only')
    args = parser.parse_args()
    try:
        receipt = export(args.plan, args.output, args.target, args.profile, args.assets, args.reference_mode)
        print(json.dumps(dict(output=str(args.output.resolve()), target=args.target,
                              status=receipt['status'], warnings=receipt['warnings']), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'Export failed: {exc}\n')


if __name__ == '__main__':
    main()
