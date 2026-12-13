"""Build local sampling evidence. No uploads, transcription or semantic claims."""
import argparse
from bisect import bisect_left
import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def run(command):
    result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:])
    return result


def frame_timeline(source, video, max_duration, max_decoded_frames=100000):
    """Decode timestamps once, with bounded metadata and no retained pixel buffers."""
    try:
        time_base = Fraction(video['time_base'])
        if time_base <= 0:
            raise ValueError
    except (KeyError, ValueError, ZeroDivisionError) as exc:
        raise ValueError('Video time_base unavailable; cannot claim decoded frame times') from exc
    command = ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
               '-show_entries', 'frame=pts,best_effort_timestamp,duration,pkt_duration',
               '-of', 'compact=p=1', str(source)]
    frames, origin, previous = [], None, None
    with tempfile.TemporaryFile() as diagnostics:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=diagnostics,
                                   encoding='utf-8', errors='replace')
        expired = threading.Event()
        def stop():
            expired.set()
            process.kill()
        timer = threading.Timer(300 if max_duration is None else max(30, min(300, max_duration * 2)), stop)
        timer.daemon = True
        timer.start()
        try:
            for line in process.stdout:
                if not line.startswith('frame|'):
                    continue
                if len(frames) >= max_decoded_frames:
                    raise ValueError('Decoded frame index exceeds --max-decoded-frames; segment input or raise the explicit limit')
                fields = dict(item.split('=', 1) for item in line.strip().split('|')[1:] if '=' in item)
                def integer(key):
                    value = fields.get(key)
                    return int(value) if value is not None and re.fullmatch(r'-?\d+', value) else None
                pts, best = integer('pts'), integer('best_effort_timestamp')
                decoded = best if best is not None else pts
                if decoded is None:
                    raise ValueError('Decoded frame PTS unavailable; no approximate request time will be labelled actual')
                origin = decoded if origin is None else origin
                timestamp = (decoded - origin) * time_base
                if previous is not None and timestamp < previous:
                    raise ValueError('Decoded presentation timestamps move backwards; segment and inspect source')
                if max_duration is not None and timestamp > max_duration:
                    raise ValueError('Decoded video duration exceeds --max-duration')
                previous = timestamp
                duration = integer('duration')
                if duration is None:
                    duration = integer('pkt_duration')
                frames.append(dict(source_frame_index=len(frames), pts=pts,
                                   best_effort_timestamp=best, decoded_pts=decoded,
                                   time_base=str(time_base), time_fraction=str(timestamp),
                                   time=float(timestamp), source_pts_time=float(decoded * time_base),
                                   timestamp_source='best_effort_timestamp' if best is not None else 'pts',
                                   timestamp_is_approximate=pts is None or pts != decoded,
                                   duration_ticks=duration if duration is not None and duration > 0 else None))
            code = process.wait(timeout=30)
            if expired.is_set():
                raise RuntimeError('Frame timestamp indexing timed out')
            if code:
                diagnostics.seek(max(0, diagnostics.tell() - 3000))
                raise RuntimeError('Frame timestamp indexing failed: ' + diagnostics.read().decode('utf-8', errors='replace'))
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
    if not frames:
        raise ValueError('No decoded video frames')
    return frames, dict(time_base=str(time_base), origin_pts=origin,
                        origin_seconds=float(origin * time_base),
                        origin='first_decoded_video_presentation_timestamp',
                        decoded_frame_count=len(frames), metadata_limit=max_decoded_frames,
                        method='ffprobe show_frames; FFmpeg select by presentation-order index')


def decoded_duration(frames, video):
    """Use the final decoded duration when available; never invent it from average fps."""
    last = frames[-1]
    if last['duration_ticks'] is not None:
        end = Fraction(last['time_fraction']) + last['duration_ticks'] * Fraction(last['time_base'])
        return float(end), 'last_decoded_frame_duration', float(end)
    try:
        duration = float(video['duration'])
        if math.isfinite(duration) and duration > last['time']:
            return duration, 'stream_metadata; final_frame_duration_unknown', None
    except (KeyError, ValueError, TypeError):
        pass
    raise ValueError('Final frame duration and usable stream duration unavailable; cannot establish timeline end')


