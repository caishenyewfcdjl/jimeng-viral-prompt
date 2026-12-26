import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('segment_plan', SCRIPTS / 'segment_plan.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
import model_export


def raw(plan):
    return json.dumps(plan, ensure_ascii=False, allow_nan=False).encode('utf-8')


def sample():
    return dict(duration=12, setup='固定人物为母亲和儿子。Only the product image is referenced.',
                authoritative_copy='多少钱？Twenty six yuan.知道了。', shots=[
                    dict(id='s1', start=0, end=4, visual='儿子看妈妈，妈妈持瓶。', camera='正面固定中景，直接切镜。'),
                    dict(id='s2', start=4, end=8, visual='妈妈举起同一瓶子回答。', camera='妈妈固定近景，直接切镜。'),
                    dict(id='s3', start=8, end=12, visual='儿子点头拿手机。', camera='儿子固定近景。')], lines=[
                    dict(id='l1', start=1, end=3, speaker='儿子', text='多少钱？', delivery='疑问', audio_status='asr_unverified', visibility={'s1': '画内'}),
                    dict(id='l2', start=5, end=7, speaker='妈妈', text='Twenty six yuan.', delivery='肯定', audio_status='asr_unverified', visibility={'s2': '画内'}),
                    dict(id='l3', start=9, end=11, speaker='儿子', text='知道了。', delivery='点头回答', audio_status='asr_unverified', visibility={'s3': '画内'})])


class SegmentTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'frame.bin').write_bytes(b'reduced synthetic continuity evidence')

    def continuity(self, plan_raw):
        evidence = [dict(file='frame.bin', sha256=module.digest((self.root / 'frame.bin').read_bytes()))]
        return dict(base_sha256=module.digest(plan_raw),
                    entities={'mother': '同一母亲，紫色衣服。', 'son': '同一儿子，白色衣服。', 'bottle': '同一蓝瓶，白色盖子。'},
                    entity_evidence=evidence,
                    boundaries=[dict(time=t, outgoing={'mother': '站立持瓶。', 'son': '看着母亲。', 'bottle': '母亲手持，盖好。'},
                                     incoming={'mother': '位于近景或画外，仍持瓶。', 'son': '原位置或画外。', 'bottle': '母亲手持，盖好。'},
                                     evidence=evidence) for t in (4, 8)])

    def test_budget_reselects_only_checked_handoffs(self):
        source = sample()
        for shot in source['shots']:
            shot['visual'] += '细节' * 675
        data = raw(source)
        parts, report = module.segment(data, 30, self.continuity(data), self.root)
        self.assertEqual(report['selected_cuts'], [8])
        self.assertTrue(all(len(module.render(part)) <= 4000 for part in parts))
        self.assertEqual(''.join(p['authoritative_copy'] for p in parts), source['authoritative_copy'])

    def test_shift_contact_cue_and_sound_with_their_shot(self):
        source = sample()
        source['shots'][2]['visual'] += '(9.2–9.2s) 接触与现场声同步 (9.2–9.3s) 短促敲击'
        data = raw(source)
        parts, _ = module.segment(data, 8, self.continuity(data), self.root)
        self.assertIn('(1.2–1.2s) 接触与现场声同步 (1.2–1.3s) 短促敲击', module.render(parts[1]))

    def test_exact_local_mapping_and_dialogue_once(self):
        source = sample()
        plan_raw = raw(source)
        local, receipt = module.segment(plan_raw, 8, self.continuity(plan_raw), self.root)
        self.assertEqual(receipt['selected_cuts'], [8])
        self.assertEqual(local[1]['duration'], 4)
        self.assertEqual(local[1]['shots'][0]['id'], 's3')
        self.assertEqual((local[1]['shots'][0]['start'], local[1]['shots'][0]['end']), (0, 4))
        self.assertEqual((local[1]['lines'][0]['start'], local[1]['lines'][0]['end']), (1, 3))
        self.assertEqual([line['text'] for p in local for line in p['lines']], [line['text'] for line in source['lines']])
        self.assertEqual([line['speaker'] for p in local for line in p['lines']], ['儿子', '妈妈', '儿子'])
        self.assertEqual([s['visual'] for p in local for s in p['shots']], [s['visual'] for s in source['shots']])
        self.assertEqual(receipt['source_plan_sha256'], module.digest(plan_raw))
        self.assertEqual(receipt['status'], 'draft')
        self.assertEqual(source, sample())

    def test_split_exports_are_self_contained_and_boundary_scoped(self):
        source = sample()
        source_raw = raw(source)
        continuity = self.continuity(source_raw)
        continuity['boundaries'][1]['outgoing']['bottle'] = '母亲手持，位于画面左侧。'
        continuity['boundaries'][1]['incoming']['bottle'] = '画外，仍由母亲持有。'
        local, receipt = module.segment(source_raw, 8, continuity, self.root)
        for target in model_export.TARGETS:
            for index, part in enumerate(local):
                converted, _, handoff = model_export.adapt(part, target)
                text = model_export.render_target(converted, target, handoff)
                with self.subTest(target=target, segment=index):
                    self.assertNotIn('源片', text)
                    self.assertNotIn('原片', text)
                    self.assertTrue(text.startswith(model_export.prompt_contract.NO_TEXT))
                    self.assertEqual(converted['lines'], part['lines'])
        self.assertIn('仅约束末帧', local[0]['setup'])
        self.assertIn('母亲手持，位于画面左侧。', local[0]['setup'])
        self.assertNotIn('画外，仍由母亲持有。', local[0]['setup'])
        self.assertIn('仅约束首帧', local[1]['setup'])
        self.assertIn('画外，仍由母亲持有。', local[1]['setup'])
        self.assertNotIn('母亲手持，位于画面左侧。', local[1]['setup'])
        self.assertEqual(receipt['segments'][1]['source_start'], 8)

    def test_cross_cut_sentence_kept_whole_by_choosing_another_cut(self):
        source = sample()
        source['lines'][1].update(start=3, end=6, visibility={'s1': '画外', 's2': '画内'})
        plan_raw = raw(source)
        local, receipt = module.segment(plan_raw, 8, self.continuity(plan_raw), self.root)
        self.assertEqual(receipt['speech_blocked_cuts'], [4])
        self.assertEqual(len(local[0]['lines']), 2)
        self.assertEqual(local[0]['lines'][1]['text'], 'Twenty six yuan.')
        self.assertEqual(local[0]['lines'][1]['visibility'], {'s1': '画外', 's2': '画内'})

    def test_cross_cut_audio_or_long_shot_can_make_split_impossible(self):
        source = sample()
        source['lines'][1].update(start=3, end=9, visibility={'s1': '画外', 's2': '画内', 's3': '画外'})
        plan_raw = raw(source)
        with self.assertRaisesRegex(ValueError, 'no generation-ready split'):
            module.segment(plan_raw, 8, self.continuity(plan_raw), self.root)
        single = dict(duration=12, setup='舞者', authoritative_copy='', lines=[],
                      shots=[dict(id='s1', start=0, end=12, visual='舞者连续旋转。', camera='固定全景，一镜到底。')])
        with self.assertRaisesRegex(ValueError, 'no generation-ready split'):
            module.segment(raw(single), 8)

    def test_missing_handoff_never_guesses_later_state(self):
        plan_raw = raw(sample())
        with self.assertRaisesRegex(ValueError, 'evidence-backed handoff'):
            module.segment(plan_raw, 8)
        continuity = self.continuity(plan_raw)
        continuity['boundaries'] = continuity['boundaries'][:1]
        with self.assertRaises(ValueError):
            module.segment(plan_raw, 6, continuity, self.root)
        del continuity['boundaries'][0]['incoming']['bottle']
        with self.assertRaisesRegex(ValueError, 'every entity'):
            module.segment(plan_raw, 8, continuity, self.root)

    def test_no_split_needs_no_handoff_or_changed_setup(self):
        source = sample()
        local, receipt = module.segment(raw(source), 12)
        self.assertEqual(local[0], source)
        self.assertEqual(receipt['selected_cuts'], [])

    def test_sha_evidence_and_json_rejected_before_output(self):
        plan_raw = raw(sample())
        for bad in (b'{"duration": 1,"duration": 2}', b'{"duration":NaN}', b'{"duration":1e400}'):
            with self.assertRaises(ValueError):
                module.segment(bad, 8)
        continuity = self.continuity(plan_raw)
        with self.assertRaisesRegex(ValueError, 'base_sha256'):
            module.segment(plan_raw + b' ', 8, continuity, self.root)
        continuity['boundaries'][0]['evidence'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'missing or changed'):
            module.segment(plan_raw, 8, continuity, self.root)
        for maximum in (0, -1, True, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                module.segment(plan_raw, maximum)

    def test_invalid_cut_and_source_gaps_are_rejected(self):
        source = sample()
        plan_raw = raw(source)
        continuity = self.continuity(plan_raw)
        continuity['boundaries'][0]['time'] = 3.9
        with self.assertRaisesRegex(ValueError, 'real interior'):
            module.segment(plan_raw, 8, continuity, self.root)
        source['shots'][1]['start'] += .0005
        with self.assertRaisesRegex(ValueError, 'exact contiguous'):
            module.segment(raw(source), 8)

    def test_atomic_publish_and_existing_empty_directory_protected(self):
        plan_file, continuity_file = self.root / 'plan.json', self.root / 'continuity.json'
        plan_raw = raw(sample())
        plan_file.write_bytes(plan_raw)
        continuity_file.write_bytes(raw(self.continuity(plan_raw)))
        output = self.root / 'bundle'
        receipt = module.write_segments(plan_file, output, 8, continuity_file)
        self.assertEqual(plan_file.read_bytes(), plan_raw)
        manifest = json.loads((output / 'segments.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest, receipt)
        for i, item in enumerate(receipt['segments'], 1):
            segment_root = output / f'segment-{i:03d}'
            self.assertEqual(module.digest((segment_root / 'prompt.md').read_bytes()), item['prompt_sha256'])
            self.assertEqual(module.digest((segment_root / 'plan.json').read_bytes()), item['plan_sha256'])
        with self.assertRaises(FileExistsError):
            module.write_segments(plan_file, output, 8, continuity_file)
        empty = self.root / 'empty'
        empty.mkdir()
        with self.assertRaises(FileExistsError):
            module.write_segments(plan_file, empty, 8, continuity_file)
        self.assertEqual(list(empty.iterdir()), [])

    def test_failed_validation_does_not_create_output(self):
        source = self.root / 'bad.json'
        source.write_bytes(b'{"duration":2}')
        output = self.root / 'never-published'
        with self.assertRaises(ValueError):
            module.write_segments(source, output, 8)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob('.segment-*')), [])

    def test_render_failure_never_publishes_partial_bundle(self):
        source, continuity_file = self.root / 'plan.json', self.root / 'continuity.json'
        source.write_bytes(raw(sample()))
        continuity_file.write_bytes(raw(self.continuity(source.read_bytes())))
        output = self.root / 'not-partial'
        with mock.patch.object(module, 'render', side_effect=['first prompt', ValueError('second render failed')]):
            with self.assertRaisesRegex(ValueError, 'second render'):
                module.write_segments(source, output, 8, continuity_file)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob('.segment-*')), [])
        self.assertFalse((self.root / '.not-partial.segment.lock').exists())

    def test_exact_cut_speech_and_multiple_speakers(self):
        source = sample()
        source['lines'][0]['end'] = 4
        source['lines'][1].update(start=4, end=6)
        plan_raw = raw(source)
        local, receipt = module.segment(plan_raw, 4, self.continuity(plan_raw), self.root)
        self.assertEqual(receipt['selected_cuts'], [4, 8])
        self.assertEqual(local[1]['lines'][0]['start'], 0)
        self.assertEqual(''.join(p['authoritative_copy'] for p in local), source['authoritative_copy'])

    def test_silent_video_still_requires_visual_handoff(self):
        source = sample()
        source.update(lines=[], authoritative_copy='')
        plan_raw = raw(source)
        local, _ = module.segment(plan_raw, 8, self.continuity(plan_raw), self.root)
        self.assertEqual([p['lines'] for p in local], [[], []])
        self.assertTrue(all(p['authoritative_copy'] == '' for p in local))

    def test_evidence_cannot_escape_declared_base_directory(self):
        plan_raw = raw(sample())
        with tempfile.TemporaryDirectory() as outside:
            file = Path(outside) / 'outside.bin'
            file.write_bytes(b'outside continuity evidence')
            continuity = self.continuity(plan_raw)
            continuity['entity_evidence'] = [dict(file=str(file), sha256=module.digest(file.read_bytes()))]
            with self.assertRaisesRegex(ValueError, 'declared base directory'):
                module.segment(plan_raw, 8, continuity, self.root)


if __name__ == '__main__':
    unittest.main()
