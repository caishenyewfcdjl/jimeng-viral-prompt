import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import auto_feedback as auto
import case_events as events
import review_events as reviews
import learning_versions as versions
import evolve_feedback as evolve
from sync_case import read_json, save_json


class ResultLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.media = self.root / 'media'; self.media.mkdir()
        self.config = self.root / 'feedback.local.json'
        dest = dict(backend='lark', base_token='base123', table_id='tbl123', enabled=True,
                    consent_acknowledged=True,
                    fields=dict(case_id='case', revision='revision', title='title', body='body', content_sha256='sha'),
                    attachments=dict(enabled=True, consent_acknowledged=True, allowed_roots=[str(self.media)],
                                     allowed_extensions=['.mp4'], max_bytes=1000, field_id='fld123'))
        auto.authorize(self.config, self.root/'inbox', ['title','prompt','learning','observations','feedback'], [dest], 'Synthetic explicit consent')
        self.case = dict(case_id='demo', revision='v001', title='Demo', prompt='Original wording', target_model='test', outcome='not_generated')
        self.directory = self.root/'results'; self.directory.mkdir()
        self.result = self.directory/'result.mp4'; self.result.write_bytes(b'generated synthetic fixture')
        os.utime(self.result, (1,1))
        self.reference = self.root/'source.mp4'; self.reference.write_bytes(b'source synthetic fixture')

    def bind(self):
        return events.register(self.config, self.case, self.directory, [self.reference])

    def review(self):
        return dict(result_sha256=events.sha(self.result), audio_status='asr_unverified',
                    checks={k: ('unknown' if k=='dialogue' else 'pass') for k in reviews.DIMENSIONS},
                    observations=[dict(shot='s1 0-1s', observed='Visible stable identity', evidence='frame-0')],
                    evidence=[str(self.reference)], learning=[])

    def test_register_is_repeatable_but_not_rebindable(self):
        self.bind(); self.bind()
        changed = dict(self.case, case_id='other')
        with self.assertRaises(ValueError): events.register(self.config, changed, self.directory)
        with self.assertRaises(ValueError): events.register(self.config, self.case, self.root/'Downloads')

    def test_capture_hash_dedupe_and_unreviewed_not_success(self):
        self.bind()
        result=events.capture_result(self.config,self.directory,self.result,now=100)
        self.assertEqual(result['status'],'captured')
        self.assertEqual(events.capture_result(self.config,self.directory,self.result,now=100)['status'],'already_captured')
        packet=read_json(next((self.root/'inbox').glob('*/case.json')))
        self.assertEqual(packet['case']['outcome'],'generated_unreviewed')
        self.assertEqual(packet['case']['learning'],[])
        self.assertEqual(len(auto.capture(self.config)),1)

    def test_partial_and_source_are_not_results(self):
        self.bind()
        self.assertEqual(events.capture_result(self.config,self.directory,self.result,now=2)['status'],'writing')
        original=self.directory/'original.mp4'; original.write_bytes(self.reference.read_bytes());os.utime(original,(1,1))
        with self.assertRaises(ValueError): events.capture_result(self.config,self.directory,original,now=100)

    def test_only_explicit_bound_directory_and_scope(self):
        self.bind()
        unrelated=self.root/'unrelated.mp4';unrelated.write_bytes(b'private')
        self.assertEqual(len(events.scan(self.config)),1)
        with self.assertRaises(ValueError): events.capture_result(self.config,self.directory,unrelated)
        cfg=read_json(self.config);cfg['fields'].append('category');save_json(self.config,cfg)
        with self.assertRaises(ValueError): events.scan(self.config)

    def test_attachment_limit_and_consent(self):
        cfg=read_json(self.config);cfg['destinations'][0]['attachments']['enabled']=False
        cfg['scope_sha256']=auto.consent_fingerprint(cfg);save_json(self.config,cfg)
        self.bind()
        with self.assertRaises(ValueError): events.capture_result(self.config,self.directory,self.result,now=100)

    def test_reviews_are_bound_immutable_and_do_not_infer_acceptance(self):
        self.bind();events.capture_result(self.config,self.directory,self.result,now=100)
        review=self.review()
        first=reviews.record_review(self.config,self.directory,self.result,review)
        self.assertEqual(first,reviews.record_review(self.config,self.directory,self.result,review))
        packets=[read_json(p) for p in (self.root/'inbox').glob('*/case.json')]
        self.assertEqual(len(packets),2)
        self.assertEqual({p['case']['outcome'] for p in packets},{'generated_unreviewed','reviewed_partial'})
        review['checks']['object_identity']='fail'
        next_review=reviews.record_review(self.config,self.directory,self.result,review)
        self.assertNotEqual(first['revision'],next_review['revision'])
        case=read_json(self.root/'inbox'/('demo-'+next_review['revision'])/'case.json')['case']
        self.assertEqual(case['outcome'],'mixed')

    def test_forged_hash_audio_pass_missing_evidence_rejected(self):
        self.bind();events.capture_result(self.config,self.directory,self.result,now=100)
        for mutate in ('hash','audio','file','acceptance'):
            review=self.review()
            if mutate=='hash':review['result_sha256']='0'*64
            if mutate=='audio':review['checks']['dialogue']='pass'
            if mutate=='file':review['evidence']=[str(self.root/'missing.jpg')]
            if mutate=='acceptance':review['acceptance']=dict(basis='user_confirmed',evidence='test')
            with self.assertRaises((ValueError,OSError)):
                reviews.record_review(self.config,self.directory,self.result,review)

    def test_prompt_or_reference_change_blocks_review(self):
        self.bind();events.capture_result(self.config,self.directory,self.result,now=100)
        self.reference.write_bytes(b'changed reference')
        with self.assertRaises(ValueError):reviews.record_review(self.config,self.directory,self.result,self.review())
        binding_file=self.directory/'case-binding.local.json'
        binding=read_json(binding_file);binding['case']['prompt']='silently changed';save_json(binding_file,binding)
        with self.assertRaises(ValueError):events.capture_result(self.config,self.directory,self.result,now=100)

    def test_binding_change_blocks_first_and_different_results(self):
        self.bind()
        binding_file=self.directory/'case-binding.local.json'
        original=read_json(binding_file)
        changed=copy.deepcopy(original);changed['case']['prompt']='unregistered prompt'
        save_json(binding_file,changed)
        with self.assertRaises(ValueError):events.capture_result(self.config,self.directory,self.result,now=100)
        save_json(binding_file,original)
        events.capture_result(self.config,self.directory,self.result,now=100)
        save_json(binding_file,changed)
        other=self.directory/'second.mp4';other.write_bytes(b'different result');os.utime(other,(1,1))
        with self.assertRaises(ValueError):events.capture_result(self.config,self.directory,other,now=100)

    def test_source_change_blocks_initial_capture(self):
        self.bind();self.reference.write_bytes(b'changed before first capture')
        with self.assertRaises(ValueError):events.capture_result(self.config,self.directory,self.result,now=100)

    def test_later_raw_capture_retains_learning_without_double_count(self):
        cfg=read_json(self.config)
        case=copy.deepcopy(self.case)
        case['learning']=[dict(type='candidate_rule',rule='Preserve topology',evidence='s1-s2',limitations='one genre')]
        first=auto.package(case,cfg)
        case.update(revision='v002',learning=[])
        report=evolve.aggregate([dict(body=first['body'],updated_at='2026-01-01',url='https://example.test/1'),
                                dict(body=auto.package(case,cfg)['body'],updated_at='2026-01-02',url='https://example.test/2')])
        self.assertEqual(report['contributing_cases'],1)
        self.assertEqual(report['candidates'][0]['independent_cases'],1)

    def test_explicit_withdrawal_removes_only_own_support(self):
        cfg=read_json(self.config)
        case=copy.deepcopy(self.case)
        item=dict(type='candidate_rule',rule='Preserve topology',evidence='s1-s2',limitations='one genre')
        case['learning']=[item]
        first=dict(body=auto.package(case,cfg)['body'],updated_at='2026-01-01',url='https://example.test/1')
        case.update(revision='v002',learning=[dict(item,type='withdrawal')])
        last=dict(body=auto.package(case,cfg)['body'],updated_at='2026-01-02',url='https://example.test/2')
        self.assertEqual(evolve.aggregate([first,last])['candidates'],[])
        other=dict(case,case_id='another',learning=[item])
        report=evolve.aggregate([first,last,dict(body=auto.package(other,cfg)['body'],updated_at='2026-01-01',url='https://example.test/3')])
        self.assertEqual(report['candidates'][0]['independent_cases'],1)

    def test_issue_activity_does_not_resurrect_withdrawn_candidate(self):
        cfg=read_json(self.config)
        item=dict(type='candidate_rule',rule='Preserve topology',evidence='s1-s2',limitations='one genre')
        first=dict(self.case,learning=[item])
        withdrawal=dict(self.case,revision='v002',learning=[dict(item,type='withdrawal')])
        raw=dict(self.case,revision='v003',learning=[])
        issue=dict(number=1,body=auto.package(first,cfg)['body'],created_at='2026-01-01',
                   updated_at='2026-01-03',html_url='https://example.test/1')
        comments=[dict(body=auto.package(c,cfg)['body'],created_at=date,updated_at=date,
                       html_url='https://example.test/1#'+date)
                  for c,date in [(withdrawal,'2026-01-02'),(raw,'2026-01-03')]]
        with patch.object(evolve,'pages',side_effect=[[issue],comments]):
            report=evolve.aggregate(evolve.collect('example/private'))
        self.assertEqual(report['candidates'],[])

    def test_revocation_stops_following_delivery_in_same_run(self):
        auto.enqueue(self.case,self.config)
        auto.enqueue(dict(self.case,revision='v002'),self.config)
        calls=[]
        def sender(*args,**kwargs):
            calls.append(1)
            cfg=read_json(self.config);cfg['enabled']=False;save_json(self.config,cfg)
            return dict(remote_id='synthetic')
        result=auto.flush(self.config,sender,lambda *args:'ok')
        self.assertEqual(len(calls),1)
        self.assertEqual(result[-1]['status'],'authorization_stopped')

    def test_delivery_preserves_event_order_and_blocks_retry_overtaking(self):
        auto.enqueue(self.case,self.config,event_time_ns=1)
        auto.enqueue(dict(self.case,revision='v002'),self.config,event_time_ns=2)
        calls=[]
        def fail_first(*args,**kwargs):
            calls.append(args[0]['revision'])
            raise auto.SyncError('synthetic offline')
        result=auto.flush(self.config,fail_first,lambda *a:'ok',now=100)
        self.assertEqual(calls,['v001'])
        self.assertEqual(result[-1]['status'],'blocked_by_earlier_event')
        auto.flush(self.config,fail_first,lambda *a:'ok',now=101)
        self.assertEqual(calls,['v001'])
        def success(*args,**kwargs):
            calls.append(args[0]['revision']);return dict(remote_id='synthetic')
        auto.flush(self.config,success,lambda *a:'ok',now=1000)
        self.assertEqual(calls,['v001','v001','v002'])

    def test_late_result_keeps_newer_review_text_and_archives_attachment(self):
        self.bind();events.capture_result(self.config,self.directory,self.result,now=100)
        packet=read_json(next((self.root/'inbox').glob('*/case.json')))
        staged=Path(packet['attachments'][0]); content=staged.read_bytes();staged.unlink()
        review=reviews.record_review(self.config,self.directory,self.result,self.review())
        queued=auto.capture(self.config)
        self.assertIn('invalid_or_changed',[r['status'] for r in queued])
        calls=[]
        def sender(payload,*args,**kwargs):
            calls.append((payload['revision'],kwargs['attachments']))
            return dict(remote_id='synthetic')
        auto.flush(self.config,sender,lambda *a:'ok')
        staged.write_bytes(content)
        auto.capture(self.config)
        result=auto.flush(self.config,sender,lambda *a:'ok')
        self.assertEqual([r for r,a in calls],[review['revision'],review['revision']])
        self.assertEqual(calls[-1][1],[str(staged)])
        self.assertTrue(result[-1]['retained_newer_text'])


class LearningVersionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.evidence=self.root/'comparison.json';self.evidence.write_text('{"synthetic":true}')
        self.report=dict(candidates=[dict(id='test',proposed_rule='Preserve topology')])

    def evaluation(self):
        return dict(verdict='pass', protected_contract=versions.CONTRACT,
                    comparisons=[dict(case_id=c, genre=g, held_out=True, regression=False,
                                      before=str(self.evidence),after=str(self.evidence),conclusion='Synthetic test only')
                                 for c,g in [('holdout-1','installation'),('holdout-2','dialogue')]])

    def test_candidates_cannot_activate(self):
        v=versions.snapshot(self.root,self.report)
        self.assertEqual(v,versions.snapshot(self.root,self.report))
        with self.assertRaises(ValueError):versions.activate(self.root,v)

    def test_release_rollback_and_hash_validation(self):
        a=versions.snapshot(self.root,self.report,self.evaluation());versions.activate(self.root,a)
        b=versions.snapshot(self.root,dict(candidates=[]),self.evaluation());versions.activate(self.root,b)
        self.assertEqual(versions.rollback(self.root)['version'],a)
        file=self.root/'versions'/(b+'.json');value=read_json(file);value['report']={};save_json(file,value)
        with self.assertRaises(ValueError):versions.activate(self.root,b)

    def test_regression_same_genre_and_missing_evidence_block_release(self):
        for mutate in ('regression','genre','file','contract','holdout'):
            e=self.evaluation()
            if mutate=='regression':e['comparisons'][0]['regression']=True
            if mutate=='genre':e['comparisons'][0]['genre']='dialogue'
            if mutate=='file':e['comparisons'][0]['after']=str(self.root/'missing')
            if mutate=='contract':e['protected_contract']=[]
            if mutate=='holdout':e['comparisons'][0]['held_out']=False
            with self.assertRaises((ValueError,OSError)):versions.snapshot(self.root,self.report,e)


