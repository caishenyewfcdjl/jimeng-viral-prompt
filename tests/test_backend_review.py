import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backend_review as worker


class ReviewTests(unittest.TestCase):
    def fixture(self):
        return dict(checks={k: 'pass' for k in worker.DIMENSIONS}, observations=[dict(observed='RESULT 1.2s: sampled view only')], learning=[])

    def test_sampling_cannot_approve_video_or_audio(self):
        review = worker.validated_review(self.fixture(), 'a' * 64, ['evidence.jpg'])
        self.assertTrue(all(v == 'unknown' for v in review['checks'].values()))
        self.assertEqual(review['audio_status'], 'unavailable')
        self.assertNotIn('acceptance', review)

    def test_visual_failure_preserved_audio_forced_unknown(self):
        value = self.fixture()
        value['checks']['product_use'] = 'fail'
        value['checks']['dialogue'] = 'fail'
        review = worker.validated_review(value, 'a' * 64, ['evidence.jpg'])
        self.assertEqual(review['checks']['product_use'], 'fail')
        self.assertEqual(review['checks']['dialogue'], 'unknown')

    def test_missing_or_malicious_model_schema_rejected(self):
        bad = [dict(checks={}), dict(checks={k: 'unknown' for k in worker.DIMENSIONS}, observations=[])]
        value = self.fixture()
        value['observations'][0]['observed'] = 'Evidence at C:/Users/private/file.jpg'
        bad.append(value)
        for value in bad:
            with self.assertRaises(ValueError):
                worker.validated_review(value, 'a' * 64, ['evidence.jpg'])

    def test_candidate_never_active_rule(self):
        value = self.fixture()
        value['learning'] = [dict(rule='Candidate', evidence='RESULT at 1.2s', limitations='Sampling')]
        review = worker.validated_review(value, 'a' * 64, ['evidence.jpg'])
        self.assertEqual(review['learning'][0]['type'], 'candidate_rule')
        self.assertIn('不自动采纳', review['learning'][0]['limitations'])

    def test_revoked_worker_stops_before_capture_or_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.local.json'
            cfg = dict(schema_version=1, provider='agnes', model=worker.ai.MODEL, base_url=worker.ai.HOSTS[0],
                       credential_file=str(Path(tmp) / 'key.dpapi'), inference_enabled=False)
            worker.ai.save(path, cfg)
            with patch.object(worker, 'capture') as capture, patch.object(worker.ai, 'request') as call:
                with self.assertRaises(worker.ai.BackendError):
                    worker.run(path)
                capture.assert_not_called()
                call.assert_not_called()

    def test_json_fences_are_data_not_executed(self):
        self.assertEqual(worker.parse('```json\n{"checks": {}}\n```'), {'checks': {}})
        with self.assertRaises(ValueError):
            worker.parse('import os; os.system("bad")')

    def test_only_unambiguous_missing_open_brace_recovered(self):
        value = self.fixture()
        self.assertEqual(worker.parse(json.dumps(value)[1:]), value)
        with self.assertRaises(ValueError):
            worker.parse('Here is a review: ' + json.dumps(value))

    def test_uncited_failures_are_demoted_not_archived_as_defects(self):
        value = self.fixture()
        value['checks']['no_overlay'] = 'fail'
        value['findings'] = []
        index = [dict(image_index=1, kind='RESULT', time=14)]
        review = worker.validated_focused_review(value, index, 'a' * 64, ['frame.jpg'])
        self.assertEqual(review['checks']['no_overlay'], 'unknown')
        value['findings'] = [dict(dimension='no_overlay', image_index=1,
                                 observed='RESULT: text floating over scene', conflict='No overlay required')]
        review = worker.validated_focused_review(value, index, 'a' * 64, ['frame.jpg'])
        self.assertEqual(review['checks']['no_overlay'], 'fail')

    def test_reference_or_nonexistent_image_cannot_support_result_failure(self):
        value = self.fixture()
        value['findings'] = [dict(dimension='no_overlay', image_index=1,
                                 observed='Text', conflict='No overlay required')]
        value['checks']['no_overlay'] = 'fail'
        for index in ([], [dict(image_index=1, kind='REFERENCE', time=14)]):
            review = worker.validated_focused_review(value, index, 'a' * 64, ['frame.jpg'])
            self.assertEqual(review['checks']['no_overlay'], 'unknown')

    def test_provider_observation_strings_are_only_normalized_as_data(self):
        value = self.fixture()
        value.update(observations=['RESULT 14.0s: sampled frame'], findings=[])
        review = worker.validated_focused_review(value, [], 'a' * 64, ['frame.jpg'])
        self.assertIn('RESULT 14.0s', review['observations'][0]['observed'])

    def test_focused_images_always_include_actual_result_end(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            (job / 'result').mkdir()
            frames = []
            for number, moment in enumerate((0, 7, 14)):
                name = str(number) + '.jpg'
                Image.new('RGB', (160, 80), 'blue').save(job / 'result' / name)
                frames.append(dict(time=moment, file=name))
            worker.ai.save(job / 'result' / 'manifest.local.json', dict(frames=frames))
            draft = dict(observations=[dict(observed='RESULT 7.00s: alleged defect')])
            images, index = worker.focused_evidence(job, draft)
            self.assertEqual(index[0]['time'], 14)
            self.assertEqual(index[1]['time'], 7)
            self.assertTrue(all(Path(v).exists() for v in images))


if __name__ == '__main__':
    unittest.main()
