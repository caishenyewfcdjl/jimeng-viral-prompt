"""Import existing WhisperX/Whisper JSON without invoking, downloading or uploading a model."""
import argparse
import difflib
import hashlib
import json
import math
from pathlib import Path


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def file_sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def normalize(data, manifest, speaker_map=None, authoritative_copy=None):
    if not isinstance(data, dict) or not isinstance(manifest, dict):
        raise ValueError('Transcript and manifest must be objects')
    duration = manifest.get('duration')
    if not number(duration) or duration <= 0:
        raise ValueError('Invalid video duration')
    cuts = manifest.get('candidate_cuts', [])
    if not isinstance(cuts, list) or any(not number(t) or not 0 < t < duration for t in cuts):
        raise ValueError('Invalid candidate cuts')
    if cuts != sorted(set(cuts)):
        raise ValueError('Cuts must be sorted and unique')
    bounds = [0, *cuts, duration]
    shots = [dict(id=f'S{i + 1:03d}', start=a, end=b) for i, (a, b) in enumerate(zip(bounds, bounds[1:]))]
    segments = data.get('segments')
    if not isinstance(segments, list) or not segments:
        raise ValueError('Expected nonempty WhisperX/Whisper segments')
    speaker_map = speaker_map or {}
    if not isinstance(speaker_map, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip()
                                               for k, v in speaker_map.items()):
        raise ValueError('Speaker map must map upstream IDs to nonempty role candidates')
    lines, warnings, focus = [], [], set()
    previous = -1
    for i, seg in enumerate(segments):
        if not isinstance(seg, dict):
            raise ValueError('Segment must be an object')
        start, end, text = seg.get('start'), seg.get('end'), seg.get('text')
        if not all(number(v) for v in (start, end)) or not 0 <= start < end <= duration or start < previous:
            raise ValueError(f'Segment {i}: invalid or reordered interval')
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'Segment {i}: empty text')
        previous = start
        raw_speaker = seg.get('speaker')
        if raw_speaker is not None and (not isinstance(raw_speaker, str) or not raw_speaker):
            raise ValueError('Speaker must be a string or absent')
        words = seg.get('words', [])
        if not isinstance(words, list):
            raise ValueError('Words must be a list')
        word_rows, speakers, last_word = [], set(), -1
        for word in words:
            if not isinstance(word, dict) or not isinstance(word.get('word'), str):
                raise ValueError('Word must contain literal word text')
            a, b = word.get('start'), word.get('end')
            row = dict(text=word['word'])
            if a is None and b is None:
                row['timing_status'] = 'unavailable'
            elif not all(number(v) for v in (a, b)) or not start <= a <= b <= end or a < last_word:
                raise ValueError(f'Segment {i}: invalid or reordered word timing')
            else:
                row.update(start=a, end=b, timing_status='asr_unverified')
                last_word = a
            speaker = word.get('speaker')
            if speaker is not None:
                if not isinstance(speaker, str) or not speaker:
                    raise ValueError('Invalid word speaker')
                row['raw_speaker'] = speaker
                speakers.add(speaker)
            score = word.get('score')
            if score is not None:
                if not number(score) or not 0 <= score <= 1:
                    raise ValueError('Word score must lie in [0,1]')
                row['alignment_score'] = score
            word_rows.append(row)
        if raw_speaker is None:
            warnings.append(f'L{i + 1:03d}: speaker unresolved')
        mixed = len(speakers | ({raw_speaker} if raw_speaker else set())) > 1
        if mixed:
            warnings.append(f'L{i + 1:03d}: mixed word speakers; do not assign one role to this whole segment')
        role = None if mixed else speaker_map.get(raw_speaker)
        overlaps = [dict(shot_id=s['id'], start=max(start, s['start']), end=min(end, s['end']),
                         visibility='unverified')
                    for s in shots if s['start'] < end and s['end'] > start]
        lines.append(dict(id=f'L{i + 1:03d}', start=start, end=end, text=text,
                          raw_speaker=raw_speaker, role_candidate=role,
                          speaker_status='mixed_unresolved' if mixed else 'mapped_unverified' if role else 'unresolved',
                          audio_status='asr_unverified', words=word_rows, shot_overlaps=overlaps))
        focus.update((start, end))
    literal = ''.join(line['text'] for line in lines)
    comparison = dict(status='not_supplied')
    if authoritative_copy is not None:
        if not isinstance(authoritative_copy, str):
            raise ValueError('Authoritative copy must be literal text')
        comparison = dict(status='exact' if literal == authoritative_copy else 'different',
                          authoritative_copy=authoritative_copy,
                          differences=[dict(operation=tag, asr=literal[a:b], requested=authoritative_copy[c:d])
                                       for tag, a, b, c, d in difflib.SequenceMatcher(None, literal, authoritative_copy,
                                                                                autojunk=False).get_opcodes() if tag != 'equal'])
    return dict(schema_version=1, status='pending_audio_and_role_review', audio_status='asr_unverified',
                duration=duration, shots=shots, cuts_verified=manifest.get('cuts_verified') is True,
                lines=lines, literal_asr_copy=literal, requested_copy_comparison=comparison,
                focus_times=sorted(focus), warnings=warnings,
                limitations=['ASR text, role identity, tone, pauses and visibility require actual audio/visual review.',
                             'No source dialogue or user copy is rewritten. This is not a ready-to-render prompt plan.'])


def import_file(transcript, manifest_path, output, speaker_map=None, copy_file=None):
    transcript, manifest_path, output = Path(transcript), Path(manifest_path), Path(output)
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    audio = (manifest_path.parent / manifest.get('audio_file', '')).resolve()
    if not audio.is_relative_to(manifest_path.parent.resolve()) or not audio.is_file():
        raise ValueError('Manifest must refer to an existing local extracted audio file')
    data = json.loads(transcript.read_text(encoding='utf-8-sig'))
    mapping = json.loads(Path(speaker_map).read_text(encoding='utf-8-sig')) if speaker_map else None
    requested = Path(copy_file).read_text(encoding='utf-8-sig') if copy_file else None
    result = normalize(data, manifest, mapping, requested)
    result['provenance'] = dict(transcript_sha256=file_sha(transcript), manifest_sha256=file_sha(manifest_path),
                                audio_sha256=file_sha(audio),
                                audio_binding='input_selected_by_caller_not_independently_verified')
    if speaker_map:
        result['provenance']['speaker_map_sha256'] = file_sha(speaker_map)
    if copy_file:
        result['provenance']['copy_file_sha256'] = file_sha(copy_file)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'timeline.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'focus-times.json').write_text(json.dumps(result['focus_times']), encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transcript', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--speaker-map', type=Path)
    parser.add_argument('--copy-file', type=Path)
    args = parser.parse_args()
    try:
        result = import_file(args.transcript, args.manifest, args.output, args.speaker_map, args.copy_file)
        print(json.dumps(dict(status=result['status'], lines=len(result['lines']), warnings=result['warnings']), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'Timeline import failed: {exc}\n')


if __name__ == '__main__':
    main()
