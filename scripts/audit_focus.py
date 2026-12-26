"""Produce local, PTS-verified evidence for an agent's second look at disputed moments."""
from bisect import bisect_left, bisect_right
import json
import math
from pathlib import Path
import tempfile
import wave

from PIL import Image, ImageDraw, ImageOps

from analyze_video import decoded_duration, extract_selected, frame_timeline, run
from paired_review import number, sha


def neighbors(times, start, end):
    """Include two surrounding frames even for a single instant. Sample long spans in time."""
    first = max(0, bisect_left(times, start) - 2)
    stop = min(len(times), bisect_right(times, end) + 2)
    if stop - first <= 16:
        return list(range(first, stop))
    picks = {first, first + 1, stop - 2, stop - 1}
    # Audit windows are centered on a disputed instant. Keep the consecutive
    # center frames even in a long or high-frame-rate interval.
    middle = bisect_left(times, (start + end) / 2, first, stop)
    picks.update(range(max(first, middle - 2), min(stop, middle + 3)))
    for i in range(7):
        t = start + (end - start) * i / 6
        j = bisect_left(times, t, first, stop)
        picks.add(min(range(max(first, j - 1), min(stop, j + 1)), key=lambda n: abs(times[n] - t)))
    return sorted(picks)


def sheet(folder, frames, dest):
    cols = min(4, len(frames))
    image = Image.new('RGB', (cols * 320, math.ceil(len(frames) / cols) * 360), '#202020')
    labels = ImageDraw.Draw(image)
    for i, frame in enumerate(frames):
        x, y = (i % cols) * 320, (i // cols) * 360
        with Image.open(folder / frame['file']) as original:
            thumb = ImageOps.contain(original, (318, 332))
            image.paste(thumb, (x + (320 - thumb.width) // 2, y + (332 - thumb.height) // 2))
        labels.text((x + 8, y + 336), f"#{frame['source_frame_index']}   {frame['time']:.6f}s", fill='white')
    image.save(dest, quality=94)


def audio_sample(source, origin, start, end, dest):
    # Keep delayed onset relative to the first video PTS. Do not invent a silent sample
    # when there were no audio packets in the interval.
    filt = (f'atrim=start={origin+start:.9f}:end={origin+end:.9f},asetpts=PTS-({origin+start:.9f})/TB,'
            f'aresample=24000:async=1:first_pts=0,atrim=end={end-start:.9f}')
    run(['ffmpeg', '-v', 'error', '-copyts', '-i', str(source), '-map', '0:a:0', '-vn',
         '-af', filt, '-ac', '1', '-c:a', 'pcm_s16le', str(dest)])
    with wave.open(str(dest), 'rb') as sample:
        duration = sample.getnframes() / sample.getframerate()
    if not duration:
        dest.unlink()
        return {}
    return dict(audio=dest.name, audio_start=start, audio_end=start + duration, audio_sha256=sha(dest))


def prepare(source: Path, windows: list[dict], output: Path) -> dict:
    """Original seconds relative to the first decoded video frame; never use caller IDs as paths."""
    source, output = Path(source).resolve(strict=True), Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError('use a new focus directory')
    if not isinstance(windows, list) or not 1 <= len(windows) <= 24:
        raise ValueError('supply 1 to 24 focus windows per batch')
    seen = set()
    for row in windows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'].strip() or row['id'] in seen:
            raise ValueError('unique nonempty focus id required')
        seen.add(row['id'])
        a, b = row.get('start'), row.get('end')
        if not (number(a) and number(b) and 0 <= a <= b <= a + 3):
            raise ValueError('focus windows must be zero to three seconds')
    fingerprint = sha(source)
    streams = json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(source)]).stdout)['streams']
    video = next((s for s in streams if s['codec_type'] == 'video'), None)
    if not video:
        raise ValueError('no video stream')
    audio = any(s['codec_type'] == 'audio' for s in streams)
    frames, timing = frame_timeline(source, video, max_duration=None)
    duration = decoded_duration(frames, video)[0]
    if any(w['end'] > duration for w in windows):
        raise ValueError('focus window outside decoded source duration')
    times = [f['time'] for f in frames]
    groups = [neighbors(times, w['start'], w['end']) for w in windows]
    selected = [frames[i] for i in sorted({i for group in groups for i in group})]
    report = dict(source_sha256=fingerprint, timing=timing, duration=duration, windows=[])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / 'focus'
        (folder / 'frames').mkdir(parents=True)
        extracted = {f['source_frame_index']: f for f in extract_selected(source, folder, selected)}
        for i, (item, indexes) in enumerate(zip(windows, groups), 1):
            a, b = item['start'], item['end']
            path = folder / f'focus-{i:03}.jpg'
            row = dict(id=item['id'], start=a, end=b, frames=[extracted[n] for n in indexes],
                       sheet=path.name, audio=None)
            sheet(folder, row['frames'], path)
            row['sheet_sha256'] = sha(path)
            if audio:
                row.update(audio_sample(source, timing['origin_seconds'], max(0, a-.25),
                                        min(duration, b+.25), path.with_suffix('.wav')))
            report['windows'].append(row)
        if sha(source) != fingerprint:
            raise ValueError('source changed during extraction')
        (folder / 'focus.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        output.mkdir()
        for file in folder.iterdir():
            file.rename(output / file.name)
    return report
