import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    import audit_focus
finally:
    sys.path.pop(0)


class FocusTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / 'source.mkv'
        self.output = self.root / 'proof'

    def test_focus_is_bounded_and_respects_decoded_variable_times(self):
        self.assertEqual(audit_focus.neighbors([0, .05, .1, .3, .6, .9], .3, .3), [1, 2, 3, 4, 5])
        indexes = audit_focus.neighbors([i/120 for i in range(500)], .3, 3.3)
        self.assertEqual(indexes[:2], [34, 35])
        self.assertEqual(indexes[-2:], [397, 398])
        self.assertLessEqual(len(indexes), 16)
        self.assertTrue(set(range(214, 219)).issubset(indexes))
        self.video.touch()
        for start, end in [(-1, .2), (.2, .1), (0, 3.1), (False, 1), (0, float('nan'))]:
            with self.assertRaises(ValueError):
                audit_focus.prepare(self.video, [dict(id='x', start=start, end=end)], self.output)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg and ffprobe')
    def test_verified_nonzero_origin_and_delayed_voice(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=green:s=64x96:d=1:r=10',
                        '-f', 'lavfi', '-i', 'sine=frequency=470:duration=0.5:sample_rate=24000',
                        '-vf', 'setpts=PTS+2/TB', '-af', 'asetpts=PTS+2.25/TB',
                        '-c:v', 'ffv1', '-c:a', 'pcm_s16le', str(self.video)], check=True, timeout=30)
        items = [dict(id='../outside', start=.2, end=.2), dict(id='end', start=.4, end=1)]
        report = audit_focus.prepare(self.video, items, self.output)
        self.assertEqual(report, json.loads((self.output / 'focus.json').read_text(encoding='utf-8')))
        self.assertEqual(report['source_sha256'], hashlib.sha256(self.video.read_bytes()).hexdigest())
        point, tail = report['windows']
        self.assertEqual(point['sheet'], 'focus-001.jpg')
        self.assertFalse((self.root / 'outside.jpg').exists())
        self.assertEqual(point['sheet_sha256'], hashlib.sha256((self.output / point['sheet']).read_bytes()).hexdigest())
        self.assertEqual(point['frames'][2]['source_pts_time'], 2.2)
        self.assertAlmostEqual(point['frames'][2]['time'], .2)
        self.assertEqual(tail['frames'][-1]['source_frame_index'], 9)
        self.assertEqual(point['audio_start'], 0)
        with wave.open(str(self.output / point['audio']), 'rb') as clip:
            self.assertAlmostEqual(clip.getnframes() / clip.getframerate(), .45, places=3)
            self.assertFalse(any(clip.readframes(4800)))
            self.assertTrue(any(clip.readframes(4800)))
        with self.assertRaises(FileExistsError):
            audit_focus.prepare(self.video, items, self.output)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg and ffprobe')
    def test_no_audio_does_not_create_evidence(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=white:s=64x96:d=1:r=10',
                        '-c:v', 'ffv1', str(self.video)], check=True, timeout=30)
        with self.assertRaises(ValueError):
            audit_focus.prepare(self.video, [dict(id='x', start=1, end=1.1)], self.output)
        result = audit_focus.prepare(self.video, [dict(id='x', start=0, end=0)], self.output)
        self.assertIsNone(result['windows'][0]['audio'])
        self.assertFalse(list(self.output.glob('*.wav')))
