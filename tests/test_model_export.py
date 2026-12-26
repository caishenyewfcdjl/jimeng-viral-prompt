import copy
import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import model_export as module
import prompt_contract


def fixture():
    return dict(duration=6, setup='家庭厨房，母亲在左、儿子在右。',
                authoritative_copy='柠帮手除皱啫喱多少钱？二十六块九。',
                shots=[dict(id='s1', start=0, end=3, visual='锅口朝上，母亲抬眼看儿子。', camera='固定平视中景。'),
                       dict(id='s2', start=3, end=6, visual='硬切外锅底特写，锅外底朝向镜头。', camera='固定近景。')],
                lines=[dict(id='l1', start=.3, end=2.5, speaker='母亲', text='柠帮手除皱啫喱多少钱？', delivery='上扬提问',
                            audio_status='asr_unverified', visibility={'s1': '画内'}),
                       dict(id='l2', start=2.5, end=5.5, speaker='儿子', text='二十六块九。', delivery='平静回答',
                            audio_status='asr_unverified', visibility={'s1': '画内', 's2': '画外'})])


def profile(target, **updates):
    data=dict(schema_version=1, target=target, model_version='test-profile-only',
              source_url='https://example.com/capability-fixture', checked_on='2026-01-01',
              max_duration_seconds=8, supports_audio=True, negative_prompt='inline', available=True)
    data.update(updates)
    return data