def select_frames(frames, requests):
    """Nearest actual presentation instant; ties choose the earlier decoded frame."""
    timeline = [Fraction(frame['time_fraction']) for frame in frames]
    result = []
    for requested in requests:
        target = Fraction(str(requested))
        index = bisect_left(timeline, target)
        choices = [i for i in (index - 1, index) if 0 <= i < len(frames)]
        chosen = min(choices, key=lambda i: (abs(timeline[i] - target), i))
        result.append(dict(frames[chosen], requested_time=requested,
                           request_delta_seconds=float(timeline[chosen] - target)))
    return result


def selection_expression(indexes):
    """Bound filter recursion and work per frame for long, sparse selections."""
    if len(indexes) <= 16:
        return '+'.join(f'eq(n,{index})' for index in indexes)
    mid = len(indexes) // 2
    left = selection_expression(indexes[:mid])
    right = selection_expression(indexes[mid:])
    return f'if(lt(n,{indexes[mid]}),{left},{right})'


def extract_selected(source, out, selected):
    """One extraction pass; confirm emitted PTS before associating files with evidence."""
    unique = {entry['source_frame_index']: entry for entry in selected}
    indexes = sorted(unique)
    expression = selection_expression(indexes)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.filter', delete=False,
                                      dir=out) as handle:
        filter_file = Path(handle.name)
        handle.write(f"select='{expression}',showinfo,scale=640:-2")
    try:
        # FFmpeg 9 removed filter_script; file-backed option values replace it.
        version = re.search(r'ffmpeg version (\d+)', run(['ffmpeg', '-version']).stdout)
        filter_option = '-/filter:v' if not version or int(version.group(1)) >= 9 else '-filter_script:v'
        extracted = run(['ffmpeg', '-hide_banner', '-loglevel', 'info', '-copyts', '-i', str(source),
                         '-map', '0:v:0', '-an', filter_option, str(filter_file),
                         '-fps_mode', 'passthrough', '-frames:v', str(len(indexes)),
                         '-q:v', '2', '-start_number', '0', str(out / 'frames/frame_%06d.jpg')])
    finally:
        filter_file.unlink()
    bases = re.findall(r'config in time_base:\s*([0-9]+/[0-9]+)', extracted.stderr)
    emitted = re.findall(r'\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:', extracted.stderr)
    if not bases or len(emitted) != len(indexes):
        raise RuntimeError('Cannot bind extracted images to decoded PTS: missing or unexpected showinfo records')
    filter_base = Fraction(bases[0])
    names = {}
    for output_index, (source_index, (reported_index, reported_pts)) in enumerate(zip(indexes, emitted)):
        entry = unique[source_index]
        if int(reported_index) != output_index or int(reported_pts) * filter_base != entry['decoded_pts'] * Fraction(entry['time_base']):
            raise RuntimeError('FFmpeg extraction PTS differs from the indexed source frame')
        name = f'frames/frame_{output_index:06d}.jpg'
        path = out / name
        if not path.is_file():
            raise RuntimeError(f'No extracted image for source frame {source_index}')
        names[source_index] = dict(file=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                   extraction_pts=int(reported_pts), extraction_time_base=str(filter_base))
    return [dict(entry, **names[entry['source_frame_index']]) for entry in selected]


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
                         f"setpts=PTS-STARTPTS,select='gt(scene,{args.scene_threshold})',showinfo", '-f', 'null', '-'])
        cuts = sorted({float(t) for t in re.findall(r'pts_time:([-+0-9.eE]+)', detection.stderr)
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
    frame_index, timing = frame_timeline(source, video, args.max_duration,
                                         getattr(args, 'max_decoded_frames', 100000))
    duration, duration_basis, visual_end = decoded_duration(frame_index, video)
    if not math.isfinite(duration) or duration <= 0 or (args.max_duration is not None and duration > args.max_duration):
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
    # Sparse/VFR final frames can sit beyond an average-fps scheduling margin.
    # Preserve the actual final decodable state independently of that heuristic.
    times = sorted(set(times + [frame_index[-1]['time']]))
    if len(times) > args.max_frames:
        raise ValueError(f'{len(times)} frames exceed --max-frames; adjust sampling or segment input')
    out.mkdir(parents=True, exist_ok=True)
    (out / 'frames').mkdir()
    digest = hashlib.sha256()
    with source.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    selected = select_frames(frame_index, times)
    timing.update(duration_basis=duration_basis, visual_end_seconds=visual_end,
                  request_selection='nearest actual decoded PTS; earlier frame wins ties')
    manifest = {'status': 'running', 'source': str(source), 'source_sha256': digest.hexdigest(),
                'duration': duration, 'width': video['width'], 'height': video['height'],
                'candidate_cuts': cuts, 'cuts_verified': False,
                'detector': detector,
                'focus_times': focus,
                'audio_status': 'unavailable',
                'sampling_times_are_approximate': any(entry['timestamp_is_approximate'] for entry in selected),
                'timing': timing,
                'sampling_tail_margin_seconds': tail_margin,
                'frames': [], 'contact_sheets': [], 'contact_sheet_sha256': {}}
    def save():
        (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    save()
    try:
        manifest['frames'] = extract_selected(source, out, selected)
        # Repeated request times may resolve to one actual frame and share its file/hash.
        # Labels show actual source time; the manifest retains every original request.
        for start in range(0, len(times), 24):
            entries = manifest['frames'][start:start + 24]
            sheet = Image.new('RGB', (6 * 180, math.ceil(len(entries) / 6) * 350), '#202020')
            draw = ImageDraw.Draw(sheet)
            for i, entry in enumerate(entries):
                x, y = (i % 6) * 180, (i // 6) * 350
                with Image.open(out / entry['file']) as frame:
                    thumb = ImageOps.contain(frame, (180, 320))
                    sheet.paste(thumb, (x + (180 - thumb.width) // 2, y))
                draw.text((x + 5, y + 326), f"{entry['time']:.3f}s (req {entry['requested_time']:.3f})", fill='white')
            name = f'contact_{start // 24 + 1:02d}.jpg'
            sheet.save(out / name, quality=90)
            manifest['contact_sheets'].append(name)
            manifest['contact_sheet_sha256'][name] = hashlib.sha256((out / name).read_bytes()).hexdigest()
        audio = any(s['codec_type'] == 'audio' for s in metadata['streams'])
        if audio:
            run(['ffmpeg', '-v', 'error', '-i', str(source), '-map', '0:a:0', '-vn',
                 '-ar', '16000', '-ac', '1', str(out / 'audio.wav')])
            manifest['audio_file'] = 'audio.wav'
            manifest['audio_sha256'] = hashlib.sha256((out / 'audio.wav').read_bytes()).hexdigest()
            stream = next(s for s in metadata['streams'] if s['codec_type'] == 'audio')
            try:
                manifest['audio_timeline_offset_seconds'] = float(stream['start_time']) - timing['origin_seconds']
            except (KeyError, ValueError, TypeError):
                manifest['audio_timeline_offset_seconds'] = None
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
    parser.add_argument('--max-frames', type=int, default=10000)
    parser.add_argument('--max-duration', type=float, help='Optional source cap, independent of take duration')
    parser.add_argument('--max-decoded-frames', type=int, default=100000,
                        help='Bound the one-pass decoded timestamp index; does not retain video pixels')
    args = parser.parse_args()
    if (not 0 < args.scene_threshold < 1 or args.max_frames < 1 or not 1 <= args.max_decoded_frames <= 1000000
            or (args.max_duration is not None and (not math.isfinite(args.max_duration) or args.max_duration <= 0))
            or not all(math.isfinite(v) and v > 0 for v in
                       (args.adaptive_threshold, args.min_scene_seconds, args.min_content_val))):
        parser.error('Invalid threshold or limits')
    try:
        analyze(args)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        parser.exit(1, f'Analysis failed: {exc}\n')


if __name__ == '__main__':
    main()
