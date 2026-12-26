"""Synthetic second pass and deliberately faulty prompts, without customer media."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_director import reviewed, package, prompt_contract as pc, segment_plan
import source_audit as qa


class AuditTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = root = Path(work.name)
        self.source = root / 'draft.json'
        self.output = root / 'checked'
        self.file = root / 'review.json'
        data = reviewed(root)
        data['detail_contract'] = 1
        data['lines'][0]['audio_status'] = 'audio_verified'
        data['lines'][0]['performance'][0]['basis'] = 'source_reviewed'
        data['shots'][0]['details'] = dict(light='room', space='room', hands='act', entry='act',
                                          contact_count=1, contacts=[dict(time=2, sound='tap')])
        data['facts'][1]['text'] += '；手指：右食指；轨迹：先落后抬；接触：台面；收势：收回；起点：左下画外；入画：右手提袋；落点：胸前'
        data['facts'][1]['evidence_ids'].append('mid')
        data['shots'][0]['fact_ids'].extend(['room', 'tap'])
        data['facts'].append(dict(data['facts'][0], id='room', role='scene',
                                  text='光源：左窗；投影：树影落柜上；明暗：面部亮；反光：台沿；前景：斜桌；背景：电脑；朝向：右高左低'))
        self.video = root / 'clip.mp4'
        self.video.write_bytes(b'synthetic source')
        (root/'track.wav').write_bytes(b'synthetic audio')
        data['evidence'].append(dict(id='audio', channel='audio', path='track.wav', start=0,
                                     end=4, sha256=qa.fingerprint(root/'track.wav')))
        data['facts'].append(dict(data['facts'][0], id='tap', role='sound', start=2, end=2.1,
                                  evidence_ids=['audio'], text='指尖叩桌一声，短促干脆'))
        self.manifest = dict(status='evidence_ready', duration=4, source=str(self.video),
                             source_sha256=qa.fingerprint(self.video), audio_file='track.wav',
                             audio_sha256=qa.fingerprint(root/'track.wav'),
                             frames=[dict(sha256=e['sha256'], time=e['start'])
                                     for e in data['evidence'] if e['channel']=='frame'])
        self.review = dict(manifest='manifest.json', source_sha256=self.manifest['source_sha256'],
                           visual_review='independent_source', audio_review='listened', reference=data)
        self.draft = deepcopy(data)

    def run_check(self, target=None):
        for name, obj in [(self.source, self.draft), (self.root/'manifest.json', self.manifest)]:
            name.write_text(json.dumps(obj), encoding='utf-8')
        self.review.setdefault('draft_sha256', qa.fingerprint(self.source))
        self.file.write_text(json.dumps(self.review), encoding='utf-8')
        return package.compile_package(self.source, target or self.output, audit=self.file)

    def test_detects_omissions_inventions_and_speech_and_preserves_budget(self):
        d = self.draft
        d['facts'][1]['text'] = '产品开场放在桌上'
        d['facts'][2]['text'] = '固定镜头'
        d['facts'].pop()
        d['facts'][-1].update(text='室内光')
        d['facts'].append(dict(d['facts'][1], id='extra', text='又挥了挥手'))
        d['shots'][0]['fact_ids'][-1] = 'extra'
        d['shots'][0]['details'].update(contact_count=0, contacts=[])
        d['lines'][0].update(speaker='母亲', delivery='悄悄说', start=1, visibility={'s1':'画外'})
        d['lines'][0]['performance'][0]['voice'] = '耳语'
        self.review['reference']['setup'] += '细节' * 1040
        result = self.run_check()
        self.assertEqual(result['semantic_review'], 'agent_source_reviewed')
        report = qa.read(self.output / 'audit.json')
        kinds = {x['kind'] for x in report['corrections']}
        self.assertTrue({'omission', 'unsupported', 'timing', 'speaker', 'lip_sync', 'tone',
                         'performance', 'contact_or_entry', 'content'} <= kinds)
        prompt = (self.output/'prompt.md').read_text(encoding='utf-8')
        self.assertTrue(prompt.startswith('严禁出现任何字幕。' * 3))
        self.assertLessEqual(pc.units(prompt), 4000)
        for phrase in ['右手提袋', '向右下摇', '树影落柜上', '指尖叩桌一声', '正常音量', '儿子亲口说']:
            self.assertIn(phrase, prompt)
        for phrase in ['耳语', '悄悄说', '又挥了挥手', '产品开场放在桌上']:
            self.assertNotIn(phrase, prompt)
        self.assertEqual(qa.fingerprint(self.output/'prompt.md'), report['prompts']['zh']['sha256'])
        self.assertEqual(qa.read(self.source), d)
        plan = qa.read(self.output/'plan.json')
        with self.assertRaises(ValueError):
            qa.final_check(plan, prompt.replace('右手提袋', '袋已在桌上'))
        plan['setup'] += '请加字幕'
        with self.assertRaisesRegex(ValueError, 'plan changed'):
            qa.verify_plan(plan)
        with self.assertRaisesRegex(ValueError, 'plan changed'):
            pc.render(plan)

    def test_missing_critical_observation_triggers_focus(self):
        from unittest.mock import patch
        lost = dict(self.draft['facts'][-1], id='lost', status='unknown', critical=True,
                    text='末尾是否敲击')
        self.draft['facts'].append(lost)
        self.draft['shots'][0]['fact_ids'].append('lost')
        with patch('audit_focus.prepare', side_effect=RuntimeError('focus requested')) as focus:
            with self.assertRaisesRegex(RuntimeError, 'focus requested'):
                self.run_check()
            self.assertEqual(len(focus.call_args.args[1]), 1)
        self.assertFalse(self.output.exists())

    def test_unrelated_user_confirmation_cannot_clear_audio_gap(self):
        line = self.review['reference']['lines'][0]
        line['audio_status'] = 'asr_unverified'
        key = 'lines/' + line['id']
        issue = dict(shot_id='s1', start=line['start'], end=line['end'],
                     question='核对原声说话人、台词及音量 ' + line['id'], next_evidence='回听原声', target=key)
        self.review['resolutions'] = {qa.signature(issue): dict(status='confirmed', finding='已核实',
            target=key, locked=qa.fields(self.review['reference'])[key], request_id='r', quote='展示锅外底')}
        with self.assertRaisesRegex(ValueError, 'confirmation does not identify'):
            self.run_check()

    def test_continuity_is_bound_at_audit_time(self):
        self.review['continuity'] = 'continuity.json'
        data = dict(schema_version=2, stable_setup='竖屏工作台', voices={'儿子': '正常音量'})
        (self.root/'continuity.json').write_text(json.dumps(data), encoding='utf8')
        self.run_check()
        raw = (self.output/'plan.json').read_bytes()
        self.assertEqual(qa.loads(raw)['source_audit']['continuity_sha256'], qa.continuity_signature(data))
        data['voices']['儿子'] = '耳语'
        with self.assertRaisesRegex(ValueError, 'verify continuity'):
            segment_plan.segment(raw, 30, data, self.root)

    def test_revision_is_not_deliverable_without_recheck(self):
        from test_revise_plan import module, change, envelope
        self.run_check()
        base = self.output / 'plan.json'
        raw = base.read_bytes()
        old = qa.loads(raw)['shots'][0]['visual']
        patch = self.root / 'patch.json'
        patch.write_text(json.dumps(envelope(raw, [change(before=old, after=old.replace('左窗', '右窗'))])))
        revision = self.root / 'revised'
        module.write_revision(base, patch, revision)
        self.assertFalse((revision / 'prompt.md').exists())
        with self.assertRaisesRegex(ValueError, 'renewed'):
            pc.render(qa.read(revision / 'plan.json'))

    def test_only_matching_media_can_support_contact(self):
        other = self.root / 'other.wav'
        other.write_bytes(b'unrelated')
        ev = self.review['reference']['evidence'][-1]
        ev.update(path=other.name, sha256=qa.fingerprint(other))
        with self.assertRaisesRegex(ValueError, 'unmatched source audio'):
            self.run_check()

    def test_contact_cannot_silently_disappear_from_second_pass(self):
        data = self.review['reference']
        data['facts'].pop()
        data['shots'][0]['fact_ids'].remove('tap')
        data['shots'][0]['details'].update(contact_count=0, contacts=[])
        with self.assertRaisesRegex(ValueError, 'missing events'):
            self.run_check()
        self.review['rechecks'] = {'shots/s1': '邻帧显示未接触', 'facts/tap': '回听确认是画外关门声'}
        self.run_check()

    def test_asset_and_performance_caption_leaks(self):
        d = self.review['reference']
        d['assets'][0]['description'] += '；底部添加中文字幕'
        with self.assertRaisesRegex(ValueError, 'subtitle'):
            self.run_check()
        d['assets'] = deepcopy(self.draft['assets'])
        d['lines'][0]['performance'][0]['action'] += '，叠加红字台词'
        with self.assertRaisesRegex(ValueError, 'subtitle'):
            self.run_check()
        self.assertIsNone(pc.direction_conflict(dict(setup='禁止添加字幕', lines=[dict(text='请配上字幕')])))

    def test_agent_cannot_answer_impact_question_with_setup(self):
        q = dict(shot_id='s1', start=1.9, end=2.1, question='几次敲击？',
                 next_evidence='复听', target='facts/tap')
        self.draft['open_questions'] = [q]
        reply = dict(status='agent', target='setup', finding='不知', locked=self.draft['setup'])
        self.review['resolutions'] = {qa.signature(q): reply}
        with self.assertRaisesRegex(ValueError, 'wrong resolution target'):
            self.run_check()
        reply.update(target='facts/tap', locked=qa.fields(self.draft)['facts/tap'], finding='回听仅一声')
        self.run_check()

    def test_user_directed_performance_cannot_be_overwritten(self):
        self.draft['lines'][0]['performance'][0]['basis'] = 'user_direction'
        with self.assertRaisesRegex(ValueError, 'user-directed'):
            self.run_check()

    def test_unrelated_quote_does_not_authorize_change(self):
        self.review['edits'] = [dict(target='facts/begin', field='text', before='首态：手提包',
                                after='首态：给陌生人展示电池', request_id='r', quote='展示锅外底')]
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            self.run_check()
        self.review['edits'] = []
        self.review['resolutions'] = {'bogus': dict(status='confirmed', request_id='r', quote='展示锅外底',
                                                   target='facts/absent', locked=None)}
        with self.assertRaisesRegex(ValueError, 'confirmed content'):
            self.run_check()

    def test_authorized_override_is_scoped_and_bound(self):
        self.review['edits'] = [dict(target='facts/begin', field='text', before='首态：手提包',
                                after='首态：展示锅外底', request_id='r', quote='展示锅外底')]
        self.run_check()
        self.assertIn('展示锅外底', (self.output/'prompt.md').read_text(encoding='utf-8'))
        self.review['edits'][0]['quote'] = '擅改音色'
        with self.assertRaisesRegex(ValueError, 'instruction'):
            self.run_check(self.root/'forged')

    def test_blind_pass_first_and_source_transcript_after_relisten(self):
        self.source.write_text(json.dumps(self.draft), encoding='utf-8')
        report = package.compile_package(self.source, self.root/'first')
        self.assertEqual(report['status'], 'agent_review')
        self.assertFalse((self.root/'first'/'prompt.md').exists())
        self.assertFalse(qa.read(self.root/'first'/'audit-template.json')['reference'])
        self.draft['authoritative_copy'] = self.draft['lines'][0]['text'] = '看'
        with self.assertRaisesRegex(ValueError, 'locked copy'):
            self.run_check()
        self.draft['copy_origin'] = 'source_transcript'
        self.review.pop('draft_sha256')
        self.review['transcript_recheck'] = '从末尾回听确认问句'
        self.run_check()
        self.assertIn('看，看清了吗？', (self.output/'prompt.md').read_text(encoding='utf-8'))

    def test_drift_and_missing_evidence_stop_delivery(self):
        d = self.review['reference']
        d['setup'] += '。叠加口播字幕'
        with self.assertRaisesRegex(ValueError, 'subtitle'):
            self.run_check()
        d['setup'] = self.draft['setup']
        self.manifest['frames'][0]['time'] = .1
        with self.assertRaisesRegex(ValueError, 'frame'):
            self.run_check()
        self.video.write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'original'):
            self.run_check()
        self.assertFalse(self.output.exists())

    def test_agent_resolves_without_question_and_binding_prevents_regression(self):
        q = dict(shot_id='s1', start=1.9, end=2.1, question='敲几次？', next_evidence='听原声')
        self.draft['open_questions'] = [q]
        self.review['resolutions'] = {qa.signature(q): dict(status='agent', finding='原声只有一次',
                    target='facts/tap', locked=qa.fields(self.review['reference'])['facts/tap'])}
        self.run_check()
        self.assertEqual(qa.read(self.output/'audit.json')['questions'], [])
        self.review['reference']['facts'][-1]['text'] = '叩桌两次'
        with self.assertRaisesRegex(ValueError, 'resolution drift'):
            self.run_check(self.root/'wrong')

    def test_split_and_local_clock_protection(self):
        self.run_check()
        raw = (self.output/'plan.json').read_bytes()
        parts, receipt = segment_plan.segment(raw)
        self.assertTrue(receipt['source_audit']['prompts'])
        parts[0]['shots'][0]['visual'] = parts[0]['shots'][0]['visual'].replace('接触与现场声同步','')
        with self.assertRaisesRegex(ValueError, 'contact lost'):
            qa.verify_split(qa.loads(raw), parts, receipt)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg and ffprobe')
    def test_ask_only_after_real_focus_and_confirm(self):
        subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','testsrc2=s=128x128:r=20:d=4',
                        '-f','lavfi','-i','sine=d=4','-c:v','mpeg4',str(self.video)], check=True)
        self.review['source_sha256'] = self.manifest['source_sha256'] = qa.fingerprint(self.video)
        q = dict(shot_id='s1', start=1.9, end=2.1, question='展示哪面？', next_evidence='邻帧')
        self.draft['open_questions'] = [q]
        first = self.run_check()
        self.assertEqual(first['status'], 'agent_recheck')
        self.assertEqual(first['questions'], [])
        self.assertFalse((self.output/'prompt.md').exists())
        reply = dict(status='ask', finding='被遮挡', focus='checked/focus', options=['内侧', '外底'])
        self.review['resolutions'] = {qa.signature(q): reply}
        ask = self.run_check(self.root/'ask')
        self.assertEqual(ask['status'], 'ask_user')
        for key in ['sheet', 'audio']:
            self.assertTrue(Path(ask['questions'][0][key]).is_file())
        self.review['reference']['facts'][0]['text'] = '首态：展示锅外底'
        reply.update(status='confirmed', request_id='r', quote='展示锅外底',
                     target='facts/begin', locked=qa.fields(self.review['reference'])['facts/begin'])
        self.assertEqual(self.run_check(self.root/'resolved')['status'], 'draft')
        (self.output/'focus/focus-001.jpg').write_bytes(b'tampered')
        reply['status'] = 'ask'
        with self.assertRaisesRegex(ValueError, 'stale focus'):
            self.run_check(self.root/'wrong')
