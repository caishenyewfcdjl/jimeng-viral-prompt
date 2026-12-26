import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('revise_plan', SCRIPTS / 'revise_plan.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fixture():
    return dict(duration=4, setup='竖屏。母子在厨房。只用产品图参考。',
                authoritative_copy='多少钱？二十六块九。',
                shots=[dict(id='s1', start=0, end=2, visual='儿子看着妈妈，锅口朝上。', camera='固定中景。'),
                       dict(id='s2', start=2, end=4, visual='妈妈举起瓶子回答。', camera='硬切近景。')],
                lines=[dict(id='l1', start=0, end=1, speaker='儿子', text='多少钱？', delivery='惊讶上扬',
                            audio_status='asr_unverified', visibility={'s1': '画内'}),
                       dict(id='l2', start=1.5, end=3.8, speaker='妈妈', text='二十六块九。', delivery='肯定',
                            audio_status='asr_unverified', visibility={'s1': '画外', 's2': '画内'})])


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8')


def change(path=None, before=None, after=None, kind='feedback'):
    return dict(kind=kind, path=['shots', 0, 'visual'] if path is None else path,
                before='儿子看着妈妈，锅口朝上。' if before is None else before,
                after='儿子看着妈妈，锅口朝上，双手停在身侧。' if after is None else after,
                reason='仅补清手的位置，保留其他内容。',
                feedback_quote='这里手部动作不清楚', request_quote='把这一处改成指定内容')


def envelope(raw, changes=None):
    return dict(base_sha256=hashlib.sha256(raw).hexdigest(),
                changes=[change()] if changes is None else changes)


class RevisePlanTest(unittest.TestCase):
    def test_feedback_keeps_every_undeclared_value(self):
        original = fixture()
        raw = encoded(original)
        revised, receipt = module.revise(raw, envelope(raw))
        self.assertEqual(original['lines'], revised['lines'])
        self.assertEqual(original['shots'][1], revised['shots'][1])
        self.assertEqual(original['shots'][0]['camera'], revised['shots'][0]['camera'])
        revised['shots'][0]['visual'] = original['shots'][0]['visual']
        self.assertEqual(original, revised)
        self.assertEqual(receipt['semantic_review'], 'unreviewed')
        self.assertFalse(receipt['authorization_verified'])
        self.assertFalse(receipt['automatic_upload'])

    def test_role_time_copy_and_setup_need_user_edit(self):
        raw = encoded(fixture())
        examples = [(['lines', 0, 'speaker'], '儿子', '爸爸'),
                    (['lines', 0, 'start'], 0, 0.1),
                    (['setup'], fixture()['setup'], '仓库。'),
                    (['lines', 0, 'text'], '多少钱？', '什么价格？')]
        for path, before, after in examples:
            with self.subTest(path=path):
                edit = change(path, before, after)
                with self.assertRaisesRegex(ValueError, 'feedback may only'):
                    module.revise(raw, envelope(raw, [edit]))
        revised, _ = module.revise(raw, envelope(raw, [change(['lines', 0, 'speaker'], '儿子', '爸爸', 'user_edit')]))
        self.assertEqual(revised['lines'][0]['speaker'], '爸爸')
        # A declared change still cannot break the authoritative-copy contract.
        with self.assertRaisesRegex(ValueError, 'invalid revised plan'):
            module.revise(raw, envelope(raw, [change(['lines', 0, 'text'], '多少钱？', '什么价格？', 'user_edit')]))

    def test_copy_update_requires_both_explicit_leaves(self):
        raw = encoded(fixture())
        edits = [change(['lines', 0, 'text'], '多少钱？', '什么价格？', 'user_edit'),
                 change(['authoritative_copy'], '多少钱？二十六块九。', '什么价格？二十六块九。', 'user_edit')]
        revised, _ = module.revise(raw, envelope(raw, edits))
        self.assertEqual(revised['authoritative_copy'], '什么价格？二十六块九。')
        self.assertEqual(revised['lines'][1], fixture()['lines'][1])

    def test_stale_hash_and_exact_before(self):
        raw = encoded(fixture())
        stale = envelope(raw)
        stale['base_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'stale'):
            module.revise(raw, stale)
        stale = envelope(raw)
        stale['changes'][0]['before'] += ' '
        with self.assertRaisesRegex(ValueError, 'before'):
            module.revise(raw, stale)

    def test_no_whole_shot_unknown_or_duplicate_paths(self):
        raw = encoded(fixture())
        for paths in ([change(['shots', 0], fixture()['shots'][0], 'new', 'user_edit')],
                      [change(['shots', '0', 'visual'])],
                      [change(['shots', -1, 'visual'])],
                      [change(['shots', True, 'visual'])],
                      [change(['shots', 0, 'missing'])],
                      [change(), change()],
                      [change(['shots', 0, 'visual', 'extra'])]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                module.revise(raw, envelope(raw, paths))

    def test_container_after_noop_and_missing_quote(self):
        raw = encoded(fixture())
        for edit in (change(after={'camera': 'fixed'}),
                     change(after='儿子看着妈妈，锅口朝上。'),
                     dict(change(), feedback_quote=''),
                     dict(change(kind='user_edit'), request_quote=''),
                     dict(change(), reason='')):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                module.revise(raw, envelope(raw, [edit]))

    def test_finite_and_duplicate_json_keys(self):
        for raw in (b'{"x":NaN}', b'{"x":Infinity}', b'{"x":1e999}', b'{"x":1,"x":2}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                module.loads(raw)
        raw = encoded(fixture())
        with self.assertRaises(ValueError):
            module.revise(raw, envelope(raw, [change(after=float('nan'), kind='user_edit')]))

    def test_write_keeps_original_and_refuses_existing_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = encoded(fixture())
            base, patch_file, output = root / 'base.json', root / 'patch.json', root / 'v002'
            base.write_bytes(raw)
            patch_file.write_bytes(encoded(envelope(raw)))
            receipt = module.write_revision(base, patch_file, output)
            self.assertEqual(base.read_bytes(), raw)
            self.assertEqual(hashlib.sha256((output / 'prompt.md').read_bytes()).hexdigest(), receipt['prompt_sha256'])
            self.assertTrue((output / 'prompt.md').read_text(encoding='utf-8').startswith('严禁出现任何字幕。' * 3))
            frozen = {p.name: p.read_bytes() for p in output.iterdir()}
            with self.assertRaises(FileExistsError):
                module.write_revision(base, patch_file, output)
            self.assertEqual(frozen, {p.name: p.read_bytes() for p in output.iterdir()})

    def test_invalid_patch_does_not_create_output_and_write_failure_cleans_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = encoded(fixture())
            base, patch_file, output = root / 'base.json', root / 'patch.json', root / 'v002'
            base.write_bytes(raw)
            patch_file.write_bytes(encoded(envelope(raw, [change(after='保持原片')])) )
            with self.assertRaises(ValueError):
                module.write_revision(base, patch_file, output)
            self.assertFalse(output.exists())
            patch_file.write_bytes(encoded(envelope(raw)))
            original_open = Path.open
            def failing_open(path, *args, **kwargs):
                if path == output / 'prompt.md':
                    raise OSError('simulated disk failure')
                return original_open(path, *args, **kwargs)
            with patch.object(Path, 'open', failing_open), self.assertRaises(OSError):
                module.write_revision(base, patch_file, output)
            self.assertFalse(output.exists())

    def test_cli_roundtrip_and_failure_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = encoded(fixture())
            base, patch_file, output = root / 'base.json', root / 'patch.json', root / 'v002'
            base.write_bytes(raw)
            patch_file.write_bytes(encoded(envelope(raw)))
            cmd = [sys.executable, str(SCRIPTS / 'revise_plan.py'), '--plan', str(base),
                   '--patch', str(patch_file), '--output', str(output)]
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            self.assertEqual(json.loads(result.stdout)['semantic_review'], 'unreviewed')
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