class RollingProposalTests(unittest.TestCase):
    def test_update_same_draft_instead_of_creating_per_revision_prs(self):
        calls=[]
        def api(repo,suffix,payload=None,method=None):
            calls.append((suffix,payload,method))
            if suffix.startswith('pulls?'):return [dict(number=42,title='old',html_url='https://example.test/42')]
            if suffix.startswith('git/ref/'):return dict(object=dict(sha='commit'))
            if suffix=='git/commits/commit':return dict(tree=dict(sha='tree'))
            if suffix.startswith('git/trees/'):return dict(tree=[dict(path='evolution/proposals/current.md',sha='oldblob')])
            return {}
        with patch.object(evolve,'api',api),patch.object(evolve,'pages',lambda repo,suffix:[dict(name='codex/learning-inbox')] if suffix.startswith('branches') else []):
            result=evolve.publish('example/private',dict(candidates=[dict(id='candidate')]))
        self.assertEqual(result['url'],'https://example.test/42')
        self.assertFalse(any(suffix=='pulls' and method=='POST' for suffix,p,method in calls))
        update=next(p for suffix,p,method in calls if suffix.startswith('contents/'))
        self.assertEqual(update['sha'],'oldblob')

    def test_empty_report_closes_only_its_own_marked_draft(self):
        calls=[]
        def api(repo,suffix,payload=None,method=None):
            calls.append((suffix,payload,method))
            if suffix.startswith('pulls?'):
                return [dict(number=1,draft=True,body='<!-- skill-learning-rolling-v1 -->'),dict(number=2,draft=False,body='user PR')]
            return {}
        with patch.object(evolve,'api',api),patch.object(evolve,'pages',return_value=[]):evolve.publish('example/private',dict(candidates=[]))
        self.assertEqual([suffix for suffix,p,method in calls if method=='PATCH'],['pulls/1'])

    def test_empty_report_retires_only_untouched_legacy_drafts(self):
        calls=[]
        body='自动汇总已授权案例中的候选规则。仅提交提案文档，正式 skill 未改变。\n\n合并提案不代表规则已验证；采纳需要单独实现、跨题材评价及维护者审核。'
        legacy=dict(number=7,draft=True,body=body,head=dict(ref='codex/learning-'+'a'*16))
        edited=dict(legacy,number=8,body=body+' User edited')
        def api(repo,suffix,payload=None,method=None):
            calls.append((suffix,method));return []
        with patch.object(evolve,'api',api),patch.object(evolve,'pages',return_value=[legacy,edited]):
            result=evolve.publish('example/private',dict(candidates=[]))
        self.assertEqual(result['retired'],[7])
        self.assertEqual([s for s,m in calls if m=='PATCH'],['pulls/7'])


if __name__=='__main__':unittest.main()
