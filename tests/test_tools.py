import copy
import importlib.util
import tempfile
import unittest
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ToolsTest(unittest.TestCase):
    def test_sampling_covers_opening_cut_and_tail(self):
        times = load('analyze_video').sample_times(14.837, [4.12])
        self.assertTrue({0, 0.25, 0.5, 2.75, 4.04, 4.2, 14.777}.issubset(times))
        self.assertEqual(times, sorted(set(times)))
        self.assertTrue(all(0 <= t < 14.837 for t in times))

    def test_invalid_sampling(self):
        sampler = load('analyze_video').sample_times
        for args in [(0, []), (10, [], 0), (float('nan'), [])]:
            with self.assertRaises(ValueError):
                sampler(*args)

    def test_review_requires_evidence_and_honest_audio(self):
        checker = load('check_review').check
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / 'frame.txt').write_text('synthetic test evidence')
            shot = dict(id='s1', start=0, end=2, evidence=['frame.txt'], uncertainties=[])
            for key in ('framing', 'motion', 'action', 'emotion', 'dialogue', 'product_state', 'adaptation'):
                shot[key] = 'synthetic'
            data = dict(version='v001', status='draft', duration=2, audio_status='subtitle_only', shots=[shot])
            errors, warnings = checker(data, base)
            self.assertFalse(errors)
            self.assertTrue(warnings)
            for mutation in ('audio', 'gap', 'missing', 'approval', 'duration'):
                changed = copy.deepcopy(data)
                if mutation == 'audio': changed['audio_status'] = 'audio_verified'
                if mutation == 'gap': changed['shots'][0]['start'] = 0.5
                if mutation == 'missing': changed['shots'][0]['evidence'] = ['missing.jpg']
                if mutation == 'approval': changed['status'] = 'approved'
                if mutation == 'duration': changed['duration'] = 3
                self.assertTrue(checker(changed, base)[0], mutation)


if __name__ == '__main__':
    unittest.main()
