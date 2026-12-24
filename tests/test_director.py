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
