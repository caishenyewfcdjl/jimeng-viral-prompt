import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


AVAILABLE = bool(importlib.util.find_spec('cv2') and importlib.util.find_spec('numpy'))
SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/motion_probe.py'
spec = importlib.util.spec_from_file_location('motion_probe', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@unittest.skipUnless(AVAILABLE, 'Optional OpenCV/NumPy integration dependencies unavailable')
class MotionProbeTests(unittest.TestCase):
    def setUp(self):
        self.cv2, self.np = module.optional_dependencies()

    def texture(self):
        rng = self.np.random.default_rng(19)
        return rng.integers(0, 256, (320, 480), dtype=self.np.uint8)

    def manifest(self, root, images, times=None, cuts=None):
        root.mkdir(exist_ok=True)
        frames = []
        for index, image in enumerate(images):
            path = root / f'证据帧-{index}.png'
            ok, encoded = self.cv2.imencode('.png', image)
            self.assertTrue(ok)
            path.write_bytes(encoded.tobytes())
            frames.append(dict(file=path.name, time=(times or [i * .2 for i in range(len(images))])[index]))
        data = dict(status='evidence_ready', duration=5, source_sha256='a' * 64,
                    sampling_times_are_approximate=True, candidate_cuts=cuts or [], frames=frames)
        target = root / 'manifest.json'
        target.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return target

    def test_global_translation_measured_with_actual_opencv(self):
        first = self.texture()
        transform = self.np.float32([[1, 0, 12], [0, 1, -7]])
        second = self.cv2.warpAffine(first, transform, (480, 320))
        result = module.image_measurement(first, second, self.cv2, self.np)
        self.assertEqual(result['status'], 'measured', result)
        self.assertAlmostEqual(result['metrics']['center_displacement_px'][0], 12, delta=.4)
        self.assertAlmostEqual(result['metrics']['center_displacement_px'][1], -7, delta=.4)
        self.assertAlmostEqual(result['metrics']['scale'], 1, delta=.01)
        self.assertAlmostEqual(result['metrics']['center_displacement_normalized'][0], 12 / 480, delta=.002)
        self.assertGreater(result['spatial_coverage'], .3)
        self.assertFalse(result['camera_verified'])

    def test_same_textured_image_has_identity_fit_without_camera_claim(self):
        first = self.texture()
        result = module.image_measurement(first, first.copy(), self.cv2, self.np)
        self.assertEqual(result['status'], 'measured')
        self.assertAlmostEqual(result['metrics']['scale'], 1)
        self.assertAlmostEqual(result['metrics']['aligned_mean_absolute_change'], 0)
        self.assertFalse(result['camera_verified'])

    def test_low_texture_is_insufficient_not_zero_motion(self):
        flat = self.np.full((320, 480), 127, dtype=self.np.uint8)
        result = module.image_measurement(flat, flat.copy(), self.cv2, self.np)
        self.assertEqual(result['status'], 'insufficient')
        self.assertIsNone(result['metrics'])
        self.assertIn('low_texture', result['reason'])

    def test_rotation_scale_and_local_residual(self):
        first = self.texture()
        transform = self.cv2.getRotationMatrix2D((240, 160), 3, 1.02)
        second = self.cv2.warpAffine(first, transform, (480, 320))
        second[130:170, 220:260] = 255
        result = module.image_measurement(first, second, self.cv2, self.np)
        self.assertEqual(result['status'], 'measured', result)
        self.assertAlmostEqual(result['metrics']['scale'], 1.02, delta=.02)
        self.assertAlmostEqual(result['metrics']['rotation_degrees'], -3, delta=.8)
        self.assertGreater(result['metrics']['aligned_changed_fraction_over_20'], .005)

    def test_unicode_paths_hashes_and_exclusive_output_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / '中文证据'
            first = self.texture()
            manifest = self.manifest(root, [first, first.copy()])
            output = root / '测量.json'
            cmd = [sys.executable, str(SCRIPT), '--manifest', str(manifest), '--output', str(output)]
            run = subprocess.run(cmd, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr.decode(errors='replace'))
            data = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(data['source_manifest_sha256'], hashlib.sha256(manifest.read_bytes()).hexdigest())
            self.assertEqual(data['frames'][0]['sha256'], hashlib.sha256((root / '证据帧-0.png').read_bytes()).hexdigest())
            self.assertTrue(data['sampling_times_are_approximate'])
            self.assertFalse(data['camera_verified'])
            before = output.read_bytes()
            self.assertNotEqual(subprocess.run(cmd, capture_output=True, timeout=30).returncode, 0)
            self.assertEqual(before, output.read_bytes())

    def test_cuts_gaps_duplicates_and_shot_boundaries_skip(self):
        with tempfile.TemporaryDirectory() as temp:
            image = self.texture()
            manifest = self.manifest(Path(temp), [image] * 6,
                                     times=[0, .2, .2, .8, 1, 1.2], cuts=[.1])
            data = json.loads(manifest.read_text(encoding='utf-8'))
            data['frames'][-2]['shot_id'], data['frames'][-1]['shot_id'] = 's1', 's2'
            manifest.write_text(json.dumps(data), encoding='utf-8')
            report = module.probe(manifest)
            self.assertEqual([p['reason'] for p in report['pairs']],
                             ['crosses_candidate_cut', 'duplicate_time', 'gap_exceeds_max_gap', None, 'different_shot'])
            self.assertEqual(report['counts'], dict(measured=1, insufficient=0, skipped=4))

    def test_limits_bad_times_and_escape_fail_instead_of_truncating(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'inside'
            image = self.texture()
            manifest = self.manifest(root, [image] * 3)
            with self.assertRaisesRegex(ValueError, 'limit exceeded'):
                module.probe(manifest, max_frames=2)
            with self.assertRaisesRegex(ValueError, 'limit exceeded'):
                module.probe(manifest, max_pairs=1)
            with self.assertRaisesRegex(ValueError, 'max_gap'):
                module.probe(manifest, max_gap=float('nan'))
            data = json.loads(manifest.read_text(encoding='utf-8'))
            data['frames'][1]['time'] = -.1
            manifest.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'invalid time'):
                module.probe(manifest)
            outside = Path(temp) / 'outside.png'
            outside.write_bytes((root / '证据帧-0.png').read_bytes())
            data['frames'][1] = dict(file='../outside.png', time=.2)
            manifest.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'escapes evidence'):
                module.probe(manifest)

    def test_compressed_oversized_frame_rejected_before_opencv_decode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.manifest(root, [self.texture()])
            image_path = root / '证据帧-0.png'
            with module.Image.new('L', (4096, 4096), 0) as image:
                image.save(image_path)
            self.assertLess(image_path.stat().st_size, 100_000)
            with patch.object(self.cv2, 'imdecode') as decode:
                with self.assertRaisesRegex(ValueError, 'before decoding'):
                    module.probe(manifest)
                decode.assert_not_called()


if __name__ == '__main__':
    unittest.main()