class ModelExportTest(unittest.TestCase):
    def test_all_six_routes_keep_shots_and_literal_native_speech(self):
        original=fixture()
        for target in module.TARGETS:
            with self.subTest(target=target):
                converted, warnings, handoff=module.adapt(original, target)
                prompt=module.render_target(converted, target, handoff)
                self.assertEqual(converted, original)
                self.assertTrue(prompt.startswith('严禁出现任何字幕。' * 3 + '对白仅通过声音呈现，保留产品实物包装原有印刷。'))
                self.assertIn('除皱', prompt)
                for shot in original['shots']:
                    self.assertIn(shot['visual'], prompt)
                    self.assertIn(shot['camera'], prompt)
                for line in original['lines']:
                    self.assertEqual(prompt.count('“'+line['text']+'”'), 1)
                self.assertTrue(warnings)
                self.assertFalse(handoff)

    def test_jimeng_default_is_existing_exact_delivery(self):
        plan=fixture()
        self.assertEqual(module.render_target(plan, 'jimeng'), prompt_contract.render(plan))

    def test_asset_alias_only_touches_visual_fields_and_preserves_spoken_tokens(self):
        plan=fixture()
        plan['setup']+=' @图片1只参考产品。'
        plan['shots'][0]['visual']+='手持@图片1。'
        plan['lines'][0]['text']='我说@图片1。'
        plan['authoritative_copy']=''.join(l['text'] for l in plan['lines'])
        assets=[dict(kind='image', slot=1, role='product', token='@Image 1')]
        converted, _, _=module.adapt(plan,'veo',assets=assets)
        self.assertIn('@Image 1', converted['setup'])
        self.assertIn('@Image 1', converted['shots'][0]['visual'])
        self.assertEqual(converted['lines'], plan['lines'])
        self.assertIn('@图片1', converted['lines'][0]['text'])
        self.assertIn('@图片1', plan['setup'])

    def test_reference_kind_order_and_product_only_boundaries(self):
        plan=fixture()
        plan['setup']+='@图片1'
        for assets in ([], [dict(kind='image',slot=2,role='product',token='@Image 2')],
                       [dict(kind='image',slot=1,role='character',token='@Image 1')],
                       [dict(kind='image',slot=1,role='product',token='@Video 1')]):
            with self.subTest(assets=assets), self.assertRaises(ValueError):
                module.adapt(plan,'kling',assets=assets)
        plan['setup']='参考视频的运镜。'
        with self.assertRaisesRegex(ValueError,'unprovided'):
            module.adapt(plan,'sora')

    def test_declared_profile_limit_never_compresses_or_changes_model(self):
        plan=fixture()
        with self.assertRaisesRegex(ValueError,'segment explicitly'):
            module.adapt(plan,'veo',profile('veo',max_duration_seconds=4))
        with self.assertRaisesRegex(ValueError,'mismatch'):
            module.adapt(plan,'veo',profile('sora'))
        _, warnings, _=module.adapt(plan,'veo',profile('veo',available=False))
        self.assertTrue(any('unavailable' in w for w in warnings))
        for patch in ({'supports_audio':'yes'}, {'negative_prompt':'API_guess'},
                      {'max_duration_seconds':float('inf')}, {'checked_on':'9999-01-01'}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                module.adapt(plan,'veo',profile('veo',**patch))

    def test_audio_unavailable_routes_original_words_to_separate_handoff(self):
        plan=fixture()
        converted, _, handoff=module.adapt(plan,'wan',profile('wan',supports_audio=False))
        self.assertTrue(handoff)
        prompt=module.render_target(converted,'wan',handoff)
        self.assertNotIn('“',prompt)
        self.assertEqual(converted['lines'],plan['lines'])
        audio=module.audio_text(plan)
        for line in plan['lines']:
            self.assertEqual(audio.count('“'+line['text']+'”'),1)
        self.assertIn('2.5—3秒画内（s1）',audio)
        self.assertIn('3—5.5秒画外（s2）',audio)

    def test_export_receipts_no_api_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            source=root/'plan.json'
            raw=module.json_bytes(fixture())
            source.write_bytes(raw)
            receipt=module.export(source,root/'out',target='kling')
            self.assertEqual(receipt['source_plan_sha256'],hashlib.sha256(raw).hexdigest())
            self.assertEqual(receipt['source_dialogue_sha256'],receipt['output_dialogue_sha256'])
            package=json.loads((root/'out/package.json').read_text(encoding='utf-8'))
            self.assertFalse(package['api_ready'])
            self.assertFalse(package['capability_independently_verified'])
            before={p.name:p.read_bytes() for p in (root/'out').iterdir()}
            for name, sha in receipt['files'].items():
                self.assertEqual(hashlib.sha256((root/'out'/name).read_bytes()).hexdigest(),sha)
            with self.assertRaisesRegex(ValueError,'already exists'):
                module.export(source,root/'out',target='kling')
            self.assertEqual(before,{p.name:p.read_bytes() for p in (root/'out').iterdir()})
            self.assertEqual(source.read_bytes(),raw)

    def test_separate_negative_surface_does_not_forbid_real_product_print(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); source=root/'plan.json'; source.write_bytes(module.json_bytes(fixture()))
            pf=root/'profile.json'; pf.write_bytes(module.json_bytes(profile('veo',negative_prompt='separate')))
            module.export(source,root/'out','veo',pf)
            self.assertIn('保留产品实物包装', (root/'out/prompt.md').read_text(encoding='utf-8'))
            negative=(root/'out/negative.md').read_text(encoding='utf-8')
            self.assertNotIn('包装',negative)
            self.assertEqual(negative.strip(), '字幕、标题、贴纸、角标、水印、悬浮文字。')

    def test_cli_and_duplicate_json_fail_before_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); source=root/'plan.json'; source.write_bytes(module.json_bytes(fixture()))
            script=Path(module.__file__)
            cmd=[sys.executable,str(script),'--plan',str(source),'--output',str(root/'cli'),'--target','sora']
            run=subprocess.run(cmd,capture_output=True,timeout=15)
            self.assertEqual(run.returncode,0,run.stderr)
            source.write_text('{"duration":1,"duration":2}',encoding='utf-8')
            cmd[cmd.index(str(root/'cli'))]=str(root/'bad')
            run=subprocess.run(cmd,capture_output=True,timeout=15)
            self.assertNotEqual(run.returncode,0)
            self.assertFalse((root/'bad').exists())


if __name__=='__main__':
    unittest.main()
