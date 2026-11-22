"""Build local paired visual evidence; alignment and quality remain explicitly unverified."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


# Independent review rubric. These are not VBench model scores.
DIMENSIONS = ('dialogue_and_speaker', 'shot_timing', 'camera_and_framing', 'performance',
              'product_usage', 'object_continuity', 'text_overlay', 'audio_delivery',
              'subject_consistency', 'background_consistency', 'motion_smoothness')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path):
    path = Path(path).resolve(strict=True)
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    duration = data.get('duration')
    if data.get('status') != 'evidence_ready' or not number(duration) or duration <= 0:
        raise ValueError('Manifest must contain ready evidence with positive duration')
    frames = data.get('frames')
    if not isinstance(frames, list) or not frames:
        raise ValueError('Manifest has no frames')
    last = -1
    for frame in frames:
        if not isinstance(frame, dict) or not number(frame.get('time')) or not 0 <= frame['time'] < duration or frame['time'] <= last:
            raise ValueError('Invalid frame sequence')
        last = frame['time']
        if not isinstance(frame.get('file'), str):
            raise ValueError('Frame path required')
        local = (path.parent / frame['file']).resolve(strict=True)
        if not local.is_relative_to(path.parent) or not local.is_file():
            raise ValueError('Frame must remain inside its evidence directory')
    cuts = data.get('candidate_cuts', [])
    if not isinstance(cuts, list) or any(not number(t) or not 0 < t < duration for t in cuts) or cuts != sorted(set(cuts)):
        raise ValueError('Invalid candidate cuts')
    return data


def alignment(reference_duration, result_duration, anchors=None):
    if not all(number(v) and v > 0 for v in (reference_duration, result_duration)):
        raise ValueError('Invalid durations')
    supplied = anchors is not None
    if anchors is None:
        anchors = [dict(reference=0, result=0, label='start'),
                   dict(reference=reference_duration, result=result_duration, label='end')]
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError('At least two ordered event anchors required')
    previous = (-1, -1)
    for anchor in anchors:
        if not isinstance(anchor, dict):
            raise ValueError('Anchor must be an object')
        a, b = anchor.get('reference'), anchor.get('result')
        if (not all(number(v) for v in (a, b)) or not 0 <= a <= reference_duration
                or not 0 <= b <= result_duration or a <= previous[0] or b <= previous[1]
                or not isinstance(anchor.get('label'), str) or not anchor['label'].strip()):
            raise ValueError('Anchors must have labels and strictly increasing bounded times on both videos')
        previous = (a, b)
    if ((anchors[0]['reference'], anchors[0]['result']) != (0, 0)
            or (anchors[-1]['reference'], anchors[-1]['result']) != (reference_duration, result_duration)):
        raise ValueError('Anchors must include both video endpoints; no implicit extrapolation')
    return dict(method='caller_event_anchors' if supplied else 'normalized_duration_preview',
                status='caller_alignment_requires_visual_review' if supplied else 'unverified_preview_only',
                anchors=anchors)


def map_time(timestamp, mapping):
    anchors = mapping['anchors']
    for left, right in zip(anchors, anchors[1:]):
        if left['reference'] <= timestamp <= right['reference']:
            ratio = (timestamp - left['reference']) / (right['reference'] - left['reference'])
            return left['result'] + ratio * (right['result'] - left['result'])
    raise ValueError('Timestamp lies outside alignment')


def review_times(duration, cuts, anchors):
    last = max(0, duration - .06)
    times = {0.0, last}
    for i in range(1, 7):
        if i * .5 < duration:
            times.add(min(last, i * .5))
    bounds = [0, *cuts, duration]
    for start, end in zip(bounds, bounds[1:]):
        times.add(min(last, (start + end) / 2))
    for cut in cuts:
        times.update((max(0, cut - .08), min(last, cut + .08)))
    for anchor in anchors:
        times.add(min(last, anchor['reference']))
    return sorted({round(t, 4) for t in times})


def nearest(frames, timestamp):
    return min(frames, key=lambda frame: abs(frame['time'] - timestamp))


def build(reference_path, result_path, output, anchors_path=None, max_pairs=60):
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise ValueError('max-pairs must be a positive integer')
    reference_path, result_path, output = Path(reference_path).resolve(), Path(result_path).resolve(), Path(output)
    reference, result = load_manifest(reference_path), load_manifest(result_path)
    anchors = json.loads(Path(anchors_path).read_text(encoding='utf-8-sig')) if anchors_path else None
    mapping = alignment(reference['duration'], result['duration'], anchors)
    times = review_times(reference['duration'], reference.get('candidate_cuts', []), mapping['anchors'])
    if len(times) > max_pairs:
        raise ValueError(f'{len(times)} pairs exceed --max-pairs; raise it or segment inputs; no evidence silently dropped')
    rows, digests = [], {}
    for index, timestamp in enumerate(times):
        target = map_time(timestamp, mapping)
        row = dict(id=f'P{index + 1:03d}', requested_reference_time=timestamp, requested_result_time=target,
                   review_status='unreviewed', dimensions={k: 'unreviewed' for k in DIMENSIONS})
        for label, manifest, manifest_path, moment in (
                ('reference', reference, reference_path, timestamp), ('result', result, result_path, target)):
            frame = nearest(manifest['frames'], moment)
            frame_path = (manifest_path.parent / frame['file']).resolve()
            if frame_path not in digests:
                digests[frame_path] = sha(frame_path)
            row[label] = dict(sample_time=frame['time'], path=str(frame_path), sha256=digests[frame_path],
                              sampling_delta_seconds=round(frame['time'] - moment, 6))
        rows.append(row)
    report = dict(schema_version=1, status='pending_visual_and_audio_review', alignment=mapping,
                  reference=dict(manifest_sha256=sha(reference_path), source_sha256=reference.get('source_sha256'),
                                 duration=reference['duration'], cuts_verified=reference.get('cuts_verified') is True),
                  result=dict(manifest_sha256=sha(result_path), source_sha256=result.get('source_sha256'),
                              duration=result['duration'], cuts_verified=result.get('cuts_verified') is True),
                  pairs=rows, contact_sheets=[],
                  limitations=['Sampling cannot verify speech, tone, lips, continuous motion or all-frame subtitle absence.',
                               'Normalized duration is a preview, not proof of corresponding events.',
                               'Event anchors are caller input; quality dimensions require evidence review. No automatic pass or rule activation.'])
    if anchors_path:
        report['alignment']['input_sha256'] = sha(anchors_path)
    output.mkdir(parents=True, exist_ok=False)
    try:
        for start in range(0, len(rows), 6):
            page = rows[start:start + 6]
            sheet = Image.new('RGB', (640, len(page) * 348), '#202020')
            draw = ImageDraw.Draw(sheet)
            for i, row in enumerate(page):
                for column, label in enumerate(('reference', 'result')):
                    with Image.open(row[label]['path']) as frame:
                        thumb = ImageOps.contain(frame.convert('RGB'), (316, 314))
                        sheet.paste(thumb, (column * 320 + (320 - thumb.width) // 2, i * 348))
                    draw.text((column * 320 + 4, i * 348 + 318),
                              f"{row['id']} {label} {row[label]['sample_time']:.3f}s", fill='white')
                row['contact_sheet'] = f'paired_{start // 6 + 1:02d}.jpg'
            name = f'paired_{start // 6 + 1:02d}.jpg'
            sheet.save(output / name, quality=90)
            report['contact_sheets'].append(name)
        report['contact_sheet_sha256'] = {name: sha(output / name) for name in report['contact_sheets']}
        (output / 'comparison.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        paragraphs = ['# 原片与成片对照证据', '', f"对齐方式：{mapping['method']}。状态：待逐项审阅。",
                      '先核对事件是否对应，再看画面；本页不提供自动通过结论。音频另行核对。', '']
        paragraphs += [f'![原片与成片采样对照]({name})' for name in report['contact_sheets']]
        paragraphs += ['', '逐项记录镜号/时间、观察证据、可能原因、本轮最小修改。角色、台词、产品使用、景别运镜、表情、物体连续性和叠字分别评价；未知项保持未知。']
        (output / 'review.md').write_text('\n\n'.join(paragraphs) + '\n', encoding='utf-8')
    except Exception as exc:
        (output / 'failed.json').write_text(json.dumps(dict(status='failed', error=type(exc).__name__)), encoding='utf-8')
        raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True, help='Existing reference manifest.json')
    parser.add_argument('--result', type=Path, required=True, help='Existing generated manifest.json')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--anchors', type=Path, help='Caller-reviewed event anchor array')
    parser.add_argument('--max-pairs', type=int, default=60)
    args = parser.parse_args()
    try:
        report = build(args.reference, args.result, args.output, args.anchors, args.max_pairs)
        print(json.dumps(dict(status=report['status'], pairs=len(report['pairs']), alignment=report['alignment']['method'])))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'Comparison failed: {exc}\n')


if __name__ == '__main__':
    main()
