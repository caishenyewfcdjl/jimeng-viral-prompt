"""Exercise the optional upstream detector against actual encoded video, no model required."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


FFMPEG_AVAILABLE = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
SCENE_AVAILABLE = bool(importlib.util.find_spec('scenedetect'))


@unittest.skipUnless(FFMPEG_AVAILABLE, 'FFmpeg integration dependencies unavailable')
class SceneIntegrationTests(unittest.TestCase):
    def test_low_frame_rate_tail_has_decodable_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'low-rate.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=64x96:d=4:r=10',
                            '-c:v', 'mpeg4', str(source)], capture_output=True, check=True, timeout=30)
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/analyze_video.py'),
                                     '--input', str(source), '--output', str(root / 'evidence'), '--detector', 'ffmpeg'],
                                    capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            data = json.loads((root / 'evidence/manifest.json').read_text())
            self.assertEqual(data['frames'][-1]['time'], 3.9)
            self.assertEqual(data['status'], 'evidence_ready')

    @unittest.skipUnless(SCENE_AVAILABLE, 'Optional scenedetect unavailable')
    def test_color_cut_and_continuous_negative_control(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for cut in (True, False):
                with self.subTest(cut=cut):
                    source = root / f'color-{cut}.mp4'
                    second = '0x008200' if cut else 'red'
                    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=64x96:d=1:r=25',
                                    '-f', 'lavfi', '-i', f'color=c={second}:s=64x96:d=1:r=25',
                                    '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
                                    '-c:v', 'mpeg4', str(source)], capture_output=True, check=True, timeout=30)
                    output = root / f'evidence-{cut}'
                    result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/analyze_video.py'),
                                             '--input', str(source), '--output', str(output), '--detector', 'pyscenedetect',
                                             '--dense-step', '.5', '--step', '1'], capture_output=True, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                    manifest = json.loads((output / 'manifest.json').read_text())
                    self.assertEqual(manifest['status'], 'evidence_ready')
                    self.assertEqual(manifest['detector']['version'], '0.7.3')
                    self.assertIs(manifest['cuts_verified'], False)
                    self.assertEqual(manifest['audio_status'], 'no_audio')
                    if cut:
                        self.assertTrue(any(abs(t - 1) <= .04 for t in manifest['candidate_cuts']))
                    else:
                        self.assertEqual(manifest['candidate_cuts'], [])


if __name__ == '__main__':
    unittest.main()
