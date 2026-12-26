"""Synthetic only. No personal recordings, uploads or model requests."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import model_export
import prompt_contract
import segment_plan
import segment_review


def encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


def dialogue(lid, start, end, text, visibility, bounds):
    beats = [dict(shot_id=sid, start=a, end=b, basis='user_direction', meaning='分享试用感受',
                  voice='兴奋地先扬后落', emotion='从疑惑转为惊喜', focus='手中物品',
                  action='看镜头' if visibility[sid] == '画内' else '展示细节',
                  **({'expression': '眉梢扬起'} if visibility[sid] == '画内' else {}))
             for sid, a, b in bounds]
    return dict(id=lid, speaker='店员', start=start, end=end, text=text, performance=beats,
                visibility=visibility, delivery='自然口语', audio_status='audio_verified')


class LongForm(unittest.TestCase):
    def asset(self, file, **other):
        content = ('synthetic ' + file).encode()
        (self.root / file).write_bytes(content)
        return dict(file=file, sha256=hashlib.sha256(content).hexdigest(), **other)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        lines = [dialogue('a', .1, 1, '看这里。', {'a': '画内'}, [('a', .1, 1)]),
                 dialogue('b', 30.05, 32, '今天，也很好。', {'b': '画内', 'c': '画外'},
                          [('b', 30.05, 31), ('c', 31, 32)]),
                 dialogue('d', 60.2, 62, '真不错！', {'d': '画内'}, [('d', 60.2, 62)])]
        lines[1]['speech_by_shot'] = {'c': '也很好。', 'b': '今天，'}
        lines[1]['performance'][0]['sync'] = [dict(time=30.15, word='今天', action='点头一次')]
        shots = [dict(id=sid, start=a, end=b, visual=action, camera='正面固定中景')
                 for sid, a, b, action in [('a', 0, 30, '店员抬手。'), ('b', 30, 31, '(首态 30s) 捧起小盒。'),
                                          ('c', 31, 60, '(31–32s) 盒子特写。(末态 60s) 盒盖合上。'),
                                          ('d', 60, 70, '店员点头。')]]
        self.plan = dict(duration=70, setup='全片70秒，沿用上一段 @图片8。', shots=shots, lines=lines,
                         performance_contract=1, authoritative_copy=''.join(l['text'] for l in lines))
        evidence = [self.asset('guide.txt')]
        self.data = dict(schema_version=2, stable_setup='竖屏，室内暖光。', reference_mode='multimodal',
                         entities={'店员': '短发绿衣', '商品': '白色小盒，银色盖'},
                         entity_evidence=evidence, voices={'店员': '明亮女声，语速从容'},
                         on_screen={'a': ['店员'], 'b': ['店员', '商品'], 'c': ['商品'], 'd': ['店员']},
                         boundaries=[dict(time=t, incoming={'店员': '站在左侧', '商品': '盒盖合上'},
                                          outgoing={'店员': '位于右侧', '商品': '盒盖合上'}, evidence=evidence)
                                     for t in (30, 60)],
                         assets=[self.asset('product.png', role='product', entity='商品'),
                                 self.asset('host.png', role='character', entity='店员'),
                                 self.asset('host.wav', role='sound', entity='店员'),
                                 self.asset('grid.png', role='storyboard', cells={'b': [1, 2], 'c': [3]})])

    def source(self):
        raw = encode(self.plan)
        self.data.update(base_sha256=segment_plan.digest(raw))
        return raw

    def run_split(self, maximum=30, minimum=0):
        return segment_plan.segment(self.source(), maximum, self.data, self.root, minimum)

    def test_any_length_full_delivery(self):
        edge = self.data['boundaries'][0]
        for total, maximum, minimum, expected in (
                (30, 30, 5, [30]), (31, 30, 5, [26, 5]), (45, 15, 5, [15]*3),
                (70, 90, 5, [30, 30, 10]), (700, 30, 5, [30]*23 + [10])):
            with self.subTest(total=total):
                stops = list(range(5, total, 5))
                if total == 31:
                    stops.append(26)
                stops = sorted(stops)
                shots, lines = [], []
                for a, b in zip([0, *stops], [*stops, total]):
                    sid = f's{a}'
                    shots.append(dict(id=sid, start=a, end=b, visual='店员展示小盒。', camera='固定中景'))
                    lines.append(dialogue(sid, a, a+.8, f'看{a}。', {sid: '画内'}, [(sid, a, a+.8)]))
                self.plan.update(duration=total, shots=shots, lines=lines,
                                 authoritative_copy=''.join(line['text'] for line in lines))
                self.data['assets'] = self.data['assets'][:3]
                self.data['on_screen'] = {s['id']: ['店员', '商品'] for s in shots}
                self.data['boundaries'] = [dict(edge, time=t) for t in stops]
                source, cont = self.root/'source.json', self.root/'continuity.json'
                source.write_bytes(self.source())
                cont.write_bytes(encode(self.data))
                bundle = self.root / f'out-{total}'
                report = segment_plan.write_segments(source, bundle, maximum, cont, minimum)
                parts = report['segments']
                self.assertEqual([x['local_end'] for x in parts], expected)
                self.assertEqual([x['source_start'] for x in parts], [0, *report['selected_cuts']])
                self.assertEqual([x['source_end'] for x in parts], [*report['selected_cuts'], total])
                self.assertEqual((bundle/'打开我.html').exists(), total > 30)
                if total > 30:
                    self.assertEqual(len(self.page(bundle)['groups']), len(expected))
                    self.assertTrue((bundle/report['delivery']['archive']).is_file())
                timeline = (bundle/'timeline.md').read_text(encoding='utf8')
                copy = []
                for n, part in enumerate(parts, 1):
                    folder = bundle / f'segment-{n:03d}'
                    for name in ('prompt.md', 'uploads.md', 'audio.md'):
                        self.assertIn(f'{folder.name}/{name}', timeline)
                        self.assertTrue((folder/name).is_file())
                    local = json.loads((folder/'plan.json').read_bytes())
                    self.assertEqual(local['shots'][0]['start'], 0)
                    self.assertEqual(local['shots'][-1]['end'], expected[n-1])
                    self.assertEqual([r['sha256'] for r in part['assets']],
                                     [a['sha256'] for a in self.data['assets']])
                    copy.append(local['authoritative_copy'])
                self.assertEqual(''.join(copy), self.plan['authoritative_copy'])

    def page(self, folder):
        html = (folder/'打开我.html').read_text(encoding='utf8')
        return json.loads(html.split('id="data">')[1].split('</script>')[0])

    def deliver(self):
        source, manifest = self.root/'source.json', self.root/'continuity.json'
        source.write_bytes(self.source())
        manifest.write_bytes(encode(self.data))
        target = self.root/'out'
        segment_plan.write_segments(source, target, 30, manifest)
        return target

    def test_offline_delivery_exact_copies_and_private_material_excluded(self):
        title = '书桌</script><script>alert(1)</script>'
        self.data.update(title=title)
        self.data['assets'][-1].update(grid_size=16, cells={'b': [13, 14], 'c': [15, 16]})
        self.data['anchor'] = self.asset('start.mp4', kind='video', start=0, end=1)
        folder = self.deliver()
        with zipfile.ZipFile(folder/'即梦分段交付.zip') as archive:
            self.assertIsNone(archive.testzip())
            self.assertNotIn('guide.txt', str(archive.namelist()))
            self.assertFalse(any(item.endswith('.json') for item in archive.namelist()))
            archive.extractall(self.root/'moved')
        moved = self.root/'moved'
        html = (moved/'打开我.html').read_text(encoding='utf8')
        self.assertNotIn(title, html)
        self.assertNotIn(str(self.root), html)
        page = self.page(moved)
        self.assertEqual(page['title'], title)
        for i, group in enumerate(page['groups'], 1):
            for mode in group['modes']:
                self.assertTrue(mode['prompt'].startswith('严禁出现任何字幕。' * 3 + '对白仅通过声音呈现'))
            main, plain = group['modes'][:2]
            self.assertEqual(main['prompt'], (folder/f'segment-{i:03d}'/'prompt.md').read_text(encoding='utf8'))
            self.assertIn(main['prompt'], (moved/'全部提示词.txt').read_text(encoding='utf8'))
            self.assertEqual(plain['media'], [])
            self.assertNotRegex(plain['prompt'], r'@(图片|视频|音频)')
            for media in main['media']:
                self.assertIn(media['token'], main['prompt'])
                self.assertTrue((moved/media['path']).read_bytes().startswith(b'synthetic'))
        self.assertEqual(page['groups'][0]['modes'][0]['media'][0]['token'], '@视频1')
        self.assertIn('15、16格', page['groups'][1]['modes'][2]['prompt'])

    def test_retake_rebuilds_local_clock_and_rebinds_only_its_references(self):
        self.data['assets'][-1]['cells'] = {'c':[1, 2]}
        self.plan['lines'] = self.plan['lines'][::2]
        self.plan['authoritative_copy'] = '看这里。真不错！'
        self.data['assets'].append(self.asset('another.png', role='storyboard', cells={'b':[1]}))
        modes = self.page(self.deliver())['groups'][1]['modes']
        self.assertEqual(len(modes), 4)
        fix = modes[2]
        self.assertIn('1—30 秒', fix['hint'])
        self.assertIn('31—60 秒', fix['hint'])
        self.assertIn('【0—29秒】', fix['prompt'])
        self.assertIn('(末态 29s)', fix['prompt'])
        self.assertNotIn('捧起小盒', fix['prompt'])
        self.assertEqual([r['token'] for r in fix['media']], ['@图片1', '@图片2'])
        self.assertNotIn('@图片3', fix['prompt'])

    def test_no_retake_cuts_speech(self):
        self.data['assets'][-1]['cells'] = {'b':[1, 2]}
        group = self.page(self.deliver())['groups'][1]
        self.assertEqual(len(group['modes']), 2)
        self.assertIn('跨句', str(group['notes']))

    def test_text_only_archive(self):
        self.data.update(reference_mode='text_only', assets=[])
        folder = self.deliver()
        self.assertTrue(all(len(g['modes']) == 1 and not g['modes'][0]['media']
                            for g in self.page(folder)['groups']))
        with zipfile.ZipFile(folder/'即梦分段交付.zip') as archive:
            self.assertTrue(all(n.endswith(('.html', '.txt')) for n in archive.namelist()))

    def test_no_active_file_in_portable_archive(self):
        self.data['assets'][0] = self.asset('not-a-picture.html', role='product', entity='商品')
        with self.assertRaisesRegex(ValueError, '媒体格式'):
            self.deliver()
        self.assertFalse((self.root/'out').exists())

    def test_default_cap_and_blocked_cut(self):
        raw = self.source()
        self.assertEqual(segment_plan.segment(raw, continuity=self.data, continuity_base=self.root)[1]
                         ['selected_cuts'], [30, 60])
        with self.assertRaisesRegex(ValueError, 'segment_plan'):
            model_export.adapt(self.plan, 'jimeng')
        with self.assertRaisesRegex(ValueError, 'segment_plan'):
            prompt_contract.render(self.plan)
        # A sentence spans the tempting 30s cut. Only the 29s handoff is safe.
        self.plan.update(duration=58, shots=[
            dict(id=sid, start=a, end=b, visual='店员持盒。', camera='中景')
            for sid, a, b in [('a', 0, 29), ('b', 29, 30), ('c', 30, 58)]])
        line = dialogue('talk', 29.2, 31, '看这里。', {'b':'画内', 'c':'画内'},
                        [('b', 29.2, 30), ('c', 30, 31)])
        line['speech_by_shot'] = {'b':'看', 'c':'这里。'}
        self.plan.update(lines=[line], authoritative_copy=line['text'])
        self.data['on_screen'] = {sid: ['店员', '商品'] for sid in 'abc'}
        self.data['boundaries'][1]['time'] = 29
        local, report = self.run_split()
        self.assertEqual(report['speech_blocked_cuts'], [30])
        self.assertEqual(report['selected_cuts'], [29])
        self.assertEqual(local[1]['authoritative_copy'], line['text'])

    def test_independent_uploads_and_local_clocks(self):
        self.root.joinpath('source.json').write_bytes(self.source())
        self.root.joinpath('cont.json').write_bytes(encode(self.data))
        bundle = self.root / 'out'
        report = segment_plan.write_segments(self.root/'source.json', bundle, 30, self.root/'cont.json')
        self.assertEqual(report['selected_cuts'], [30, 60])
        self.assertEqual([s['local_end'] for s in report['segments']], [30, 30, 10])
        self.assertIn('全片 31—60 秒', (bundle/'timeline.md').read_text(encoding='utf8'))
        rendered = []
        reconstructed = ''
        voices = set()
        for n in range(1, 4):
            folder = bundle/f'segment-{n:03d}'
            plan = json.loads((folder/'plan.json').read_bytes())
            rendered.append((folder/'prompt.md').read_text(encoding='utf8'))
            self.assertFalse(prompt_contract.check_delivery(plan, rendered[-1])[0])
            self.assertNotIn('上一段', rendered[-1])
            self.assertNotIn('全片70秒', rendered[-1])
            reconstructed += plan['authoritative_copy']
            refs = json.loads((folder/'assets.json').read_bytes())
            voices.update(x['sha256'] for x in refs if x['role'] == 'sound')
            for target in model_export.TARGETS:
                converted, _, _ = model_export.adapt(plan, target, assets=refs, reference_mode='multimodal')
                self.assertEqual(converted['lines'], plan['lines'])
            self.assertIn('@音频1', (folder/'uploads.md').read_text(encoding='utf8'))
            self.assertIn('host.wav', (folder/'audio.md').read_text(encoding='utf8'))
            self.assertEqual([x['token'] for x in refs if x['role'] == 'character'],
                             ['@图片2' if n == 2 else '@图片1'])
        self.assertEqual(reconstructed, self.plan['authoritative_copy'])
        self.assertEqual(len(voices), 1)
        self.assertNotIn('白色小盒', rendered[0] + rendered[2])
        self.assertNotIn('盒盖合上', rendered[0] + rendered[2])
        for text in ('(首态 0s)', '(1–2s)', '(末态 30s)', '0.15秒', '0.05—1秒', '第1、2格',
                     '本人对口型', '同一人声画外继续', '“今天，”', '“也很好。”'):
            self.assertIn(text, rendered[1])
        self.assertEqual(rendered[1].count('兴奋地先扬后落'), 1)
        self.assertIn('“也很好。”', (bundle/'segment-002'/'audio.md').read_text(encoding='utf8'))

    def test_lips_and_switch_anchored_to_exact_words(self):
        local = self.run_split()[0][1]
        window, = segment_review.speaking_windows(local, [0, .05, .2, .7, 1, 1.3, 1.9])
        self.assertEqual((window['planned_text'], window['start'], window['end']), ('今天，', .05, 1))
        for parts in [None, {'b': '今天，', 'c': '今天，也很好。'}, {'b': '今天', 'c': '很好。'},
                      {'b': '今天，也很好', 'c': '。'}]:
            self.plan['lines'][1]['speech_by_shot'] = parts
            with self.assertRaisesRegex(ValueError, 'speech_by_shot'):
                self.run_split()
        del self.plan['lines'][1]['speech_by_shot']
        with self.assertRaisesRegex(ValueError, 'speech_by_shot'):
            self.run_split()

    def test_sync_word_cannot_belong_to_another_shot(self):
        self.plan['lines'][1]['performance'][0]['sync'][0]['word'] = '也很'
        with self.assertRaisesRegex(ValueError, 'sync word'):
            self.run_split()

    def test_onscreen_speaker_cannot_be_silent_during_own_lines(self):
        self.data['on_screen']['c'].append('店员')
        with self.assertRaisesRegex(ValueError, 'speaker visibility'):
            self.run_split()

    def test_no_missing_stale_or_duplicate_assets(self):
        self.data['assets'].append(deepcopy(self.data['assets'][2]))
        with self.assertRaisesRegex(ValueError, 'master reference'):
            self.run_split()
        self.data['assets'].pop()
        (self.root/'host.wav').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'missing or changed'):
            self.run_split()

    def test_stale_setup_and_invalid_grid(self):
        for bad in ('参考上一段', '按图片3', '@视频9', '全片70秒'):
            self.data['stable_setup'] = bad
            with self.assertRaisesRegex(ValueError, 'stale references'):
                self.run_split()
        self.data['stable_setup'] = '竖屏'
        self.data['assets'][-1]['cells']['c'] = [1]
        with self.assertRaisesRegex(ValueError, 'viewing order'):
            self.run_split()

    def test_product_only_does_not_add_unavailable_sources(self):
        self.data['reference_mode'] = 'product_image_only'
        with self.assertRaisesRegex(ValueError, 'reference mode'):
            self.run_split()
        self.data['assets'] = self.data['assets'][:1]
        parts, receipt = self.run_split()
        self.assertEqual([len(s['assets']) for s in receipt['segments']], [0, 1, 0])
        self.assertIn('明亮女声', parts[0]['setup'])
        self.assertNotIn('@音频', ''.join(p['setup'] for p in parts))

    def long_take(self):
        self.plan.update(lines=[], authoritative_copy='', duration=37, shots=[
            dict(id='x', start=0, end=37, visual='店员演示', camera='沿中轴缓推')])
        self.data.update(voices={}, assets=[], on_screen={'x': ['店员']},
                         parts={'x': [dict(start=a, end=b, visual=v, camera='沿中轴缓推')
                                      for a, b, v in [(0, 25, '靠近'), (25, 30, '转头'), (30, 37, '微笑')]]})
        edges = self.data['boundaries']
        for edge, t in zip(edges, (25, 30)):
            edge.update(time=t, mode='continue', motion='沿中轴等速推进', incoming=deepcopy(edge['outgoing']),
                        anchor=self.asset(f'clean{t}.mp4', kind='video', start=3.5, end=5))

    def test_continuous_take_with_minimum_and_no_fake_edit(self):
        self.long_take()
        segments, receipt = self.run_split(minimum=10)
        self.assertEqual(receipt['continuous_joins'], [25])
        self.assertEqual(len(segments[1]['shots']), 1)
        self.assertNotIn('靠近', segments[1]['shots'][0]['visual'])
        self.assertIn('0—5秒 转头', segments[1]['shots'][0]['visual'])
        self.assertIn('5—12秒 微笑', segments[1]['shots'][0]['visual'])
        self.assertIn('沿中轴等速推进', segments[1]['setup'])
        self.assertIn('@视频1', segments[1]['setup'])
        self.assertNotIn('@视频1', segments[0]['setup'])
        self.assertIn('3.5—5秒', segments[1]['setup'])
        self.assertEqual(self.run_split()[1]['continuous_joins'], [30])

    def test_continuous_invalid_transfers(self):
        self.long_take()
        self.data['boundaries'][1]['incoming']['店员'] = '瞬移至对面'
        with self.assertRaisesRegex(ValueError, 'identical'):
            self.run_split()
        self.data['boundaries'].pop()
        self.data['parts']['x'][0]['end'] = 24.9
        with self.assertRaisesRegex(ValueError, 'gaps'):
            self.run_split()

    def test_continuous_storyboard_scopes_to_current_actions(self):
        self.long_take()
        self.data['assets'] = [self.asset('board.png', role='storyboard', cells={'x': [1, 2, 3, 4]})]
        with self.assertRaisesRegex(ValueError, 'action-specific cells'):
            self.run_split()
        for piece, cells in zip(self.data['parts']['x'], [[1], [2, 3], [4]]):
            piece['cells'] = cells
        plans, _ = self.run_split()
        self.assertIn('第1、2、3格', plans[0]['setup'])
        self.assertIn('第4格', plans[1]['setup'])
        self.assertNotIn('第1', plans[1]['setup'])

    def test_audited_continuation_can_bind_the_serialized_previous_plan(self):
        self.long_take()
        qa = segment_plan.source_audit
        self.plan['source_audit'] = dict(plan_sha256=qa.seal(self.plan),
                                         continuity_sha256=qa.continuity_signature(self.data))
        self.check_review_binding()

    def test_reviewed_continuity_cannot_replace_camera_or_voice(self):
        self.long_take()
        qa = segment_plan.source_audit
        self.plan['source_audit'] = dict(plan_sha256=qa.seal(self.plan),
                                         continuity_sha256=qa.continuity_signature(self.data))
        self.data['stable_setup'] = '横屏固定，室外公园，全程耳语'
        with self.assertRaisesRegex(ValueError, 'verify continuity'):
            self.run_split()
        self.data['parts']['x'][0]['camera'] = '逆向拉远'
        self.plan['source_audit']['continuity_sha256'] = qa.continuity_signature(self.data)
        with self.assertRaisesRegex(ValueError, 'camera changes'):
            self.run_split()

    def test_only_matching_clean_review_can_supply_a_continuation_frame(self):
        self.long_take()
        self.check_review_binding()

    def check_review_binding(self):
        previous = self.run_split()[0][0]
        report = dict(plan_sha256=segment_plan.digest(model_export.json_bytes(previous)),
                      handoff=dict(crossing_lines=[], requested=30, cut_at=30,
                                   frame=self.asset('handoff.png', time=29.96)))
        def bind():
            raw = encode(report)
            (self.root/'review.json').write_bytes(raw)
            self.data['boundaries'][1]['anchor'] = dict(file='review.json', kind='review',
                                                       sha256=segment_plan.digest(raw))
        bind()
        local, receipt = self.run_split()
        self.assertEqual(local[0], previous)
        self.assertEqual(receipt['segments'][1]['assets'][0]['file'], 'handoff.png')
        self.assertIn('@图片1', local[1]['setup'])
        self.assertNotIn('@视频', local[1]['setup'])
        (self.root/'handoff.png').write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'missing or changed'):
            self.run_split()
        report['handoff']['cut_at'] = 25
        bind()
        with self.assertRaisesRegex(ValueError, 'clean frame'):
            self.run_split()
        report['plan_sha256'] = 'f' * 64
        bind()
        with self.assertRaisesRegex(ValueError, 'different preceding'):
            self.run_split()

    def test_crowding_in_a_short_fragment_and_blocked_boundaries(self):
        line = self.plan['lines'][1]
        line['start'] = line['performance'][0]['start'] = 30.9
        line['performance'][0].pop('sync')
        self.assertIn('crowded in this shot', str(self.run_split()[1]['warnings']))
        self.long_take()
        self.data['voices'] = {'店员': '明亮女声，语速从容'}
        self.plan.update(lines=[dialogue('only', 23, 32, '可以。', {'x': '画内'}, [('x', 23, 32)])],
                         authoritative_copy='可以。')
        with self.assertRaisesRegex(ValueError, 'speech-blocked'):
            self.run_split()
