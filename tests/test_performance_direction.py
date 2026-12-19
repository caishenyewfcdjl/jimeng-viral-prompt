"""Behavioral checks for linked speech/acting; no generated-video quality claim."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import model_export
import prompt_contract
import reverse_package
import revise_plan
import segment_plan


def beat(sid, start, end, *, visible=True):
    result = dict(shot_id=sid, start=start, end=end, meaning='向对方确认工具是否可用。',
                  emotion='试探中带一点得意，等待回应。', voice='轻重音落在总可以，句尾上扬。',
                  action='把同一工具略举高，停住等待回答。', focus='看向面前的师傅。',
                  basis='text_reconstruction')
    if visible:
        result['expression'] = '轻挑眉、略抬下巴。'
    return result


def sample():
    question = beat('wide', .2, 2.2)
    question.update(emphasis=['总可以'], listener='师傅先看工具，听完再回答。')
    answer_in = beat('wide', 3.5, 4)
    answer_in.update(meaning='让顾客先观察正确接触位置。', emotion='平静提醒。',
                     voice='自然接话，不训斥。', action='指向工具端部。', focus='注视工具端部。',
                     expression='神情专注。')
    answer_out = beat('detail', 4, 6.2, visible=False)
    answer_out.update(meaning='解释先对准再下压的操作次序。', emotion='耐心清楚。',
                      voice='依次说明，句尾自然落下。', action='操作手对准接口，随后轻压工具。',
                      focus='工具端部和接口的接触处。', emphasis=['对准', '下压'])
    response = beat('reaction', 9, 11)
    response.update(meaning='表示理解刚才的操作。', emotion='从疑惑转为明白，克制。',
                    voice='轻声肯定，不喊叫。', action='自然点头一次。', focus='看向师傅。',
                    expression='眉头舒展。', sync=[dict(time=9.4, word='明白', action='点头开始。')])
    return dict(performance_contract=1, duration=12, setup='工具操作教学，两人对话。',
                authoritative_copy='这总可以了吧？先对准这个口子，再往下压。明白了。',
                shots=[dict(id='wide', start=0, end=4, visual='顾客举工具问师傅，师傅随后指向工具端部。', camera='固定双人中景。'),
                       dict(id='detail', start=4, end=8, visual='同一工具端部先对准接口，操作手随后轻压。', camera='硬切操作近特写。'),
                       dict(id='reaction', start=8, end=12, visual='顾客看向师傅，自然点头。', camera='硬切人物中景。')],
                lines=[dict(id='ask', start=.2, end=2.2, speaker='顾客', text='这总可以了吧？',
                            delivery='试探询问，末尾上扬。', audio_status='unavailable', visibility={'wide': '画内'},
                            performance=[question]),
                       dict(id='explain', start=3.5, end=6.2, speaker='师傅', text='先对准这个口子，再往下压。',
                            delivery='耐心说明步骤，跨镜继续。', audio_status='unavailable',
                            visibility={'wide': '画内', 'detail': '画外'}, performance=[answer_in, answer_out]),
                       dict(id='understood', start=9, end=11, speaker='顾客', text='明白了。',
                            delivery='自然肯定。', audio_status='unavailable', visibility={'reaction': '画内'},
                            performance=[response])])


def encoded(plan):
    return json.dumps(plan, ensure_ascii=False).encode('utf-8')


def dialogue():
    plan = sample()
    for line in plan['lines']:
        line['audio_status'] = 'audio_verified'
        for item in line['performance']:
            item.update(volume='normal', motion='sync' if item.get('sync') else 'independent',
                        basis='source_reviewed')
    plan['shots'][0]['visual'] = '顾客双手停在桌面，师傅指向工具端部。'
    plan['lines'][2]['performance'][0]['volume'] = 'soft'
    plan['lines'][0]['performance'][0].update(motion='hold', action='手停在桌面。')
    return plan


class DialogueFidelityTest(unittest.TestCase):
    def test_conversation_stays_voiced_without_extra_gestures(self):
        plan = dialogue()
        answer = plan['lines'][1]['performance'][1]
        answer.update(motion='ongoing', action='继续按压。')
        for text in (prompt_contract.render(plan), model_export.audio_text(plan),
                     model_export.render_target(plan, 'kling')):
            self.assertIn('正常交谈音量', text)
            self.assertIn('保持现有姿态', text)
            self.assertIn('动作按自身节奏继续', text)
            self.assertNotIn('讲手时指手', text)
        for key, value in [('voice', '说悄悄话'), ('emotion', '贴耳低语'), ('action', '抬手指向对方'),
                           ('motion', 'sync'), ('volume', None)]:
            bad = copy.deepcopy(plan)
            bad['lines'][0]['performance'][0][key] = value
            with self.assertRaises(ValueError):
                prompt_contract.render(bad)

    def test_volume_per_speaker_and_unverified_fallback(self):
        plan = dialogue()
        line = plan['lines'][0]
        line['delivery'] = '压低声音说悄悄话。'
        with self.assertRaisesRegex(ValueError, 'delivery conflicts'):
            prompt_contract.render(plan)
        item = line['performance'][0]
        item.update(volume='whisper', voice='耳语，尾音上扬。')
        text = prompt_contract.render(plan)
        self.assertEqual(text.count('气声近讲'), 1)
        self.assertIn('正常交谈音量', text)
        line['audio_status'] = 'subtitle_only'
        with self.assertRaisesRegex(ValueError, 'verify original audio'):
            prompt_contract.render(plan)
        item.update(volume='unknown', voice='句末上扬，不要耳语。')
        line['delivery'] = '自然询问。'
        self.assertIn('自然交谈音量', prompt_contract.render(plan))
        self.assertTrue(any('verify voice' in w for w in prompt_contract.check(plan)[1]))

    def test_no_duplicate_or_reversed_word_cues(self):
        for words in [('明', '明'), ('白', '明'), ('明', '白')]:
            plan = dialogue()
            item = plan['lines'][-1]['performance'][0]
            item['sync'] = [dict(time=9.2+i*.4, word=w, action='点头一次') for i,w in enumerate(words)]
            self.assertEqual(bool(prompt_contract.check(plan)[0]), words != ('明', '白'))


class PerformanceDirectionTest(unittest.TestCase):
    def test_linked_delivery_places_every_beat_with_its_actual_shot_and_says_each_line_once(self):
        plan = sample()
        before = copy.deepcopy(plan)
        text = prompt_contract.render(plan)
        self.assertEqual(plan, before)
        self.assertEqual(prompt_contract.check_delivery(plan, text)[0], [])
        for line in plan['lines']:
            self.assertEqual(text.count('“' + line['text'] + '”'), 1)
            for item in line['performance']:
                heading = f"【{item['start'] if not float(item['start']).is_integer() else int(item['start'])}—"
                self.assertIn(heading, text)
                shot_index = next(i for i, s in enumerate(plan['shots']) if s['id'] == item['shot_id'])
                left = text.index(plan['shots'][shot_index]['visual'])
                right = text.index(plan['shots'][shot_index + 1]['visual']) if shot_index + 1 < len(plan['shots']) else len(text)
                self.assertIn(item['action'], text[left:right])
        self.assertIn('接续台词explain', text)
        self.assertNotIn('对白时间轴。', text)
        self.assertTrue(any('not directly verified' in w for w in prompt_contract.check(plan)[1]))

    def test_every_new_speech_line_needs_meaning_voice_and_matching_screen_performance(self):
        original = sample()
        for field in prompt_contract.PERFORMANCE_FIELDS + ('expression', 'basis'):
            with self.subTest(field=field):
                plan = copy.deepcopy(original)
                del plan['lines'][0]['performance'][0][field]
                self.assertTrue(prompt_contract.check(plan)[0])
        for value in ([], None, {}, [None]):
            plan = copy.deepcopy(original)
            plan['lines'][0]['performance'] = value
            self.assertTrue(prompt_contract.check(plan)[0])
        # Voiceover remains operational and never requires an offscreen facial expression.
        self.assertNotIn('expression', original['lines'][1]['performance'][1])
        self.assertEqual(prompt_contract.check(original)[0], [])

    def test_missing_wrong_or_overlapping_time_and_shot_binding_is_rejected(self):
        for updates in ({'shot_id': 'missing'}, {'shot_id': 'detail'}, {'start': .1}, {'start': .3},
                        {'end': 2.1}, {'end': 4.1}, {'start': float('nan')}, {'end': True}):
            with self.subTest(updates=updates):
                plan = sample()
                plan['lines'][0]['performance'][0].update(updates)
                self.assertTrue(prompt_contract.check(plan)[0])
        for start in (3.9, 4.1):
            plan = sample()
            plan['lines'][1]['performance'][1]['start'] = start
            self.assertTrue(prompt_contract.check(plan)[0])
        plan = sample()
        plan['lines'][1]['performance'].pop()
        self.assertTrue(prompt_contract.check(plan)[0])

    def test_emphasis_and_sync_cannot_add_words_or_events_outside_the_bound_beat(self):
        for value in (['免费'], '', [''], [None]):
            plan = sample()
            plan['lines'][0]['performance'][0]['emphasis'] = value
            self.assertTrue(prompt_contract.check(plan)[0])
        for updates in ({'word': '买它'}, {'time': 8.9}, {'time': 11}, {'time': True}, {'action': ''}):
            plan = sample()
            plan['lines'][2]['performance'][0]['sync'][0].update(updates)
            self.assertTrue(prompt_contract.check(plan)[0])

    def test_three_sync_events_use_one_literal_line_without_rewriting_the_copy(self):
        plan = sample()
        line = plan['lines'][0]
        line['text'] = '好！好！好！'
        item = line['performance'][0]
        item.pop('emphasis')
        item['sync'] = [dict(time=t, word='好', action='对应一次点头。') for t in (.5, 1, 1.5)]
        plan['authoritative_copy'] = ''.join(l['text'] for l in plan['lines'])
        text = prompt_contract.render(plan)
        self.assertEqual(text.count('“好！好！好！”'), 1)
        self.assertEqual(text.count('对应一次点头。'), 3)
        item['sync'].reverse()
        self.assertTrue(prompt_contract.check(plan)[0])

    def test_version_missing_or_boolean_never_silently_drops_acting_and_legacy_is_retained(self):
        plan = sample()
        del plan['performance_contract']
        self.assertTrue(prompt_contract.check(plan)[0])
        for value in (True, '1', 2):
            plan['performance_contract'] = value
            self.assertTrue(prompt_contract.check(plan)[0])
        del plan['performance_contract']
        for line in plan['lines']:
            del line['performance']
        self.assertEqual(prompt_contract.check(plan)[0], [])
        self.assertIn('对白时间轴。', prompt_contract.render(plan))

    def test_silent_material_does_not_get_invented_emotions_or_speech(self):
        plan = sample()
        plan.update(lines=[], authoritative_copy='')
        text = prompt_contract.render(plan)
        self.assertNotIn('对白', text.replace(prompt_contract.NO_TEXT, '').split('【默认禁止项】')[0])
        self.assertNotIn('情绪变化：', text)

    def test_all_six_exports_and_audio_handoff_keep_acting_and_literal_dialogue(self):
        plan = sample()
        for target in model_export.TARGETS:
            converted, _, _ = model_export.adapt(plan, target, reference_mode='text_only')
            self.assertEqual(converted, plan)
            text = model_export.render_target(converted, target)
            for line in plan['lines']:
                self.assertEqual(text.count('“' + line['text'] + '”'), 1)
                for item in line['performance']:
                    self.assertIn(item['action'], text)
                    self.assertIn(item['voice'], text)
            silent = model_export.render_target(converted, target, sound_handoff=True)
            self.assertNotIn('“', silent)
            for line in plan['lines']:
                for item in line['performance']:
                    self.assertIn(item['action'], silent)
                    self.assertIn(item['voice'], model_export.audio_text(plan))

    def test_performance_fields_cannot_bypass_asset_and_video_dependency_checks(self):
        for field in prompt_contract.PERFORMANCE_FIELDS + ('expression', 'listener'):
            plan = sample()
            plan['lines'][0]['performance'][0][field] = '看@视频1。'
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'undeclared'):
                model_export.adapt(plan, 'sora', reference_mode='text_only')
        plan = sample()
        plan['lines'][2]['performance'][0]['sync'][0]['action'] = '照参考视频动作。'
        with self.assertRaisesRegex(ValueError, 'unprovided'):
            model_export.adapt(plan, 'wan', reference_mode='text_only')

    def test_segment_retains_contract_and_rebases_every_acting_and_sync_time(self):
        plan = sample()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proof = root / 'frame.bin'
            proof.write_bytes(b'synthetic handoff proof; not a real frame')
            refs = [dict(file=proof.name, sha256=hashlib.sha256(proof.read_bytes()).hexdigest())]
            raw = encoded(plan)
            continuity = dict(base_sha256=hashlib.sha256(raw).hexdigest(), entities={'person': '同一顾客。'},
                              entity_evidence=refs, boundaries=[dict(time=8, outgoing={'person': '看师傅。'},
                                                                    incoming={'person': '看师傅。'}, evidence=refs)])
            parts, receipt = segment_plan.segment(raw, 8, continuity, root)
            self.assertEqual(receipt['selected_cuts'], [8])
            self.assertEqual(parts[1]['performance_contract'], 1)
            item = parts[1]['lines'][0]['performance'][0]
            self.assertEqual((item['start'], item['end']), (1, 3))
            self.assertAlmostEqual(item['sync'][0]['time'], 1.4)
            self.assertEqual(prompt_contract.check(parts[1])[0], [])
            self.assertEqual(plan, sample())

    def test_evidence_compiler_preserves_contract_and_requires_actual_english_descriptions(self):
        plan = sample()
        data = copy.deepcopy(plan)
        data['facts'] = []
        for shot in data['shots']:
            shot['fact_ids'] = [shot['id'] + '_visual', shot['id'] + '_camera']
            for field in ('visual', 'camera'):
                data['facts'].append(dict(id=shot['id'] + '_' + field, status='user_requested',
                                          role='camera' if field == 'camera' else 'performance',
                                          text=shot[field], text_en='Explicit translated description.',
                                          start=shot['start'], end=shot['end']))
        compiled = reverse_package.build_plan(data)
        self.assertEqual(compiled['lines'], plan['lines'])
        self.assertEqual(compiled['performance_contract'], 1)
        self.assertEqual(prompt_contract.check(compiled)[0], [])
        data['setup_en'] = 'A tool tutorial.'
        for line in data['lines']:
            line.update(speaker_en='Actor', delivery_en='Natural speech.')
        with self.assertRaises(KeyError):
            reverse_package.build_plan(data, english=True)
        for line in data['lines']:
            line['performance_en'] = copy.deepcopy(line['performance'])
            for item in line['performance_en']:
                for field in prompt_contract.PERFORMANCE_FIELDS + ('expression', 'listener'):
                    if field in item:
                        item[field] = 'Explicit translated ' + field + '.'
                for point in item.get('sync', []):
                    point['action'] = 'Start the nod.'
        translated = reverse_package.build_plan(data, english=True)
        self.assertEqual(prompt_contract.check(translated)[0], [])
        self.assertEqual([l['text'] for l in translated['lines']], [l['text'] for l in plan['lines']])
        data['lines'][0]['performance_en'][0]['start'] += .1
        with self.assertRaisesRegex(ValueError, 'cannot change beat timing'):
            reverse_package.build_plan(data, english=True)

    def test_local_revision_preserves_undeclared_performance_and_checks_delivery_tampering(self):
        plan = sample()
        raw = encoded(plan)
        before = plan['lines'][0]['performance'][0]['voice']
        patch = dict(base_sha256=hashlib.sha256(raw).hexdigest(), changes=[dict(
            kind='user_edit', path=['lines', 0, 'performance', 0, 'voice'], before=before,
            after='克制地试探，句尾仍上扬。', reason='仅调整指定表演语气。', request_quote='语气再克制一点。')])
        result, receipt = revise_plan.revise(raw, patch)
        restored = copy.deepcopy(result)
        restored['lines'][0]['performance'][0]['voice'] = before
        self.assertEqual(restored, plan)
        self.assertEqual(receipt['semantic_review'], 'unreviewed')
        text = prompt_contract.render(result)
        self.assertTrue(prompt_contract.check_delivery(result, text.replace(patch['changes'][0]['after'], '大声怒吼。'))[0])

    def test_cli_rejects_missing_performance_before_creating_an_output_file(self):
        plan = sample()
        del plan['lines'][1]['performance']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / 'plan.json', root / 'prompt.md'
            source.write_bytes(encoded(plan))
            run = subprocess.run([sys.executable, prompt_contract.__file__, 'render', str(source), str(target)], capture_output=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
