import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('base_intake', Path(__file__).resolve().parents[1] / 'scripts/base_intake.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class IntakeTest(unittest.TestCase):
    def test_multiple_results_are_not_versions_or_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = dict(base_token='base', table_id='table')
            record = {'record_id': 'r1', '即梦生成提示词': '一份当前提示词', '是否生成': True,
                      'AI画面成片1': [{'file_token': 'a', 'name': '../../unsafe.mp4'},
                                     {'file_token': 'b', 'name': 'result.mp4'}]}
            index, files = module.archive([record], config, root)
            self.assertEqual(index[0]['outcome'], 'pending_review')
            self.assertEqual(index[0]['prompt_result_binding'], 'unverified')
            self.assertEqual(len(files), 2)
            self.assertTrue(all(Path(f['path']).is_relative_to(root / 'media') for f in files))

    def test_retries_and_exact_version_diff(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = dict(base_token='base', table_id='table')
            record = {'record_id': 'r1', '画面需求描述': '换产品'}
            first, _ = module.archive([record], config, root)
            same, _ = module.archive([record], config, root)
            self.assertEqual(first, same)
            record['画面需求描述'] = '换产品、换人物'
            newer, _ = module.archive([record], config, root)
            self.assertNotEqual(first[0]['revision'], newer[0]['revision'])
            folder = root / 'cases' / first[0]['case_id']
            change = json.loads(next(folder.glob('diff-*.json')).read_text(encoding='utf-8'))
            self.assertEqual(change['画面需求描述']['before'], '换产品')
            self.assertEqual(change['画面需求描述']['after'], '换产品、换人物')

    def test_reverting_content_preserves_each_transition(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = dict(base_token='base', table_id='table')
            for text in ['A', 'B', 'A', 'C', 'A']:
                index, _ = module.archive([{'record_id': 'r1', '画面需求描述': text}], config, root)
            folder = root / 'cases' / index[0]['case_id']
            events = [json.loads(p.read_text()) for p in sorted((folder / 'events').glob('*.json'))]
            self.assertEqual(len(events), 5)
            self.assertEqual(len(list(folder.glob('diff-*.json'))), 4)
            for previous, current in zip(events, events[1:]):
                self.assertEqual(previous['after'], current['before'])


if __name__ == '__main__':
    unittest.main()
