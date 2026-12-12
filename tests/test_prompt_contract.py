import copy
import importlib.util
from pathlib import Path
import unittest
import tempfile
import subprocess
import sys
import json
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('prompt_contract', Path(__file__).resolve().parents[1] / 'scripts/prompt_contract.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def bedroom():
    # Reduced behavioral fixture based on case 33. Not a listening-verification claim.
    return dict(duration=9, setup='竖屏。卧室母子对话，仅参考产品图。',
                authoritative_copy='多少钱？二十六块九，到手三瓶啊！', shots=[
                    dict(id='son', start=0, end=4, visual='儿子抓头，闭嘴听报价。', camera='固定近景。'),
                    dict(id='mother', start=4, end=9, visual='妈妈持瓶继续回答。', camera='硬切至固定近景。')],
                lines=[dict(id='ask', start=0, end=1, speaker='儿子', text='多少钱？', delivery='惊讶上扬',
                            audio_status='asr_unverified', visibility={'son': '画内'}),
                       dict(id='answer', start=3, end=6, speaker='妈妈', text='二十六块九，到手三瓶啊！',
                            delivery='肯定回答', audio_status='asr_unverified', visibility={'son': '画外', 'mother': '画内'})])


class ContractTest(unittest.TestCase):
    def test_default_prohibitions_are_required_without_rewriting_plan(self):
        plan = bedroom()
        before = copy.deepcopy(plan)
        text = module.render(plan)
        defaults = module.default_prohibitions()
        self.assertEqual(plan, before)
        self.assertEqual(text.count(defaults), 1)
        self.assertTrue(text.startswith(module.NO_TEXT))
        for line in plan['lines']:
            self.assertEqual(text.count('“' + line['text'] + '”'), 1)
        self.assertEqual(module.check_delivery(plan, text)[0], [])
        self.assertTrue(module.check_delivery(plan, text.replace(defaults, ''))[0])
        self.assertTrue(module.check_delivery(plan, text.replace('禁止缺指、多指、并指', '允许缺指、多指、并指'))[0])

    def test_default_asset_does_not_depend_on_working_directory_or_allow_silent_loss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertTrue(module.DEFAULT_PROHIBITIONS_PATH.is_absolute())
            with patch.object(module, 'DEFAULT_PROHIBITIONS_PATH', root / 'missing.txt'):
                with self.assertRaises(FileNotFoundError):
                    module.render(bedroom())
            empty = root / 'empty.txt'
            empty.write_text(' \n', encoding='utf-8')
            with patch.object(module, 'DEFAULT_PROHIBITIONS_PATH', empty):
                with self.assertRaises(ValueError):
                    module.render(bedroom())

    def test_defaults_keep_scripted_exceptions_and_case_details_local(self):
        defaults = module.default_prohibitions()
        for allowed in ('自然遮挡', '构图裁切', '画外音', '包装', '透明管道', '分屏'):
            self.assertIn(allowed, defaults)
        for local_detail in ('三次', '额头', '紫色', '浅水'):
            self.assertNotIn(local_detail, defaults)
        plan = bedroom()
        plan['shots'][1]['visual'] = '切左右分屏，左侧妈妈持瓶，右侧产品标签特写。'
        self.assertIn(plan['shots'][1]['visual'], module.render(plan))

    def test_fractional_times_are_not_rounded_in_shots_or_cross_cut_speech(self):
        plan = bedroom()
        cut = 4.123456789
        plan['shots'][0]['end'] = cut
        plan['shots'][1]['start'] = cut
        plan['lines'][1]['start'] = 3.23456789
        plan['lines'][1]['end'] = 6.987654321
        text = module.render(plan)
        self.assertIn('0—4.123456789秒', text)
        self.assertIn('3.23456789—4.123456789秒画外', text)
        self.assertIn('4.123456789—6.987654321秒画内', text)
        self.assertIn('3.23456789—6.987654321秒', text)
        self.assertEqual(module.check_delivery(plan, text)[0], [])
        self.assertEqual(module.format_time(4.0), '4')
        self.assertEqual(float(module.format_time(1.23456789e-8)), 1.23456789e-8)

    def test_good_and_wrong_speaker_with_identical_copy(self):
        plan = bedroom()
        text = module.render(plan)
        self.assertEqual(module.check_delivery(plan, text)[0], [])
        self.assertTrue(module.check_delivery(plan, text.replace('妈妈，', '儿子，'))[0])

    def test_added_deleted_repeated_speech(self):
        plan = bedroom()
        text = module.render(plan)
        for bad in (text + '\n“多囤几瓶！”', text.replace('多少钱？', ''), text + text):
            self.assertTrue(module.check_delivery(plan, bad)[0])

    def test_cross_cut_visibility_and_no_duplicate_line(self):
        plan = bedroom()
        self.assertIn('3—4秒画外，4—6秒画内', module.render(plan))
        del plan['lines'][1]['visibility']['mother']
        self.assertTrue(module.check(plan)[0])

    def test_invalid_plan_does_not_reserve_output_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_file, prompt_file = root / 'plan.json', root / 'prompt.md'
            plan = bedroom()
            plan['authoritative_copy'] = 'wrong'
            plan_file.write_text(json.dumps(plan), encoding='utf-8')
            result = subprocess.run([sys.executable, module.__file__, 'render', str(plan_file), str(prompt_file)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(prompt_file.exists())
            plan_file.write_text(json.dumps(bedroom()), encoding='utf-8')
            result = subprocess.run([sys.executable, module.__file__, 'render', str(plan_file), str(prompt_file)], capture_output=True)
            self.assertEqual(result.returncode, 0)
        plan = bedroom()
        plan['lines'].append(copy.deepcopy(plan['lines'][1]))
        self.assertTrue(module.check(plan)[0])

    def test_long_take_and_local_object_state(self):
        cases = [
            ('仓库跟拍', '摄影机持续后退跟随女主持人，最后货车进入背景，同一连续镜头。'),
            ('旧锅交易', '卖锅人单手提锅递出，收货人单手接住，只有两人。'),
            ('餐桌与清洗', '餐桌锅口朝上，随后在清洗镜头单独翻转展示锅外底。'),
            ('穿衣', '人物穿上右手衣袖，抬起手臂整理领口。'),
            ('无商品舞蹈', '舞者从画面左侧旋转至中央，落地屈膝。')]
        for title, visual in cases:
            with self.subTest(title=title):
                plan = dict(duration=10, setup=title, authoritative_copy='', lines=[],
                            shots=[dict(id='s1', start=0, end=10, visual=visual, camera='正面中景。')])
                text = module.render(plan)
                self.assertEqual(module.check_delivery(plan, text)[0], [])
                self.assertTrue(module.check_delivery(plan, text.replace(visual, '切到另一个物体特写。'))[0])

    def test_crowded_copy_warns_without_changing_it(self):
        plan = bedroom()
        plan['lines'][1]['end'] = 4.1
        self.assertTrue(any('crowded' in w for w in module.check(plan)[1]))
        self.assertIn(plan['lines'][1]['text'], module.render(plan))

    def test_requires_explicit_descriptions(self):
        plan = bedroom()
        plan['shots'][0]['camera'] = '保持原片运镜'
        self.assertTrue(module.check(plan)[0])

    def test_unknown_audio_and_nonfinite_time(self):
        plan = bedroom()
        self.assertTrue(module.check(plan)[1])
        plan['duration'] = float('nan')
        self.assertTrue(module.check(plan)[0])


if __name__ == '__main__':
    unittest.main()
