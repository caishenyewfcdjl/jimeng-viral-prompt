"""Portable offline delivery. Only take-specific media and presentation files leave the work folder."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from model_export import audio_text, REF
from prompt_contract import format_time as sec, render
from segment_continuity import configure, offset

PAGE = '打开我.html'
ARCHIVE = '即梦分段交付.zip'
FORMATS = {'image': '.png .jpg .jpeg .webp .avif .gif .bmp .heic .tif .tiff',
           'video': '.mp4 .mov .m4v .webm .avi .mkv',
           'audio': '.mp3 .wav .aac .m4a .flac .ogg .opus .wma'}
ROLES = {'product': '产品', 'scene': '分镜', 'character': '人物', 'sound': '声音', 'motion': '接画'}


def span(a, b):
    return f'{sec(a)}—{sec(b)} 秒'


def media_files(folder, base, entry):
    """Copy only validated bindings. Never export user paths, evidence or unused files."""
    files = {}
    for i, ref in enumerate(entry.get('assets', []), 1):
        source = (base / ref['file']).resolve()
        ext = source.suffix.lower()
        if not source.is_relative_to(base) or ext not in FORMATS[ref['kind']].split():
            raise ValueError(f"请核对 {ref['token']} 的媒体格式和交接目录")
        name = f"{i:02d}-{ROLES[ref['role']]}{ext}"
        path = folder / name
        shutil.copyfile(source, path)
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != ref['sha256']:
            raise ValueError('reference changed during export')
        files[ref['token']] = path
    return files


def variants(plan, entry, data, subset, minimum, notes):
    """Rebuild each alternative from source facts. Never rewrite a rendered prompt by regex."""
    refs = entry.get('assets', [])
    yield '整段提示词', plan, refs, ('按本段编号绑定素材。' if refs else '请按正文核对制作要求。')
    if not refs:
        return
    start, end = entry['source_start'], entry['source_end']

    def rebuild(a, b, plain=False):
        left = deepcopy(entry['incoming']) if a == start else None
        right = entry['outgoing'] if b == end else None
        config = data.copy()
        if plain or a != start:
            config.pop('anchor', None)
        if plain:
            config.update(assets=[], reference_mode='text_only')
            if left:
                left.pop('anchor', None)
        mapping = dict(source_start=a, source_end=b, incoming=left, outgoing=right, warnings=[])
        local = subset(a, b)
        configure(local, config, mapping)
        return local, mapping['assets']

    plain, _ = rebuild(start, end, True)
    if not REF.search(render(plain)):
        yield '纯文字备选', plain, [], '无需上传。人物、商品和声音的一致性需单独复核。'
    for ref in refs:
        if ref['role'] != 'scene':
            continue
        shots = plan['shots']
        indices = [i for i, shot in enumerate(shots) if shot['id'] in ref['cells']]
        a, b = shots[indices[0]]['start'], shots[indices[-1]]['end']
        label = f"单图补拍 · {ref['token']}"
        if (len(indices) != indices[-1] - indices[0] + 1 or offset(b, a) < minimum
                or any(line['start'] < t < line['end'] for t in (a, b) for line in plan['lines'])):
            notes.append(f"{label} 涉及跨句、非连续镜头或时长不足，请按整段补拍。")
            continue
        part, assets = rebuild(offset(a, -start), offset(b, -start))
        yield label, part, assets, (f"替换本段 {span(a, b)}，全片 {span(offset(a, -start), offset(b, -start))}。"
                                    "按下方顺序重新绑定，核对两端动作和原声。")


def publish(root, plans, receipt, data, base, subset):
    groups, prompts, rows, members = [], [], [], []
    title = str(data.get('title') or '即梦分段提示词')
    total = f"全片 {sec(receipt['source_duration'])} 秒 · {len(plans)} 段 · {len(plans)-1} 个接点"
    rows.extend([title, total, '完整解压后打开「打开我.html」。素材按每段当前模式的清单绑定。'])
    for entry, plan in zip(receipt['segments'], plans):
        n, start = entry['segment'], entry['source_start']
        folder = root / f'第{n:03d}段'
        folder.mkdir()
        paths = media_files(folder, base, entry)
        members.extend(paths.values())
        edge = entry['incoming']
        join = '开场' if not edge else ('同镜续拍' if edge.get('mode') == 'continue' else '切镜')
        name = f"第 {n:02d} 段"
        if plan['shots'][0].get('title'):
            name += ' · ' + str(plan['shots'][0]['title'])
        clock = span(start, entry['source_end'])
        notes = list(entry['warnings'])
        if receipt['schema_version'] == 1:
            notes.append('旧版计划缺少素材绑定表，请核对正文中的引用并手动准备素材。')
        if edge:
            notes.append('核对接点的动作方向、速度、构图和尾音。' if join == '同镜续拍'
                         else '切镜后核对人物位置、商品状态和第一句起音。')
        for key, label in [('incoming', '首帧'), ('outgoing', '末帧')]:
            if entry[key]:
                notes.append(label + '　' + '　'.join(f'{k} · {v}' for k, v in entry[key][key].items()))
        heading = f"{name}　全片 {clock}　{sec(plan['duration'])} 秒　{join}"
        rows.append('\n' + heading)
        options = []
        bound = entry.get('assets', [])
        for index, (label, local, refs, hint) in enumerate(
                variants(plan, entry, data, subset, receipt.get('min_duration', 0), notes)):
            prompt = render(local)
            media = []
            for ref in refs:
                original = next(r for r in bound if r['file'] == ref['file'] and r['role'] == ref['role']
                                and r.get('entity') == ref.get('entity') and r.get('cells') == ref.get('cells'))
                path = paths[original['token']].relative_to(root).as_posix()
                media.append(dict(path=path, kind=ref['kind'], token=ref['token'], purpose=ref['purpose']))
            voice = audio_text(local) if local['lines'] else '本段没有台词。'
            options.append(dict(label=label, prompt=prompt, media=media, hint=hint, voice=voice,
                                duration=sec(local['duration']), shots=len(local['shots'])))
            txt = folder / f'{index:02d}-{label}.txt'
            txt.write_bytes(prompt.encode())
            members.append(txt)
            if index == 0:
                prompts.append(heading + '\n\n' + prompt)
                rows.extend(f"{r['token']}　{r['path']}　{r['purpose']}" for r in media)
                audio = folder / '配音.txt'
                audio.write_bytes(voice.encode())
                members.append(audio)
        sheet = folder / '上传顺序.txt'
        sheet.write_bytes(('\n\n'.join(
            option['label'] + '　' + option['hint'] + '\n' + '\n'.join(
                f"{ref['token']}　{Path(ref['path']).name}　{ref['purpose']}" for ref in option['media'])
            for option in options)).encode())
        members.append(sheet)
        rows.extend(notes)
        groups.append(dict(name=name, clock=clock, join=join, notes=notes, modes=options))
    template = (Path(__file__).resolve().parents[1] / 'assets' / 'segment-delivery.html').read_text(encoding='utf8')
    payload = json.dumps(dict(title=title, total=total, groups=groups), ensure_ascii=False).replace('<', r'\u003c')
    for filename, content in [(PAGE, template.replace('/*DELIVERY*/', payload)),
                              ('分组总表.txt', '\n'.join(rows)), ('全部提示词.txt', '\n\n'.join(prompts))]:
        path = root / filename
        path.write_bytes(content.encode())
        members.append(path)
    with ZipFile(root / ARCHIVE, 'x') as archive:
        for path in members:
            mode = ZIP_DEFLATED if path.suffix in ('.html', '.txt') else ZIP_STORED
            archive.write(path, path.relative_to(root).as_posix(), compress_type=mode)
    return dict(page=PAGE, archive=ARCHIVE, prompts='全部提示词.txt', overview='分组总表.txt')
