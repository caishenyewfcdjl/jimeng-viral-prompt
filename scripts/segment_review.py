"""Inspect a local render at planned cuts, speaking windows and a proposed edit."""
import argparse
from bisect import bisect_left
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import wave

from PIL import Image, ImageDraw, ImageOps

from analyze_video import decoded_duration, detect_cuts, extract_selected, frame_timeline, run
from paired_review import sha
from prompt_contract import check
from revise_plan import loads


def black_ranges(source, frames, duration, lines):
    # One percentage per decoded frame, including a one-frame or open-ended black tail.
    data = run(['ffmpeg', '-v', 'error', '-i', str(source), '-map', '0:v:0', '-an',
                '-vf', 'blackframe=amount=0:threshold=32,metadata=print:key=lavfi.blackframe.pblack:file=-',
                '-f', 'null', '-']).stdout
    percentages = re.findall(r'frame:(\d+)[^\n]*\nlavfi\.blackframe\.pblack=(\d+)', data)
    if len(percentages) != len(frames):
        raise RuntimeError('black-frame scan does not match decoded frame count')
    ranges = []
    begin = None
    for index, (number, percentage) in enumerate(percentages):
        if index != int(number):
            raise RuntimeError('black-frame scan lost presentation order')
        if int(percentage) >= 98:
            if begin is None:
                begin = frames[index]['time']
        elif begin is not None:
            ranges.append(dict(start=begin, end=frames[index]['time']))
            begin = None
    if begin is not None:
        ranges.append(dict(start=begin, end=duration))
    for span in ranges:
        span['line_ids'] = [line['id'] for line in lines
                            if line['start'] < span['end'] and span['start'] < line['end']]
    return ranges


def handoff_at(times, join, ranges, lines):
    """Use only frames strictly before the cut; never choose a nearest future frame."""
    cut = join
    for span in reversed(ranges):
        if span['start'] < cut <= span['end']:
            cut = span['start']
    index = bisect_left(times, cut) - 1
    return dict(requested=join, cut_at=cut, frame=None,
                crossing_lines=[line['id'] for line in lines if line['start'] < cut < line['end']]), index


def speaking_windows(plan, times):
    windows = []
    for line in plan['lines']:
        for shot in plan['shots']:
            if line['visibility'].get(shot['id']) != '画内':
                continue
            start = max(line['start'], shot['start'])
            end = min(line['end'], shot['end'])
            left, stop = bisect_left(times, start), bisect_left(times, end)
            if stop - left <= 6:
                samples = list(range(left, stop))
            else:
                # Include both ends; sample in presentation time, even for VFR footage.
                samples = [left, stop - 1]
                for i in range(1, 5):
                    at = times[left] + (times[stop - 1] - times[left]) * i / 5
                    after = bisect_left(times, at, left, stop)
                    samples.append(min((max(left, after - 1), min(stop - 1, after)), key=lambda n: abs(times[n] - at)))
            fragment = line.get('speech_by_shot', {}).get(shot['id'])
            windows.append(dict(line_id=line['id'], speaker=line['speaker'], shot_id=shot['id'],
                                start=start, end=end, planned_text=fragment or line['text'],
                                text_scope='shot' if fragment else 'line', indexes=sorted(set(samples))))
    return windows


def compare_cuts(cuts, shots, tolerance):
    """One planned transition can explain at most one scene-change candidate."""
    missing = [shot['start'] for shot in shots[1:]]
    extra = []
    for moment in cuts:
        nearest = min(missing, key=lambda t: abs(t - moment), default=None)
        if nearest is not None and abs(moment - nearest) <= tolerance:
            missing.remove(nearest)
        else:
            extra.append(moment)
    return extra, missing


