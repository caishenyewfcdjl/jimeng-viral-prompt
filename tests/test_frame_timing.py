"""Real decoded timestamp checks with FFmpeg only; no optional scene detector required."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/analyze_video.py'
spec = importlib.util.spec_from_file_location('analyze_frame_timing', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
AVAILABLE = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


@unittest.skipUnless(AVAILABLE, 'FFmpeg/ffprobe unavailable')
class FrameTimingIntegrationTests(unittest.TestCase):
    def encode(self, path, extra=(), duration=1, rate=10, source=None):
        source = source or f'testsrc2=s=64x96:d={duration}:r={rate}'
        command = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', source,
                   *extra, '-c:v', 'ffv1', str(path)]
        subprocess.run(command, capture_output=True, check=True, timeout=30)

    def analyze(self, path, output, extra=()):
        result = subprocess.run([sys.executable, str(SCRIPT), '--input', str(path),
                                 '--output', str(output), '--detector', 'ffmpeg', *extra],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        data = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(data['status'], 'evidence_ready')
        for frame in data['frames']:
            self.assertEqual(frame['sha256'], hashlib.sha256((output / frame['file']).read_bytes()).hexdigest())
            self.assertAlmostEqual(frame['time'], float(Fraction(frame['time_fraction'])))
            self.assertEqual(frame['decoded_pts'] * Fraction(frame['time_base']),
                             frame['extraction_pts'] * Fraction(frame['extraction_time_base']))
            self.assertAlmostEqual(frame['time'], frame['source_pts_time'] - data['timing']['origin_seconds'])
        return data

    def test_long_source_defaults_keep_dense_start_and_real_tail(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'long.mkv'
            self.encode(source, source='color=blue:s=96x32:d=155:r=4')
            data = self.analyze(source, root / 'evidence')
            self.assertGreater(len(data['frames']), 300)
            self.assertEqual(data['frames'][1]['time'], .25)
            self.assertEqual(data['frames'][-1]['time'], 154.75)
            self.assertEqual(data['duration'], 155)

    def test_cfr_actual_and_requested_times_are_distinct(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'cfr.mkv'
            self.encode(source)
            data = self.analyze(source, root / 'evidence')
            self.assertFalse(data['sampling_times_are_approximate'])
            requested = next(f for f in data['frames'] if f['requested_time'] == .25)
            self.assertEqual(requested['time'], .2)
            self.assertEqual(requested['source_frame_index'], 2)
            self.assertAlmostEqual(requested['request_delta_seconds'], -.05)
            self.assertEqual(data['frames'][-1]['time'], .9)

    def test_vfr_unicode_paths_use_real_pts_and_include_final_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / '中文路径'
            root.mkdir()
            source = root / '不等间隔.mkv'
            self.encode(source, ['-vf', "select='eq(n,0)+eq(n,1)+eq(n,2)+eq(n,4)+eq(n,5)+eq(n,8)'", '-fps_mode', 'vfr'])
            data = self.analyze(source, root / '证据')
            self.assertEqual(data['timing']['decoded_frame_count'], 6)
            self.assertEqual(data['duration'], .9)
            self.assertEqual(data['frames'][-1]['time'], .8)
            at_quarter = next(f for f in data['frames'] if f['requested_time'] == .25)
            self.assertEqual(at_quarter['time'], .2)
            self.assertEqual(at_quarter['pts'], 200)
            self.assertEqual(at_quarter['time_base'], '1/1000')
            self.assertEqual(at_quarter['source_frame_index'], 2)

    def test_nonzero_origin_duration_and_candidate_cut_share_zero_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'offset.mkv'
            # Container end is 3 s, while the actual one-second video begins at PTS 2 s.
            self.encode(source, ['-vf', "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='gte(t,0.5)',setpts=PTS+2/TB", '-copyts'],
                        source='color=c=black:s=64x96:d=1:r=10')
            data = self.analyze(source, root / 'evidence')
            self.assertEqual(data['duration'], 1)
            self.assertEqual(data['timing']['origin_seconds'], 2)
            self.assertEqual(data['frames'][0]['time'], 0)
            self.assertEqual(data['frames'][0]['source_pts_time'], 2)
            self.assertTrue(any(abs(cut - .5) <= .001 for cut in data['candidate_cuts']))
            self.assertTrue(all(0 < cut < data['duration'] for cut in data['candidate_cuts']))

    def test_low_frame_rate_tail_is_the_final_decodable_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'low.mkv'
            self.encode(source, duration=4, rate=2)
            data = self.analyze(source, root / 'evidence')
            self.assertEqual(data['frames'][-1]['source_frame_index'], 7)
            self.assertEqual(data['frames'][-1]['time'], 3.5)
            self.assertEqual(data['duration'], 4)
            self.assertTrue(any(f['requested_time'] != f['time'] for f in data['frames']))

    def test_explicit_index_limit_fails_before_creating_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, output = root / 'source.mkv', root / 'evidence'
            self.encode(source)
            result = subprocess.run([sys.executable, str(SCRIPT), '--input', str(source),
                                     '--output', str(output), '--detector', 'ffmpeg', '--max-decoded-frames', '3'],
                                    capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'max-decoded-frames', result.stderr)
            self.assertFalse(output.exists())


class FrameTimingUnits(unittest.TestCase):
    def test_unknown_end_is_not_invented_from_average_rate(self):
        frames = [dict(time=.8, time_fraction='4/5', time_base='1/1000', duration_ticks=None)]
        with self.assertRaisesRegex(ValueError, 'duration unavailable'):
            module.decoded_duration(frames, {'avg_frame_rate': '30/1'})
        duration, basis, visual_end = module.decoded_duration(frames, {'duration': '1.0'})
        self.assertEqual(duration, 1)
        self.assertIsNone(visual_end)
        self.assertIn('unknown', basis)


if __name__ == '__main__':
    unittest.main()
