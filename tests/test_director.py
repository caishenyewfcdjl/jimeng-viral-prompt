"""Synthetic, unrelated to private footage."""
import hashlib
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from test_reverse_package import fixture, package, prompt_contract
from test_performance_direction import beat
import segment_plan

CAM = '景别：双人中景转手部近景；机位：柜前略俯；构图：人物左、台面右；取景边界：腰上到只留双手；主体占比：手由一成到半幅；运镜：随手向右下摇；背景参照：柜沿向左上移；焦点：手中袋口；衔接：连续跟拍。'


def reviewed(root):
    d = fixture(root)
    d.update(director_contract=1, performance_contract=1,
             setup='【拍摄】竖屏跟拍【场景】室内工作台【声音】正常对话',
             authoritative_copy='看，看清了吗？')
    raw = b'synthetic middle'
    (root / 'middle.png').write_bytes(raw)
    d['evidence'].append(dict(id='mid', channel='frame', path='middle.png', start=2,
                              end=2, sha256=hashlib.sha256(raw).hexdigest()))
    for f in d['facts']:
        f['text'] = dict(begin='首态：手提包', act='过程：取袋、撕开、倾倒', cam=CAM, end='末态：收回空袋')[f['id']]
        if f['role'] == 'camera':
            f['evidence_ids'].append('mid')
            f['temporal'] = True
    d['shots'][0]['anchors'] = ['取袋', '撕开', '倾倒', '收回空袋']
    b = beat('s1', .5, 3.5)
    b.update(mouth='遮挡', voice='正常音量，第二声更短', action='指向开口', focus='注视开口',
             meaning='提醒对方', sync=[dict(time=1, word='看', action='抬眼')])
    d['lines'][0].update(text=d['authoritative_copy'], performance=[b])
    return d


class DirectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = reviewed(self.root)
        self.plan = package.build_plan(self.data)

    def test_detail_evidence_requires_light_entry_and_sound(self):
        d = self.data
        d['detail_contract'] = 1
        shot = d['shots'][0]
        shot['details'] = dict(light='room', space='room', hands='act', entry='act',
                               contact_count=1, contacts=[dict(time=2, sound='tap')])
        d['facts'][1]['text'] += '；手指：右食指；轨迹：先落后抬；接触：台面；收势：收回；起点：左下画外；入画：右手提袋；落点：胸前'
        d['facts'][1]['evidence_ids'].append('mid')
        shot['fact_ids'].extend(['room', 'tap'])
        d['facts'].append(dict(d['facts'][0], id='room', role='scene',
                               text='光源：左窗；投影：树影落柜上；明暗：面部亮；反光：台沿；前景：斜桌；背景：电脑；朝向：右高左低'))
        raw = b'synthetic impact'
        (self.root/'tap.wav').write_bytes(raw)
        d['evidence'].append(dict(id='audio', channel='audio', path='tap.wav', start=1.5,
                                  end=3, sha256=hashlib.sha256(raw).hexdigest()))
        d['facts'].append(dict(d['facts'][0], id='tap', role='sound', start=2, end=2.1,
                               evidence_ids=['audio'], text='指尖叩桌一声，短促干脆'))
        self.assertEqual(package.check(d, self.root)[0], [])
        out = prompt_contract.render(package.build_plan(d))
        for word in ['指尖叩桌一声', '树影落柜上', '台沿', '左下画外', '接触与现场声同步']:
            self.assertIn(word, out)
        shot['details']['contact_count'] = 2
        self.assertIn('contact count', str(package.check(d, self.root)[0]))
        shot['details']['contact_count'] = 1
        d['facts'][-1]['start'] = 1.8
        self.assertIn('audio', str(package.check(d, self.root)[0]))
        d['facts'][-1]['start'] = 2
        d['facts'][-2]['text'] = '室内暖光'
        self.assertIn('投影', str(package.check(d, self.root)[0]))

    def test_tail_reduction_keeps_every_frame_and_line(self):
        pc = prompt_contract
        base = pc.render(self.plan).split('【默认禁止项】')[0].rstrip()
        for size in (2570, 3890, 3980, 4000, 4001):
            import copy
            plan = copy.deepcopy(self.plan)
            plan['setup'] += '😀' + '详' * (size - pc.units(base) - 2)
            if size > 4000:
                with self.assertRaises(pc.PromptOverflow):
                    pc.render(plan)
                continue
            out = pc.render(plan)
            self.assertLessEqual(pc.units(out), 4000)
            self.assertTrue(out.startswith('严禁出现任何字幕。' * 3))
            self.assertIn(plan['setup'], out)
            self.assertIn(CAM, out)
            self.assertEqual(out.count(plan['authoritative_copy']), 1)
            self.assertEqual(pc.check_delivery(plan, out)[0], [])

    def test_short_overrun_maps_every_clock_without_mutating_source(self):
        import json
        for duration in (16, 17, 17.04):
            plan = reviewed(self.root)
            plan = package.build_plan(plan)
            plan['duration'] = plan['shots'][0]['end'] = duration
            plan['shots'][0]['visual'] += '(2–2s) 接触与现场声同步'
            proof = plan['shots'][0]['camera_proof']
            proof['frames'][1]['offset'] = 8
            proof['frames'][-1]['offset'] = duration-.1
            raw = json.dumps(plan).encode()
            local, report = segment_plan.segment(raw, maximum=15)
            fitted = local[0]
            self.assertEqual(fitted['duration'], 15)
            self.assertEqual(report['source_duration'], duration)
            time = round(15 / duration, 6)
            self.assertEqual(fitted['lines'][0]['performance'][0]['sync'][0]['time'], time)
            self.assertIn(f'({round(30/duration, 6)}–', fitted['shots'][0]['visual'])
            self.assertEqual(fitted['authoritative_copy'], plan['authoritative_copy'])
            self.assertEqual(plan['duration'], duration)
            self.assertEqual(prompt_contract.check(fitted)[0], [])
            plan['preserve_timing'] = True
            self.assertIsNone(prompt_contract.fit_fifteen(plan))
            plan.pop('preserve_timing')
            plan['lines'][0]['text'] = plan['authoritative_copy'] = '看' * 21
            self.assertIsNone(prompt_contract.fit_fifteen(plan))

    def test_evidence_and_delivery(self):
        self.assertEqual(package.check(self.data, self.root)[0], [])
        result = prompt_contract.render(self.plan)
        self.assertEqual(result.count('看，看清了吗？'), 1)
        for text in ('保持遮挡', '1秒说到', CAM, '取袋、撕开、倾倒'):
            self.assertIn(text, result)
        for text in ('本人对口型', '整体说法', '句意与动机', 'middle.png'):
            self.assertNotIn(text, result)
        self.assertTrue(prompt_contract.check_delivery(self.plan, result.replace('看清了吗？', ''))[0])
        (self.root / 'middle.png').write_bytes(b'changed')
        self.assertTrue(package.check(self.data, self.root)[0])

    def test_no_generic_camera_or_rewrite(self):
        s = self.plan['shots'][0]
        for value in ['固定中景', CAM.replace('双人中景', '全景'), CAM.replace('向右下摇', '向左上摇')]:
            s['camera'] = value
            with self.assertRaises(ValueError):
                prompt_contract.render(self.plan)
        s['camera_proof']['description'] = s['camera'] = '固定中景'
        self.assertIn('取景边界', str(prompt_contract.check(self.plan)[0]))

    def test_missing_motion_evidence(self):
        cam = self.data['facts'][2]
        cam['evidence_ids'].remove('mid')
        self.assertIn('落帧', str(package.check(self.data, self.root)[0]))

    def test_action_and_clock(self):
        local = segment_plan.local_plan(self.plan, {}, 0, 4, 1, {})
        self.assertEqual(prompt_contract.render(local), prompt_contract.render(self.plan))
        s = local['shots'][0]
        s['visual'] = s['visual'].replace('撕开、倾倒', '倾倒、撕开')
        self.assertIn('anchor', str(prompt_contract.check(local)[0]))
