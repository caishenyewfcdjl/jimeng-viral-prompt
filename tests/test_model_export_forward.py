"""Independent local export checks using a new multi-role timeline fixture."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import model_export as module


def plan():
    lines = [
        dict(id='grandmother', start=.5, end=2, speaker='奶奶', text='能洗吗？', delivery='试探问句',
             audio_status='asr_unverified', visibility={'wide': '画内'}),
        dict(id='worker', start=3.2, end=6, speaker='工人', text='Yes, this pan is clean.', delivery='平静回答',
             audio_status='asr_unverified', visibility={'wide': '画内', 'detail': '画外'}),
        dict(id='child', start=8, end=9.5, speaker='女儿', text='能洗吗？', delivery='上扬追问',
             audio_status='asr_unverified', visibility={'reaction': '画内'})]
    return dict(duration=10, setup='废品站门口，三人，白天。',
                authoritative_copy=''.join(line['text'] for line in lines), lines=lines,
                shots=[dict(id='wide', start=0, end=4, visual='奶奶在左持锅，工人在右回答。', camera='固定中景。'),
                       dict(id='detail', start=4, end=7, visual='同一口锅外底近景，工人声音延续。', camera='直接切至俯拍特写。'),
                       dict(id='reaction', start=7, end=10, visual='女儿看锅后抬眼提问。', camera='直接切至固定近景。')])


def profile(target, audio=True):
    return dict(schema_version=1, target=target, model_version='local-test-version',
                source_url='https://example.com/local-contract-fixture', checked_on='2026-01-01',
                max_duration_seconds=10, supports_audio=audio, negative_prompt='inline', available=True)


class ModelExportForwardTest(unittest.TestCase):
    def test_six_cli_routes_preserve_repeated_copy_roles_and_cross_cut_times(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'plan.json'
            source.write_bytes(module.json_bytes(plan()))
            for target in module.TARGETS:
                with self.subTest(target=target):
                    output = root / target
                    command = [sys.executable, str(Path(module.__file__)), '--plan', str(source),
                               '--output', str(output), '--target', target]
                    run = subprocess.run(command, capture_output=True, timeout=20)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    data = json.loads((output / 'package.json').read_text(encoding='utf-8'))
                    self.assertEqual(data['plan']['lines'], plan()['lines'])
                    self.assertFalse(data['api_ready'])
                    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
                    self.assertFalse(manifest['generation_called'])
                    self.assertEqual(manifest['source_dialogue_sha256'], manifest['output_dialogue_sha256'])
                    text = (output / 'prompt.md').read_text(encoding='utf-8')
                    self.assertIn('3.2—4秒画内', text)
                    self.assertIn('4—6秒画外', text)
                    for copy_text, count in Counter(line['text'] for line in plan()['lines']).items():
                        self.assertEqual(text.count('“' + copy_text + '”'), count)

    def test_no_native_audio_hands_off_all_exact_words_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'plan.json'
            source.write_bytes(module.json_bytes(plan()))
            for target in module.TARGETS:
                with self.subTest(target=target):
                    profile_file = root / (target + '-profile.json')
                    profile_raw = module.json_bytes(profile(target, audio=False))
                    profile_file.write_bytes(profile_raw)
                    output = root / target
                    receipt = module.export(source, output, target, profile_file)
                    self.assertEqual(receipt['profile_sha256'], hashlib.sha256(profile_raw).hexdigest())
                    data = json.loads((output / 'package.json').read_text(encoding='utf-8'))
                    self.assertEqual(data['audio_route'], 'postproduction')
                    self.assertEqual(data['model_version'], 'local-test-version')
                    self.assertEqual(data['plan']['lines'], plan()['lines'])
                    prompt = (output / 'prompt.md').read_text(encoding='utf-8')
                    audio = (output / 'audio.md').read_text(encoding='utf-8')
                    for text, count in Counter(line['text'] for line in plan()['lines']).items():
                        self.assertEqual(prompt.count('“' + text + '”'), 0)
                        self.assertEqual(audio.count('“' + text + '”'), count)

    def test_unprovided_source_video_rejected_in_every_mode(self):
        source = plan()
        source['setup'] += ' Follow the reference video camera and acting.'
        for mode in ('product_image_only', 'text_only', 'multimodal'):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                module.adapt(source, 'veo', assets=[], reference_mode=mode)

    def test_asset_alias_cannot_smuggle_a_different_reference_or_newline(self):
        source = plan()
        source['setup'] += '@图片1仅用于产品外观。'
        for token in ('alias @Video 1', '@Image 1 @Image 2', '@Image 1\rnew instructions'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                module.adapt(source, 'kling', assets=[dict(kind='image', slot=1, role='product', token=token)])

    def test_invalid_reference_indices_and_audio_dependencies_rejected(self):
        for reference in ('@图片0', '@Image 01', '@Video 0', '@Audio 00'):
            source = plan()
            source['setup'] += reference
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                module.adapt(source, 'generic', reference_mode='multimodal')
        for instruction in ('参考音频语气', 'Use the source audio.', 'Follow reference audio.'):
            for field in ('setup', 'delivery'):
                source = plan()
                if field == 'setup':
                    source['setup'] += instruction
                else:
                    source['lines'][0]['delivery'] = instruction
                with self.subTest(instruction=instruction, field=field), self.assertRaises(ValueError):
                    module.adapt(source, 'generic', reference_mode='multimodal')

    def test_delivery_video_or_undeclared_asset_is_not_spoken_literal(self):
        for instruction in ('跟随源片语气', 'Follow the reference video.', 'Follow original footage.',
                            'Copy the source clip.', '跟随@音频1语气'):
            source = plan()
            source['lines'][0]['delivery'] = instruction
            with self.subTest(instruction=instruction), self.assertRaises(ValueError):
                module.adapt(source, 'veo')
        source = plan()
        source['lines'][0]['text'] = '我说的是参考视频和@视频1。'
        source['authoritative_copy'] = ''.join(line['text'] for line in source['lines'])
        converted, _, _ = module.adapt(source, 'veo')
        self.assertEqual(converted['lines'], source['lines'])

    def test_provided_multimodal_evidence_is_valid_and_delivery_stays_literal(self):
        source = plan()
        source['setup'] += 'Follow the source video.'
        source['lines'][0]['delivery'] += 'Follow original audio @Audio 1.'
        assets = [dict(kind='video', slot=1, role='motion', token='@Video 1'),
                  dict(kind='audio', slot=1, role='sound', token='@Audio 1')]
        converted, _, _ = module.adapt(source, 'veo', assets=assets, reference_mode='multimodal')
        self.assertEqual(converted['lines'], source['lines'])
        for mode in ('product_image_only', 'text_only'):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                module.adapt(source, 'veo', assets=assets, reference_mode=mode)

    def test_empty_or_null_explicit_json_inputs_are_not_missing_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, optional = root / 'plan.json', root / 'optional.json'
            source.write_bytes(module.json_bytes(plan()))
            for field in ('profile_file', 'assets_file'):
                for raw in (b'', b'null', b'   '):
                    optional.write_bytes(raw)
                    output = root / 'never-published'
                    with self.subTest(field=field, raw=raw), self.assertRaises(ValueError):
                        module.export(source, output, **{field: optional})
                    self.assertFalse(output.exists())

    def test_profile_schema_bool_is_not_integer_version(self):
        capability = profile('veo')
        capability['schema_version'] = True
        with self.assertRaisesRegex(ValueError, 'schema mismatch'):
            module.adapt(plan(), 'veo', capability)

    def test_fractional_times_are_not_rounded_by_any_surface(self):
        source = plan()
        source['lines'][1]['start'] = 3.23456789
        source['lines'][1]['end'] = 6.123456789
        for target in module.TARGETS:
            for audio in (True, False):
                converted, _, handoff = module.adapt(source, target, profile(target, audio))
                prompt = module.render_target(converted, target, handoff)
                audio_text = module.audio_text(converted)
                with self.subTest(target=target, audio=audio):
                    self.assertIn('3.23456789—6.123456789秒', audio_text)
                    if audio:
                        self.assertIn('3.23456789—6.123456789秒', prompt)
                    self.assertEqual(converted['lines'], source['lines'])

    def test_output_lock_and_existing_empty_directory_protected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'plan.json'
            source.write_bytes(module.json_bytes(plan()))
            output = root / 'bundle'
            output.mkdir()
            with self.assertRaisesRegex(ValueError, 'already exists'):
                module.export(source, output)
            self.assertEqual(list(output.iterdir()), [])
            self.assertFalse((root / '.bundle.model-export.lock').exists())
            lock = root / '.other.model-export.lock'
            lock.write_bytes(b'owned by another invocation')
            with self.assertRaises(FileExistsError):
                module.export(source, root / 'other')
            self.assertEqual(lock.read_bytes(), b'owned by another invocation')
            self.assertFalse((root / 'other').exists())

    def test_export_render_failure_never_publishes_partial_bundle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'plan.json'
            source.write_bytes(module.json_bytes(plan()))
            with mock.patch.object(module.Path, 'write_bytes', side_effect=OSError('disk write failure')):
                with self.assertRaisesRegex(OSError, 'disk write failure'):
                    module.export(source, root / 'bundle')
            self.assertFalse((root / 'bundle').exists())
            self.assertEqual(list(root.glob('.model-export-*')), [])
            self.assertFalse((root / '.bundle.model-export.lock').exists())

    def test_profile_limits_and_existing_output_never_rewrite_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, profile_file = root / 'plan.json', root / 'profile.json'
            original = module.json_bytes(plan())
            source.write_bytes(original)
            limited = profile('veo')
            limited['max_duration_seconds'] = 8
            profile_file.write_bytes(module.json_bytes(limited))
            output = root / 'bundle'
            with self.assertRaises(ValueError):
                module.export(source, output, 'veo', profile_file)
            self.assertFalse(output.exists())
            module.export(source, output, 'veo')
            before = {p.name: p.read_bytes() for p in output.iterdir()}
            with self.assertRaises(ValueError):
                module.export(source, output, 'veo')
            self.assertEqual(before, {p.name: p.read_bytes() for p in output.iterdir()})
            self.assertEqual(source.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
