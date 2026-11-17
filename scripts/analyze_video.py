"""Build local sampling evidence. No uploads, transcription or semantic claims."""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def run(command):
    result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:])
    return result


def sample_times(duration, cuts, dense_step=0.25, step=0.5):
    if not all(math.isfinite(v) and v > 0 for v in (duration, dense_step, step)):
        raise ValueError('duration and intervals must be finite and positive')
    # Refuse unreasonable schedules before allocating them.
    if duration / step + min(duration, 3) / dense_step > 10000:
        raise ValueError('Sampling schedule too large')
    last = max(0, duration - 0.06)
    times = {0.0, round(last, 4)}
    t = 0.0
    while t < duration:
        times.add(round(min(t, last), 4))
        t += dense_step if t < 3 else step
    for cut in cuts:
        for offset in (-0.08, 0.08):
            times.add(round(max(0, min(last, cut + offset)), 4))
    return sorted(times)


def analyze(args):
    for executable in ('ffmpeg', 'ffprobe'):
        if not shutil.which(executable):
            raise RuntimeError(f'{executable} not found in PATH')
    source = Path(args.input).resolve(strict=True)
    out = Path(args.output).resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError('Output must be a new or empty directory; existing evidence is preserved')
    metadata = json.loads(run(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(source)]).stdout)
    video = next((s for s in metadata['streams'] if s['codec_type'] == 'video'), None)
    if video is None:
        raise ValueError('No video stream')
    duration = float(video.get('duration') or metadata['format']['duration'])
    if not math.isfinite(duration) or duration <= 0 or duration > args.max_duration:
        raise ValueError('Duration outside requested limit; segment long material or set --max-duration')
    detection = run(['ffmpeg', '-hide_banner', '-i', str(source), '-an', '-vf',
                     f"select='gt(scene,{args.scene_threshold})',showinfo", '-f', 'null', '-'])
    cuts = sorted({float(t) for t in re.findall(r'pts_time:([0-9.]+)', detection.stderr)
                   if 0 < float(t) < duration})
    times = sample_times(duration, cuts, args.dense_step, args.step)
    if len(times) > args.max_frames:
        raise ValueError(f'{len(times)} frames exceed --max-frames; adjust sampling or segment input')
    out.mkdir(parents=True, exist_ok=True)
    (out / 'frames').mkdir()
    digest = hashlib.sha256()
    with source.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    manifest = {'status': 'running', 'source': str(source), 'source_sha256': digest.hexdigest(),
                'duration': duration, 'width': video['width'], 'height': video['height'],
                'candidate_cuts': cuts, 'cuts_verified': False,
                'audio_status': 'unavailable', 'sampling_times_are_approximate': True,
                'frames': [], 'contact_sheets': []}
    def save():
        (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    save()
    try:
        for index, timestamp in enumerate(times):
            name = f'frames/{index:04d}_{timestamp:08.3f}.jpg'
            run(['ffmpeg', '-v', 'error', '-ss', str(timestamp), '-i', str(source),
                 '-frames:v', '1', '-vf', 'scale=640:-2', '-q:v', '2', str(out / name)])
            if not (out / name).is_file():
                raise RuntimeError(f'No frame decoded at {timestamp}')
            manifest['frames'].append({'time': timestamp, 'file': name})
        # Paginate contact sheets; burn readable requested timestamps into each cell.
        for start in range(0, len(times), 24):
            entries = manifest['frames'][start:start + 24]
            sheet = Image.new('RGB', (6 * 180, math.ceil(len(entries) / 6) * 350), '#202020')
            draw = ImageDraw.Draw(sheet)
            for i, entry in enumerate(entries):
                x, y = (i % 6) * 180, (i // 6) * 350
                with Image.open(out / entry['file']) as frame:
                    thumb = ImageOps.contain(frame, (180, 320))
                    sheet.paste(thumb, (x + (180 - thumb.width) // 2, y))
                draw.text((x + 5, y + 326), f"{entry['time']:.3f}s", fill='white')
            name = f'contact_{start // 24 + 1:02d}.jpg'
            sheet.save(out / name, quality=90)
            manifest['contact_sheets'].append(name)
        audio = any(s['codec_type'] == 'audio' for s in metadata['streams'])
        if audio:
            run(['ffmpeg', '-v', 'error', '-i', str(source), '-map', '0:a:0', '-vn',
                 '-ar', '16000', '-ac', '1', str(out / 'audio.wav')])
            manifest['audio_file'] = 'audio.wav'
        else:
            manifest['audio_status'] = 'no_audio'
        manifest['status'] = 'evidence_ready'
        save()
    except Exception as exc:
        manifest['status'] = 'failed'
        manifest['error'] = str(exc)
        save()
        raise
    print(json.dumps({'manifest': str(out / 'manifest.json'), 'frames': len(times),
                      'candidate_cuts': cuts, 'audio_status': manifest['audio_status']}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--scene-threshold', type=float, default=0.3)
    parser.add_argument('--dense-step', type=float, default=0.25)
    parser.add_argument('--step', type=float, default=0.5)
    parser.add_argument('--max-frames', type=int, default=300)
    parser.add_argument('--max-duration', type=float, default=60)
    args = parser.parse_args()
    if not 0 < args.scene_threshold < 1 or args.max_frames < 1 or not math.isfinite(args.max_duration) or args.max_duration <= 0:
        parser.error('Invalid threshold or limits')
    try:
        analyze(args)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        parser.exit(1, f'Analysis failed: {exc}\n')


if __name__ == '__main__':
    main()
