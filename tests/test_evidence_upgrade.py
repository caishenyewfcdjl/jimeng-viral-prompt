import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


timeline = load('transcript_timeline')
paired = load('paired_review')
analysis = load('analyze_video')


def transcript():
    return dict(segments=[dict(start=3, end=6, text='二十六块九。', speaker='SPEAKER_00', words=[
        dict(start=3, end=3.8, word='二十六', score=.9, speaker='SPEAKER_00'),
        dict(start=4.2, end=5.8, word='块九。', score=.8, speaker='SPEAKER_00')])])


def manifest(folder, duration=8):
    folder.mkdir()
    frames = []
    for i in range(int(duration * 2)):
        name = f'{i}.jpg'
        Image.new('RGB', (32, 48), (i * 10 % 255, 20, 40)).save(folder / name)
        frames.append(dict(time=i * .5, file=name))
    data = dict(status='evidence_ready', duration=duration, frames=frames, candidate_cuts=[4],
                cuts_verified=False, source_sha256='fixture')
    path = folder / 'manifest.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


class TimelineTests(unittest.TestCase):
    def test_cross_cut_line_preserved_once_and_visibility_not_guessed(self):
        data = timeline.normalize(transcript(), dict(duration=8, candidate_cuts=[4]), {'SPEAKER_00': '妈妈'})
        self.assertEqual(len(data['lines']), 1)
        line = data['lines'][0]
        self.assertEqual(line['text'], '二十六块九。')
        self.assertEqual([(s['start'], s['end']) for s in line['shot_overlaps']], [(3, 4), (4, 6)])
        self.assertEqual([s['visibility'] for s in line['shot_overlaps']], ['unverified', 'unverified'])
        self.assertEqual(line['audio_status'], 'asr_unverified')
        self.assertEqual(line['speaker_status'], 'mapped_unverified')

    def test_role_not_inferred_from_diarization_id(self):
        data = timeline.normalize(transcript(), dict(duration=8))
        self.assertIsNone(data['lines'][0]['role_candidate'])
        self.assertEqual(data['lines'][0]['raw_speaker'], 'SPEAKER_00')

    def test_mixed_word_speakers_do_not_inherit_one_role(self):
        data = transcript()
        data['segments'][0]['words'][1]['speaker'] = 'SPEAKER_01'
        line = timeline.normalize(data, dict(duration=8), {'SPEAKER_00': '妈妈'})['lines'][0]
        self.assertIsNone(line['role_candidate'])
        self.assertEqual(line['speaker_status'], 'mixed_unresolved')

    def test_untimed_word_does_not_receive_fabricated_timing(self):
        data = transcript()
        data['segments'][0]['words'].append(dict(word='啊'))
        word = timeline.normalize(data, dict(duration=8))['lines'][0]['words'][-1]
        self.assertEqual(word['timing_status'], 'unavailable')
        self.assertNotIn('start', word)

    def test_user_copy_diff_does_not_rewrite_either_side(self):
        requested = '柠帮手除皱啫喱。'
        data = timeline.normalize(transcript(), dict(duration=8), authoritative_copy=requested)
        self.assertEqual(data['literal_asr_copy'], '二十六块九。')
        self.assertEqual(data['requested_copy_comparison']['authoritative_copy'], requested)
        self.assertEqual(data['requested_copy_comparison']['status'], 'different')

    def test_bad_times_rejected_before_output_creation(self):
        for field, value in [('start', float('nan')), ('end', 9), ('start', True), ('start', 7)]:
            with self.subTest(field=field, value=value):
                data = transcript()
                data['segments'][0][field] = value
                with self.assertRaises(ValueError):
                    timeline.normalize(data, dict(duration=8))
        data = transcript()
        data['segments'][0]['words'][0]['end'] = 9
        with self.assertRaises(ValueError):
            timeline.normalize(data, dict(duration=8))

    def test_import_receipt_and_existing_output_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'asr.json'
            source.write_text(json.dumps(transcript()), encoding='utf-8')
            evidence = root / 'manifest.json'
            evidence.write_text(json.dumps(dict(duration=8, audio_file='audio.wav')), encoding='utf-8')
            (root / 'audio.wav').write_bytes(b'fake test audio; no listening claim')
            data = timeline.import_file(source, evidence, root / 'out')
            self.assertEqual(data['provenance']['audio_sha256'], timeline.file_sha(root / 'audio.wav'))
            self.assertEqual(data['provenance']['audio_binding'], 'input_selected_by_caller_not_independently_verified')
            with self.assertRaises(FileExistsError):
                timeline.import_file(source, evidence, root / 'out')