def make_sheet(folder, indexes, extracted, name):
    sheet = Image.new('RGB', (len(indexes) * 256, 474), '#202020')
    draw = ImageDraw.Draw(sheet)
    for slot, index in enumerate(indexes):
        frame = extracted[index]
        with Image.open(folder / frame['file']) as image:
            thumb = ImageOps.contain(image, (256, 450))
            sheet.paste(thumb, (slot * 256 + (256 - thumb.width) // 2, 0))
        draw.text((slot * 256 + 6, 452), f"#{index}   {frame['time']:.4f}s", fill='white')
    sheet.save(folder / name, quality=93)
    return name


def contact_windows(plan, times):
    # The same structured stamps travel through splitting and retiming.
    windows = []
    for shot in plan['shots']:
        for stamp in re.finditer(r'\(([\d.]+)–\1s\) (接触瞬间，无额外拟音|接触与现场声同步)', shot['visual']):
            t = float(stamp[1])
            idx = min(range(len(times)), key=lambda i: abs(times[i] - t))
            windows.append(dict(time=t, cue=stamp[2], shot=shot['id'],
                                indexes=list(range(max(0, idx-2), min(len(times), idx+3)))))
    return windows


def edge_audio(source, folder, origin, cut, contacts=()):
    """Two short listening samples aligned to the first video frame and chosen cut."""
    clips = {}
    samples = [('head', 0, min(2, cut)), ('tail', max(0, cut-2), cut)]
    for i, contact in enumerate(contacts, 1):
        t = contact['time']
        if t < cut:
            key = f'contact-{i:03d}'
            samples.append((key, max(0, t-.25), min(cut, t+.25)))
            contact['sound_file'] = key + '.wav'
    for name, a, b in samples:
        dest = folder / (name + '.wav')
        # Keep original relative silence, even when the stream starts later than the picture.
        filt = (f'atrim=start={origin+a:.9f}:end={origin+b:.9f},asetpts=PTS-({origin+a:.9f})/TB,'
                f'aresample=24000:async=1:first_pts=0,apad,atrim=end={b-a:.9f}')
        run(['ffmpeg', '-v', 'error', '-copyts', '-i', str(source), '-map', '0:a:0', '-vn',
             '-af', filt, '-ac', '1', '-c:a', 'pcm_s16le', str(dest)])
        clips[name] = dict(file=dest.name, sha256=sha(dest), start=a, end=b)
    return clips


def compare_seam(previous, folder, report, first):
    path = Path(previous).resolve(strict=True)
    old = loads(path.read_bytes())
    frame = old['handoff']['frame']
    image = path.parent / 'handoff.png'
    if not frame or frame.get('file') != image.name or sha(image) != frame['sha256']:
        raise ValueError('previous review requires the unchanged nonblack handoff frame')
    # Reuse the existing image sheet format with the two sources' independent clocks.
    pair = {0: dict(file=str(image), time=frame['time']), 1: first}
    result = dict(previous_review_sha256=sha(path), previous_source_sha256=old['source_sha256'],
                  previous_cut=old['handoff']['cut_at'], crossing_lines=old['handoff']['crossing_lines'],
                  sheet=make_sheet(folder, [0, 1], pair, 'join.jpg'), audio=None)
    if old.get('edge_audio') and report.get('edge_audio'):
        before = path.parent / 'tail.wav'
        if sha(before) != old['edge_audio']['tail']['sha256']:
            raise ValueError('previous listening sample changed')
        with wave.open(str(folder/'join.wav'), 'wb') as dest:
            dest.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            for sample in (before, folder/'head.wav'):
                with wave.open(str(sample), 'rb') as src:
                    if src.getparams()[:3] != (1, 2, 24000) or src.getnframes() > 48001:
                        raise ValueError('incompatible edge audio')
                    dest.writeframes(src.readframes(src.getnframes()))
        result['audio'] = 'join.wav'
    return result


def markdown(report):
    handoff = report['handoff']
    lines = ['# 分段成片复核', '',
             f"计划 {report['plan_duration']:g} 秒，视频 {report['duration']:.4f} 秒。"
             f"接点请求 {handoff['requested']:.4f} 秒，避开黑帧的候选位置 {handoff['cut_at']:.4f} 秒。"]
    if handoff['frame']:
        lines.append(f"接点前最后一帧 {handoff['frame']['time']:.4f} 秒。[查看接续帧](handoff.png)")
    else:
        lines.append('接点前缺少非黑帧，需重新选择接点。')
    if handoff['crossing_lines']:
        lines.append('接点落在计划对白 ' + '、'.join(handoff['crossing_lines']) + ' 内。按原声核实整句边界，避免截断或复读。')
    if not report['audio_present']:
        lines.append('视频缺少音轨，需另核配音。')
    if report.get('edge_audio'):
        lines.append('[听开头](head.wav) · [听接点前](tail.wav)')
    if report.get('contact_windows'):
        lines.append('按顺序核对手指落点、离开、次数、声音起点与余响。短音频可能重叠，不要重复计数。')
        for row in report['contact_windows']:
            audio = f"[听原声]({row['sound_file']})" if 'sound_file' in row else '无可用音频片段'
            lines.append(f"- {row['time']} 秒 {row['cue']} [核对前后帧]({row['sheet']}) {audio}")
    if report.get('seam'):
        seam = report['seam']
        lines.append('左图为前段接点前的有效帧，右图为本段首帧。核对人物、手势、包装和光线。'
                     '\n\n![接缝对照](join.jpg)')
        if seam['crossing_lines']:
            lines.append('接点截入前段台词，请先复听。')
        lines.append('[连听接点两侧](join.wav)，逐字核对是否换声、重说或截断。'
                     if seam['audio'] else '缺少一侧的音频样本，无法连听。')
    for span in report['black_ranges']:
        overlap = '、'.join(span['line_ids']) or '无'
        lines.append(f"疑似黑场 {span['start']:.4f}—{span['end']:.4f} 秒。重叠的计划对白为 {overlap}。")
    for moment in report['missing_cuts']:
        lines.append(f"计划 {moment:g} 秒处未检出匹配的换镜，请核对。")
    for entry in report['cut_pairs']:
        lines.append(f"计划外画面变化 {entry['time']:.4f} 秒。核对推镜回跳、构图及动作连续性。\n\n![相邻帧]({entry['sheet']})")
    for window in report['lip_windows']:
        caption = (f"{window['shot_id']} · {window['line_id']} · {window['speaker']} "
                   f"{window['start']:g}—{window['end']:g} 秒，核对画内发音。")
        caption += ('本镜台词' if window['text_scope'] == 'shot' else '整句参考') + f"“{window['planned_text']}”"
        if window.get('sheet'):
            caption += f"\n\n![口型抽帧]({window['sheet']})"
        else:
            caption += '此区间缺少对应视频帧。'
        lines.append(caption)
    lines.append('以上为画面候选与计划时点。请对照原声、首末动作、脸和手势、包装和声线，逐句复核起音、口型和收音后再选用。')
    return '\n\n'.join(lines) + '\n'


def review(video, plan_file, output, join_at=None, scene_threshold=.18, cut_tolerance=.12,
           previous_review=None):
    source, output = Path(video).resolve(strict=True), Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError('use a new output directory')
    if not 0 < scene_threshold < 1 or not math.isfinite(cut_tolerance) or cut_tolerance < 0:
        raise ValueError('invalid scene threshold or cut tolerance')
    raw = Path(plan_file).read_bytes()
    plan = loads(raw)
    errors, warnings = check(plan)
    if errors:
        raise ValueError('\n'.join(errors))
    fingerprint = sha(source)
    metadata = json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(source)]).stdout)
    stream = next((s for s in metadata['streams'] if s['codec_type'] == 'video'), None)
    if not stream:
        raise ValueError('no video stream')
    frames, timing = frame_timeline(source, stream, max_duration=max(60, plan['duration'] + 5))
    duration, basis, _ = decoded_duration(frames, stream)
    times = [frame['time'] for frame in frames]
    join = duration if join_at is None else join_at
    if not 0 < join <= duration:
        raise ValueError('join-at must be positive and within video duration')
    ranges = black_ranges(source, frames, duration, plan['lines'])
    handoff, before = handoff_at(times, join, ranges, plan['lines'])
    cuts, detector = detect_cuts(source, duration, argparse.Namespace(detector='ffmpeg', scene_threshold=scene_threshold))
    extra, missing = compare_cuts(cuts, plan['shots'], cut_tolerance)
    windows = speaking_windows(plan, times)
    pairs = []
    for moment in extra:
        # FFmpeg prints rounded timestamps. Match the nearest actual frame.
        after = bisect_left(times, moment)
        index = min((max(1, after - 1), min(len(times) - 1, after)), key=lambda n: abs(times[n] - moment))
        pairs.append(dict(time=times[index], indexes=[index - 1, index]))
    contacts = contact_windows(plan, times)
    selected = sorted({i for row in windows + pairs + contacts for i in row['indexes']})
    if previous_review and 0 not in selected:
        selected.insert(0, 0)
    if len(selected) > 600:
        raise ValueError('more than 600 evidence frames; review shorter segments')
    report = dict(schema_version=1, status='pending_visual_and_audio_review', source_sha256=fingerprint,
                  plan_sha256=hashlib.sha256(raw).hexdigest(), plan_duration=plan['duration'],
                  duration=duration, duration_basis=basis, timing=timing, warnings=warnings,
                  audio_present=any(s['codec_type'] == 'audio' for s in metadata['streams']),
                  black_ranges=ranges, handoff=handoff, candidate_cuts=cuts, detector=detector,
                  cut_tolerance=cut_tolerance, unexpected_cuts=extra, missing_cuts=missing,
                  cut_pairs=pairs, lip_windows=windows, contact_windows=contacts)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp) / 'review'
        (folder / 'frames').mkdir(parents=True)
        if report['audio_present'] and handoff['cut_at'] > 0:
            report['edge_audio'] = edge_audio(source, folder, timing['origin_seconds'], handoff['cut_at'], contacts)
        if before >= 0:
            image = folder / 'handoff.png'
            run(['ffmpeg', '-v', 'error', '-copyts', '-i', str(source), '-map', '0:v:0', '-an',
                 '-vf', f"select='eq(n,{before})'", '-fps_mode', 'passthrough', '-frames:v', '1', str(image)])
            handoff['frame'] = dict(frames[before], file=image.name, sha256=sha(image))
        if selected:
            report['frames'] = extract_selected(source, folder, [frames[i] for i in selected])
            extracted = {frame['source_frame_index']: frame for frame in report['frames']}
            if previous_review:
                report['seam'] = compare_seam(previous_review, folder, report, extracted[0])
            for kind, rows in [('cut', pairs), ('speech', windows), ('contact', contacts)]:
                for i, row in enumerate(rows, 1):
                    if row['indexes']:
                        row['sheet'] = make_sheet(folder, row['indexes'], extracted, f'{kind}-{i:03d}.jpg')
        if fingerprint != sha(source):
            raise ValueError('input changed during review')
        (folder / 'review.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        (folder / 'review.md').write_text(markdown(report), encoding='utf-8')
        folder.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', required=True, type=Path)
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--join-at', type=float)
    parser.add_argument('--previous-review', type=Path)
    parser.add_argument('--scene-threshold', type=float, default=.18)
    parser.add_argument('--cut-tolerance', type=float, default=.12)
    args = parser.parse_args()
    try:
        report = review(args.video, args.plan, args.output, args.join_at, args.scene_threshold, args.cut_tolerance,
                        args.previous_review)
        print(json.dumps(dict(status=report['status'], cut_at=report['handoff']['cut_at'],
                              unexpected_cuts=report['unexpected_cuts'], black_ranges=report['black_ranges'],
                              lip_windows=len(report['lip_windows'])), ensure_ascii=True))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError) as exc:
        parser.exit(1, f'Review failed: {exc}\n')


if __name__ == '__main__':
    main()
