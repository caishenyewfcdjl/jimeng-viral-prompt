"""Behavioral checks use original synthetic evidence, not user media."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import reverse_package as package
import prompt_contract


def fixture(root):
    for name, raw in [('begin.png', b'synthetic initial'), ('end.png', b'synthetic ending'),
                      ('product.png', b'synthetic product'), ('request.txt', '用户指定：展示锅外底'.encode())]:
        (root / name).write_bytes(raw)
    evidence = [dict(id='e0', channel='frame', path='begin.png', start=0, end=0),
                dict(id='e1', channel='frame', path='end.png', start=3.9, end=3.9),
                dict(id='p', channel='product_image', path='product.png'),
                dict(id='r', channel='request', path='request.txt')]
    for e in evidence:
        e['sha256'] = package.digest(root / e['path'])
    facts = []
    for fid, role, value, en in [
        ('begin', 'initial', '母亲站左边，锅口朝上，双手放下。', 'The mother stands left; the pan is upright.'),
        ('act', 'action', '母亲将右手从腰侧举到胸前，左手保持放下。', 'She raises her right hand from waist to chest.'),
        ('cam', 'camera', '平视固定中景，相机不随右手移动。', 'Locked eye-level medium shot.'),
        ('end', 'ending', '右手停在胸前，锅仍正放在桌上。', 'Her hand stops at chest height; the pan remains upright.')]:
        facts.append(dict(id=fid, shot_id='s1', role=role, status='observed', text=value, text_en=en,
                          start=0, end=4, temporal=role == 'action', evidence_ids=['e0', 'e1'], entity_ids=['mother']))
    return dict(schema_version=1, delivery='direct', reference_mode='product_image_only', duration=4,
                setup='竖屏，家庭厨房，母子对话。', setup_en='Vertical video, mother and son in a home kitchen.',
                authoritative_copy='柠帮手除皱啫喱多少钱？',
                evidence=evidence, facts=facts, required_anchors=['begin', 'act', 'cam', 'end'],
                entities=[dict(id='mother', kind='person', identity='灰色短发，酒红衬衫', shot_ids=['s1'])],
                assets=[dict(id='product', kind='image', slot=1, role='product', evidence_id='p',
                             description='只参考瓶身及标签，不复制海报版式。',
                             description_en='Product identity only, excluding the poster layout.')],
                shots=[dict(id='s1', start=0, end=4, fact_ids=['begin', 'act', 'cam', 'end'])],
                lines=[dict(id='l1', start=.5, end=3.5, speaker='儿子', speaker_en='Son',
                            delivery='疑问上扬', delivery_en='Rising question', text='柠帮手除皱啫喱多少钱？',
                            audio_status='asr_unverified', visibility={'s1': '画内'})])


class ReversePackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = fixture(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def errors(self):
        return package.check(self.data, self.root)[0]

    def compile(self, english=False):
        source = self.root / 'observations.json'
        source.write_text(json.dumps(self.data, ensure_ascii=False), encoding='utf-8')
        return package.compile_package(source, self.root / 'out', english)

    def test_compiles_all_required_anchors_and_literal_dialogue(self):
        receipt = self.compile()
        plan = json.loads((self.root / 'out/plan.json').read_text(encoding='utf-8'))
        prompt = (self.root / 'out/prompt.md').read_text(encoding='utf-8')
        self.assertEqual(prompt_contract.check_delivery(plan, prompt)[0], [])
        self.assertIn('除皱', prompt)  # Deliberate user wording, not an automatic typo fix.
        for f in self.data['facts']:
            self.assertIn(f['text'], prompt)
            self.assertTrue(receipt['facts'][f['id']]['emitted'])
        self.assertEqual(receipt['semantic_review'], 'pending')
        self.assertFalse(receipt['generation_called'])
        for name, sha in receipt['files'].items():
            self.assertEqual(package.digest(self.root / 'out' / name), sha)

    def test_over_limit_routes_to_segmentation_before_single_prompt(self):
        self.data['duration'] = self.data['shots'][0]['end'] = 31
        self.data['evidence'][1].update(start=30.9, end=30.9)
        for fact in self.data['facts']:
            fact['end'] = 31
        receipt = self.compile(english=True)
        self.assertEqual(receipt['status'], 'needs_segmentation')
        for suffix in ('', '-en'):
            self.assertIn(f'plan{suffix}.json', receipt['files'])
            self.assertNotIn(f'prompt{suffix}.md', receipt['files'])

    def test_missing_anchor_and_wrong_shot_rejected(self):
        self.data['required_anchors'].append('missing')
        self.assertTrue(self.errors())
        self.data['required_anchors'].pop()
        self.data['facts'][0]['shot_id'] = 'other'
        self.assertTrue(self.errors())

    def test_middle_frames_do_not_support_opening_ending_or_full_action(self):
        self.data['evidence'][0].update(start=1.8, end=1.8)
        self.data['evidence'][1].update(start=2.2, end=2.2)
        errors = self.errors()
        self.assertTrue(any('initial state' in e for e in errors))
        self.assertTrue(any('ending state' in e for e in errors))
        self.assertTrue(any('bracket' in e for e in errors))

    def test_product_only_cannot_relabel_source_frame_as_product_reference(self):
        self.data['assets'][0]['evidence_id'] = 'e0'
        self.assertTrue(self.errors())
        self.data['assets'][0]['evidence_id'] = 'p'
        self.data['setup'] += '使用原片视频作为运镜参考。'
        self.assertTrue(self.errors())

    def test_duplicate_json_keys_are_rejected_without_output(self):
        source = self.root / 'duplicate.json'
        value = json.dumps(self.data, ensure_ascii=False)
        source.write_text('{"duration":9,' + value[1:], encoding='utf-8')
        with self.assertRaises(ValueError):
            package.compile_package(source, self.root / 'out')
        self.assertFalse((self.root / 'out').exists())

    def test_receipt_retains_entities_times_and_language_bindings(self):
        receipt = self.compile(english=True)
        persisted = json.loads((self.root / 'out/manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt, persisted)
        for f in self.data['facts']:
            binding = receipt['facts'][f['id']]
            self.assertEqual(binding['entity_ids'], f['entity_ids'])
            self.assertEqual((binding['start'], binding['end']), (f['start'], f['end']))
            self.assertEqual(binding['text_en_sha256'], hashlib.sha256(f['text_en'].encode()).hexdigest())
    def test_unknown_inference_quarantined_without_changing_dialogue(self):
        f = dict(id='guess', shot_id='s1', role='performance', status='inferred', text='主角患有焦虑症',
                 start=0, end=4, temporal=False, evidence_ids=[])
        self.data['facts'].append(f)
        self.data['shots'][0]['fact_ids'].append('guess')
        self.compile()
        prompt = (self.root / 'out/prompt.md').read_text(encoding='utf-8')
        self.assertNotIn(f['text'], prompt)
        self.assertIn(f['text'], (self.root / 'out/shots/s1.md').read_text(encoding='utf-8'))

    def test_required_unknown_cannot_be_silently_omitted(self):
        self.data['facts'][1]['status'] = 'unknown'
        self.assertTrue(self.errors())

    def test_hash_change_fails_without_output(self):
        (self.root / 'begin.png').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.compile()
        self.assertFalse((self.root / 'out').exists())

    def test_motion_requires_distinct_frames_and_explicit_temporal(self):
        self.data['facts'][1]['evidence_ids'] = ['e0']
        self.assertTrue(self.errors())
        self.data['facts'][1]['evidence_ids'] = ['e0', 'e1']
        self.data['facts'][1]['temporal'] = False
        self.assertTrue(self.errors())

    def test_same_pixels_at_different_times_not_dynamic_proof(self):
        (self.root / 'end.png').write_bytes((self.root / 'begin.png').read_bytes())
        self.data['evidence'][1]['sha256'] = package.digest(self.root / 'end.png')
        self.assertTrue(self.errors())

    def test_visual_cannot_prove_voice_or_product_action(self):
        self.data['facts'][1]['role'] = 'sound'
        self.assertTrue(self.errors())
        self.data['facts'][1]['role'] = 'action'
        self.data['facts'][1]['evidence_ids'] = ['p']
        self.assertTrue(self.errors())

    def test_clip_must_cover_dynamic_interval(self):
        (self.root / 'clip.mp4').write_bytes(b'synthetic local clip')
        self.data['evidence'].append(dict(id='clip', path='clip.mp4', channel='clip', start=0, end=1,
                                          sha256=package.digest(self.root / 'clip.mp4')))
        self.data['facts'][1]['evidence_ids'] = ['clip']
        self.assertTrue(self.errors())
        self.data['evidence'][-1]['end'] = 4
        self.assertEqual(self.errors(), [])

    def test_user_adaptation_needs_request_evidence(self):
        f = self.data['facts'][1]
        f.update(status='user_requested', request_quote='展示锅外底', evidence_ids=['r'])
        self.assertEqual(self.errors(), [])
        f['evidence_ids'] = ['e0']
        self.assertTrue(self.errors())

    def test_asset_slots_and_product_only_are_enforced(self):
        a = self.data['assets'][0]
        a['slot'] = 2
        self.assertTrue(self.errors())
        a['slot'] = 1
        a['role'] = 'face'
        self.assertTrue(self.errors())
        a.update(role='product', kind='video')
        self.assertTrue(self.errors())

    def test_undeclared_asset_in_prompt_rejected(self):
        self.data['setup'] += '参考@视频1的运镜。'
        self.assertTrue(self.errors())

    def test_duplicate_ids_refs_and_path_escape_rejected(self):
        self.data['shots'][0]['id'] = '../escape'
        self.assertTrue(self.errors())
        self.data = fixture(self.root)
        self.data['shots'][0]['fact_ids'].append('begin')
        self.assertTrue(self.errors())

    def test_entity_identity_not_rebound_to_unknown(self):
        self.data['facts'][0]['entity_ids'] = ['unknown']
        self.assertTrue(self.errors())

    def test_bilingual_routes_keep_native_speech_ids_times(self):
        self.compile(english=True)
        a = json.loads((self.root / 'out/plan.json').read_text(encoding='utf-8'))
        b = json.loads((self.root / 'out/plan-en.json').read_text(encoding='utf-8'))
        self.assertEqual(a['authoritative_copy'], b['authoritative_copy'])
        for la, lb in zip(a['lines'], b['lines']):
            for k in ('text', 'id', 'start', 'end', 'visibility'):
                self.assertEqual(la[k], lb[k])
        self.assertEqual(a['shots'][0]['end'], b['shots'][0]['end'])

    def test_partial_english_never_silently_summarizes(self):
        del self.data['facts'][1]['text_en']
        with self.assertRaises(ValueError):
            self.compile(english=True)
        self.assertFalse((self.root / 'out').exists())

    def test_review_first_is_opt_in_and_has_no_generation_prompt(self):
        self.data['delivery'] = 'review_first'
        self.assertEqual(self.compile()['status'], 'waiting_for_review')
        self.assertFalse((self.root / 'out/prompt.md').exists())
        self.assertTrue((self.root / 'out/plan.json').exists())

    def test_focused_questions_generate_timestamps_not_closed_answers(self):
        self.data['open_questions'] = [dict(shot_id='s1', start=1, end=2, question='视线是否变化？', next_evidence='原尺寸连续帧')]
        self.compile()
        self.assertEqual(json.loads((self.root / 'out/focus-times.json').read_text()), [1, 1.5, 2])
        self.assertEqual(json.loads((self.root / 'out/open-questions.json').read_text(encoding='utf-8')), self.data['open_questions'])

    def test_existing_output_preserved_and_invalid_input_no_residue(self):
        self.compile()
        before = package.digest(self.root / 'out/prompt.md')
        with self.assertRaises(ValueError):
            self.compile()
        self.assertEqual(package.digest(self.root / 'out/prompt.md'), before)
        self.assertFalse(list(self.root.glob('.reverse-*')))

    def test_different_genres_use_same_contract_without_inventing_actions(self):
        for scene in ('仓库口播', '穿衣演示', '双人厨房', '机械维修', '无对白舞蹈'):
            data = copy.deepcopy(self.data)
            data['setup'] = scene
            if scene == '无对白舞蹈':
                data['lines'], data['authoritative_copy'] = [], ''
            self.assertEqual(package.check(data, self.root)[0], [])
            self.assertEqual(package.build_plan(data)['setup'].split('\n')[0], scene)


if __name__ == '__main__':
    unittest.main()
