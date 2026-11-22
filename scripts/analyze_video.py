"""Build local sampling evidence. No uploads, transcription or semantic claims."""
import argparse
import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def run(command):
    result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:])
    return result


def sample_times(duration, cuts, dense_step=0.25, step=0.5, focus_times=(), tail_margin=0.06):
    if not all(math.isfinite(v) and v > 0 for v in (duration, dense_step, step, tail_margin)):
        raise ValueError('duration and intervals must be finite and positive')
    # Refuse unreasonable schedules before allocating them.
    if duration / step + min(duration, 3) / dense_step > 10000:
        raise ValueError('Sampling schedule too large')
    last = max(0, duration - tail_margin)
    times = {0.0, round(last, 4)}
    t = 0.0
    while t < duration:
        times.add(round(min(t, last), 4))
        t += dense_step if t < 3 else step
    for cut in cuts:
        for offset in (-0.08, 0.08):
            times.add(round(max(0, min(last, cut + offset)), 4))
    for moment in focus_times:
        if isinstance(moment, bool) or not isinstance(moment, (int, float)) or not math.isfinite(moment) or not 0 <= moment <= duration:
            raise ValueError('Focus times must be finite timestamps within the video')
        for offset in (-0.04, 0, 0.04):
            times.add(round(max(0, min(last, moment + offset)), 4))
    return sorted(times)


def detect_cuts(source, duration, args):
    """Call the optional upstream API; never label detector output verified cuts."""
    requested = args.detector
    available = importlib.util.find_spec('scenedetect') is not None
    if requested == 'pyscenedetect' or (requested == 'auto' and available):
        if not available:
            raise ValueError('Optional detector missing; install requirements-analysis.txt or select --detector ffmpeg')
        from scenedetect import AdaptiveDetector, __version__, detect
        if __version__ != '0.7.3':
            raise ValueError('Unsupported scenedetect version; install the tested 0.7.3 pin or select ffmpeg')
        scenes = detect(str(source), AdaptiveDetector(
            adaptive_threshold=args.adaptive_threshold,
            min_scene_len=args.min_scene_seconds,
            min_content_val=args.min_content_val), start_in_scene=True)
        cuts = sorted({float(start.seconds) for start, _ in scenes
                       if 0 < float(start.seconds) < duration})
        info = dict(requested=requested, backend='pyscenedetect-adaptive', version=__version__,
                    parameters=dict(adaptive_threshold=args.adaptive_threshold,
                                    min_scene_seconds=args.min_scene_seconds,
                                    min_content_val=args.min_content_val))
    else:
        detection = run(['ffmpeg', '-hide_banner', '-i', str(source), '-an', '-vf',
                         f"select='gt(scene,{args.scene_threshold})',showinfo", '-f', 'null', '-'])
        cuts = sorted({float(t) for t in re.findall(r'pts_time:([0-9.]+)', detection.stderr)
                       if 0 < float(t) < duration})
        info = dict(requested=requested, backend='ffmpeg-scene',
                    parameters=dict(scene_threshold=args.scene_threshold))
        if requested == 'auto':
            info['fallback_reason'] = 'Optional scenedetect package not installed'
    return cuts, info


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
    cuts, detector = detect_cuts(source, duration, args)
    focus = json.loads(Path(args.focus_times).read_text(encoding='utf-8-sig')) if args.focus_times else []
    if not isinstance(focus, list):
        raise ValueError('Focus-times file must contain a JSON array')
    # Seeking beyond the last frame yields no JPEG, e.g. duration-.06 at 10 fps.
    tail_margin = .06
    for rate in (video.get('avg_frame_rate'), video.get('r_frame_rate')):
        try:
            fps = float(Fraction(rate))
            if math.isfinite(fps) and fps > 0:
                tail_margin = max(.06, 1 / fps)
                break
        except (ValueError, TypeError, ZeroDivisionError):
            continue
    times = sample_times(duration, cuts, args.dense_step, args.step, focus, tail_margin)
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
                'detector': detector,
                'focus_times': focus,
                'audio_status': 'unavailable', 'sampling_times_are_approximate': True,
                'sampling_tail_margin_seconds': tail_margin,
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
    parser.add_argument('--detector', choices=['auto', 'ffmpeg', 'pyscenedetect'], default='auto')
    parser.add_argument('--adaptive-threshold', type=float, default=3.0)
    parser.add_argument('--min-scene-seconds', type=float, default=0.12)
    parser.add_argument('--min-content-val', type=float, default=15.0)
    parser.add_argument('--focus-times', help='Local JSON array of speech/action timestamps needing closer evidence')
    parser.add_argument('--dense-step', type=float, default=0.25)
    parser.add_argument('--step', type=float, default=0.5)
    parser.add_argument('--max-frames', type=int, default=300)
    parser.add_argument('--max-duration', type=float, default=60)
    args = parser.parse_args()
    if (not 0 < args.scene_threshold < 1 or args.max_frames < 1
            or not all(math.isfinite(v) and v > 0 for v in
                       (args.max_duration, args.adaptive_threshold, args.min_scene_seconds, args.min_content_val))):
        parser.error('Invalid threshold or limits')
    try:
        analyze(args)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        parser.exit(1, f'Analysis failed: {exc}\n')


if __name__ == '__main__':
    main()
