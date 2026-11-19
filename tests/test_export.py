import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location('export_case', Path(__file__).resolve().parents[1] / 'scripts/export_case.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ExportTest(unittest.TestCase):
    def case(self):
        return dict(case_id='sample-01', revision='v001', title='合成案例', target_model='example',
                    prompt='产品特写，人物先坐后站。', outcome='not_generated',
                    private_notes='private local business notes', source='C:\\private\\source.mp4')

    def test_local_roundtrip_shares_only_selected_fields(self):
        case = self.case()
        with tempfile.TemporaryDirectory() as td:
            target = module.export(case, td, ['prompt'])
            self.assertEqual(json.loads((target / 'case.json').read_text(encoding='utf-8')), case)
            payload = json.loads((target / 'share-payload.json').read_text(encoding='utf-8'))
            self.assertIn(case['prompt'], payload['body'])
            self.assertNotIn(case['private_notes'], str(payload))
            self.assertNotIn(case['source'], str(payload))
            self.assertEqual(payload['content_sha256'], hashlib.sha256(payload['body'].encode()).hexdigest())
            self.assertEqual(payload['attachments'], [])
            self.assertEqual(len(list(target.iterdir())), 4)
            with self.assertRaises(ValueError):
                module.export(case, td)

    def test_default_payload_does_not_include_prompt(self):
        self.assertNotIn(self.case()['prompt'], module.make_payload(self.case(), [])['body'])

    def test_rejects_unsafe_ids_and_false_generated_success(self):
        for patch in ({'case_id': '../outside'}, {'revision': 'C:\\escape'}, {'outcome': 'accepted'}, {'learning': [{}]}):
            case = {**self.case(), **patch}
            with self.assertRaises(ValueError):
                module.validate(case)

    def test_selected_secrets_and_paths_rejected(self):
        for prompt in ('file:///home/private/file', 'C:\\Users\\name\\movie.mp4', 'token=abcdefghijk12345'):
            with self.assertRaises(ValueError):
                module.make_payload({**self.case(), 'prompt': prompt}, ['prompt'])

    def test_https_case_link_is_not_a_windows_drive_path(self):
        link = 'https://github.com/example/repository/releases/tag/case-01'
        payload = module.make_payload({**self.case(), 'feedback': link}, ['feedback'])
        self.assertIn(link, payload['body'])
        for path in ('C:/Users/name/file.mp4', '路径D:\\private\\file.mp4',
                     '\\\\server\\private\\file.mp4', '/home/name/file.mp4'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                module.make_payload({**self.case(), 'feedback': link + '\n' + path}, ['feedback'])

    def test_success_requires_evidence_and_keeps_limitations(self):
        case = {**self.case(), 'outcome': 'improved', 'generated_evidence': 'local reviewed clip',
                'observations': [{'shot': 's2', 'observed': '瓶盖一致', 'evidence': 'frame s2 comparison'}],
                'learning': [{'type': 'candidate_rule', 'rule': '明确开合状态', 'evidence': 's2 comparison',
                              'limitations': '单案例，不能证明因果'}]}
        module.validate(case)

    def test_accepted_requires_user_or_authorized_criteria_evidence(self):
        case = {**self.case(), 'outcome': 'accepted', 'generated_evidence': 'reviewed generated clip',
                'observations': [{'shot': 's1', 'observed': 'matches framing', 'evidence': 'comparison frame'}]}
        with self.assertRaises(ValueError):
            module.validate(case)
        for basis in ('user_confirmed', 'authorized_criteria'):
            module.validate({**case, 'acceptance': {'basis': basis, 'evidence': 'recorded acceptance evidence'}})


if __name__ == '__main__':
    unittest.main()