class PairedTests(unittest.TestCase):
    def test_event_alignment_handles_unequal_durations(self):
        anchors = [dict(reference=0, result=0, label='start'), dict(reference=4, result=7, label='handoff'),
                   dict(reference=10, result=12, label='end')]
        mapping = paired.alignment(10, 12, anchors)
        self.assertAlmostEqual(paired.map_time(4, mapping), 7)
        self.assertAlmostEqual(paired.map_time(7, mapping), 9.5)
        self.assertIn('requires_visual_review', mapping['status'])

    def test_no_anchors_is_preview_not_event_match(self):
        mapping = paired.alignment(10, 15)
        self.assertEqual(mapping['status'], 'unverified_preview_only')
        self.assertEqual(paired.map_time(4, mapping), 6)

    def test_reordered_anchor_and_missing_endpoint_fail(self):
        valid = [dict(reference=0, result=0, label='start'), dict(reference=4, result=7, label='event'),
                 dict(reference=10, result=12, label='end')]
        for mutation in ('reordered', 'nan', 'endpoint', 'boolean'):
            anchors = copy.deepcopy(valid)
            if mutation == 'reordered': anchors[1]['result'] = 13
            if mutation == 'nan': anchors[1]['result'] = float('nan')
            if mutation == 'endpoint': anchors.pop()
            if mutation == 'boolean': anchors[1]['reference'] = True
            with self.assertRaises(ValueError):
                paired.alignment(10, 12, anchors)

    def test_pair_builder_generates_evidence_not_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a, b = manifest(root / 'a'), manifest(root / 'b', 10)
            report = paired.build(a, b, root / 'out')
            self.assertEqual(report['status'], 'pending_visual_and_audio_review')
            self.assertTrue(report['contact_sheets'])
            self.assertTrue(all(v == 'unreviewed' for row in report['pairs'] for v in row['dimensions'].values()))
            self.assertTrue(all(row['reference']['sha256'] for row in report['pairs']))
            self.assertFalse(any(row['dimensions'].get('accepted') for row in report['pairs']))
            before = (root / 'out' / 'comparison.json').read_bytes()
            with self.assertRaises(FileExistsError):
                paired.build(a, b, root / 'out')
            self.assertEqual((root / 'out' / 'comparison.json').read_bytes(), before)

    def test_sparse_sampling_delta_is_visible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a, b = manifest(root / 'a'), manifest(root / 'b', 10)
            report = paired.build(a, b, root / 'out')
            self.assertTrue(any(abs(row['result']['sampling_delta_seconds']) > .01 for row in report['pairs']))

    def test_pair_limit_fails_without_silently_dropping_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(ValueError):
                paired.build(manifest(root / 'a'), manifest(root / 'b'), root / 'out', max_pairs=1)
            self.assertFalse((root / 'out').exists())

    def test_frame_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a = manifest(root / 'a')
            Image.new('RGB', (8, 8)).save(root / 'private.jpg')
            data = json.loads(a.read_text())
            data['frames'][0]['file'] = '../private.jpg'
            a.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                paired.load_manifest(a)


class DetectorTests(unittest.TestCase):
    def test_focus_sampling_covers_speech_boundary(self):
        times = analysis.sample_times(8, [4], focus_times=[3.37])
        self.assertTrue({3.33, 3.37, 3.41}.issubset(times))
        for bad in [float('nan'), -1, 9, True]:
            with self.assertRaises(ValueError):
                analysis.sample_times(8, [], focus_times=[bad])

    def test_auto_fallback_is_explicit_and_selected_backend_does_not_fallback(self):
        args = SimpleNamespace(detector='auto', scene_threshold=.3)
        with patch.object(analysis.importlib.util, 'find_spec', return_value=None), patch.object(analysis, 'run', return_value=SimpleNamespace(stderr='pts_time:1.2')):
            cuts, info = analysis.detect_cuts(Path('unused'), 8, args)
            self.assertEqual(cuts, [1.2])
            self.assertEqual(info['backend'], 'ffmpeg-scene')
            self.assertIn('fallback_reason', info)
            args.detector = 'pyscenedetect'
            with self.assertRaises(ValueError):
                analysis.detect_cuts(Path('unused'), 8, args)


if __name__ == '__main__':
    unittest.main()
