"""Local simulated adapters only. Scores below are fixtures, never model-quality evidence."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import bounded_iteration as bounded


ADAPTER = r'''
import hashlib,json,shutil,sys,time
from pathlib import Path
stage,mode,request,response=sys.argv[1:]
q=json.loads(Path(request).read_text(encoding='utf-8'))
root=Path(response).parent
if mode=='timeout':time.sleep(2)
if mode=='huge':(root/'huge.bin').write_bytes(b'x'*100000)
if mode=='fail':
 print('sk-do-not-record-this-secret-value',file=sys.stderr)
 raise SystemExit(3)
if mode=='unknown':
 Path(response).write_text(json.dumps({'status':'unknown'}));raise SystemExit()
out={'status':'complete','actual_cost':q['cost_upper_bound']}
if mode=='missing-cost':out.pop('actual_cost')
if mode=='overcost':out['actual_cost']='99'
if stage=='generator':
 file=root/'candidate.mp4';shutil.copyfile(q['reference']['path'],file)
 out['artifact']='../escape.mp4' if mode=='escape' else file.name
elif stage=='evaluator':
 score=.2 if mode=='plateau' else min(.9,.2+.3*(q['round']-1))
 file=root/'proof.json';file.write_text(json.dumps({'simulation':True,'candidate':q['candidate']['sha256'],'reference':q['reference']['sha256'],'score':score}))
 evidence=[{'path':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}]
 out.update(candidate_sha256=q['candidate']['sha256'],reference_sha256=q['reference']['sha256'],
  dimensions={k:{'score':score,'evidence':[] if mode=='no-evidence' else evidence} for k in q['weights']})
 if mode=='wrong-binding':out['candidate_sha256']='0'*64
elif stage=='rewriter':
 plan=json.loads(Path(q['plan']['path']).read_text(encoding='utf-8'))
 before=plan['shots'][0]['visual'];after=before+' 手部位置更明确。'
 if mode=='break-anchor':after=before.replace('锅口朝上','锅底朝上')
 if mode=='change-role':after=before.replace('母亲','父亲')
 change={'kind':'feedback','path':['shots',0,'visual'],'before':before,'after':after,'reason':'local simulation only','feedback_quote':'手部位置不明确'}
 if mode=='change-copy':change.update(path=['lines',0,'text'],before=plan['lines'][0]['text'],after='改写文案')
 if mode=='needs-input':out.update(status='needs_input',reason='structural_controls')
 else:out['patch']={'base_sha256':q['plan']['sha256'],'changes':[change]}
Path(response).write_text(json.dumps(out,ensure_ascii=False),encoding='utf-8')
'''


def fixture(root):
    reference, plan, adapter = root / 'reference.mp4', root / 'plan.json', root / 'adapter.py'
    reference.write_bytes(b'LOCAL SIMULATION: not a generated or validated video')
    adapter.write_text(ADAPTER, encoding='utf-8')
    value = dict(duration=2, setup='竖屏，家庭厨房。', authoritative_copy='除皱多少钱？',
                 shots=[dict(id='s1', start=0, end=2, visual='母亲站左侧，锅口朝上。', camera='平视固定中景。')],
                 lines=[dict(id='l1', start=0, end=1.8, speaker='母亲', text='除皱多少钱？',
                             delivery='疑问上扬', audio_status='asr_unverified', visibility={'s1': '画内'})])
    plan.write_bytes(bounded.canonical(value))
    config = dict(schema_version=1, experiment_id='local-simulation',
                  reference=dict(path=str(reference), sha256=bounded.sha(reference)),
                  plan=dict(path=str(plan), sha256=bounded.sha(plan)),
                  model=dict(name='SIMULATED', version='fixture-v1', config={}, supports_seed=False),
                  evaluation=dict(weights={'motion': 2, 'camera': 1}, target=.99),
                  limits=dict(max_rounds=3, candidates_per_round=1, max_candidates=3,
                              max_cost='2.0', currency='CNY', max_seconds=30,
                              plateau=dict(patience=1, min_improvement=.01)),
                  allowed_changes=[['shots', 0, 'visual']],
                  protected_anchors=[dict(path=['shots', 0, 'visual'], text='锅口朝上')],
                  adapters={s: dict(argv=[sys.executable, str(adapter), s, 'improve', '{request}', '{response}'],
                                    files={str(Path(sys.executable).resolve()): bounded.sha(sys.executable),
                                           str(adapter.resolve()): bounded.sha(adapter)},
                                    timeout_seconds=5, cost_upper_bound='0.1') for s in bounded.STAGES})
    return config, value


def authorize(config):
    config['authorization'] = dict(execute=True, request_quote='仅授权本地模拟适配器与本实验预算。',
                                   scope=bounded.authorization_scope(config))


class BoundedIterationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config, self.plan = fixture(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def config_file(self, authorized=True):
        if authorized:
            authorize(self.config)
        target = self.root / 'config.json'
        target.write_bytes(bounded.canonical(self.config))
        return target

    def mode(self, stage, mode):
        self.config['adapters'][stage]['argv'][3] = mode

    def execute(self):
        return bounded.run(self.config_file(), self.root / 'experiment', execute=True)

    def remove_experiment(self):
        target = (self.root / 'experiment').resolve()
        self.assertEqual(target.parent, self.root.resolve())
        shutil.rmtree(target)

    def test_default_preview_never_invokes_process_or_claims_semantic_pass(self):
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('must not execute')):
            report = bounded.run(self.config_file(authorized=False), self.root / 'preview')
        self.assertEqual(report['status'], 'preview')
        self.assertEqual(report['calls'], [])
        self.assertEqual(report['reserved_cost_upper_bound'], '0')
        self.assertEqual(report['semantic_review'], 'unreviewed')
        self.assertFalse(report['global_rules_activated'])

    def test_execute_needs_exact_scope_and_preserves_no_output_on_rejection(self):
        config = self.config_file(authorized=False)
        with self.assertRaises(ValueError):
            bounded.run(config, self.root / 'experiment', execute=True)
        self.assertFalse((self.root / 'experiment').exists())
        authorize(self.config)
        self.config['model']['version'] = 'changed'
        config.write_bytes(bounded.canonical(self.config))
        with self.assertRaises(ValueError):
            bounded.run(config, self.root / 'experiment', execute=True)

    def test_bounded_three_rounds_keep_all_candidates_evidence_best_and_literal_copy(self):
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'maximum_rounds')
        self.assertEqual(len(report['candidates']), 3)
        self.assertEqual(len(report['calls']), 8)
        self.assertAlmostEqual(report['best']['aggregate'], .8)
        self.assertLessEqual(bounded.amount(report['reserved_cost_upper_bound']), bounded.amount('2.0'))
        self.assertEqual(report['semantic_review'], 'unreviewed')
        for candidate in report['candidates']:
            plan = bounded.load(self.root / 'experiment' / candidate['plan']['path'])
            self.assertEqual(plan['lines'], self.plan['lines'])
            self.assertEqual(plan['duration'], self.plan['duration'])
            self.assertIn('锅口朝上', plan['shots'][0]['visual'])
            self.assertTrue(candidate['dimensions']['motion']['evidence'])
            self.assertEqual(candidate['cost_upper_bound'], '0.2')
        self.assertEqual(report['best']['id'], '0003')
        self.assertEqual(report['best']['cost_upper_bound'], '0.2')
        self.assertTrue(report['authorization_verified'])

    def test_seed_is_recorded_only_when_platform_supports_it(self):
        self.config['model']['supports_seed'] = True
        self.config['seed'] = dict(start=7, stride=3)
        self.config['limits']['max_rounds'] = 1
        report = self.execute()
        self.assertEqual(report['candidates'][0]['seed'], 7)
        req = bounded.load(self.root / 'experiment/candidates/0001/generator/request.json')
        self.assertEqual(req['seed'], 7)
        req = bounded.load(self.root / 'experiment/candidates/0001/evaluator/request.json')
        self.assertNotIn('seed', req)
        self.config['model']['supports_seed'] = False
        with self.assertRaises(ValueError):
            bounded.validate(self.config_file())

    def test_cost_budget_never_launches_unreserved_call(self):
        self.config['limits']['max_cost'] = '0.25'
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'cost_budget_exhausted')
        self.assertEqual(len(report['calls']), 2)
        self.assertEqual(report['reserved_cost_upper_bound'], '0.2')
        self.assertEqual(report['best']['id'], '0001')

    def test_plateau_target_and_candidate_limit(self):
        self.mode('evaluator', 'plateau')
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'plateau')
        self.assertEqual(len(report['candidates']), 2)
        self.remove_experiment()
        self.config['evaluation']['target'] = .1
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'target_score_reached_unreviewed')
        self.assertEqual(len(report['calls']), 2)
        self.remove_experiment()
        self.config['evaluation']['target'] = .99
        self.config['limits']['max_candidates'] = 1
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'maximum_candidates')

    def test_zero_plateau_threshold_stops_when_score_does_not_improve(self):
        self.mode('evaluator', 'plateau')
        self.config['limits']['plateau']['min_improvement'] = 0
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'plateau')
        self.assertEqual(len(report['candidates']), 2)

    def test_completed_response_after_timeout_is_not_scored_or_retried(self):
        real_popen = subprocess.Popen

        def delayed_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            process.wait(timeout=5)
            time.sleep(.1)  # Simulate delayed spawn/exit observation beyond the per-call deadline.
            return process

        self.config['adapters']['generator']['timeout_seconds'] = .05
        with patch.object(bounded.subprocess, 'Popen', side_effect=delayed_popen):
            report = self.execute()
        self.assertEqual(report['stop_reason'], 'adapter_timeout_result_unknown')
        self.assertEqual(len(report['calls']), 1)
        self.assertIsNone(report['best'])
        self.assertEqual(report['reserved_cost_upper_bound'], '0.1')
        self.assertTrue((self.root / 'experiment/candidates/0001/generator/response.json').is_file())

    def test_unknown_generation_retained_without_retry(self):
        self.mode('generator', 'unknown')
        report = self.execute()
        self.assertEqual(len(report['calls']), 1)
        self.assertEqual(report['stop_reason'], 'adapter_result_unknown')
        self.assertEqual(report['reserved_cost_upper_bound'], '0.1')
        self.assertFalse(report['actual_cost_complete'])
        self.assertTrue((self.root / 'experiment/candidates/0001/generator/response.json').is_file())

    def test_nonzero_and_timeout_stop_and_do_not_echo_secret_stderr(self):
        self.mode('generator', 'fail')
        config = self.config_file()
        cmd = [sys.executable, '-B', str(Path(bounded.__file__)), '--config', str(config),
               '--output', str(self.root / 'failed'), '--execute']
        result = subprocess.run(cmd, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b'sk-do-not-record', result.stdout + result.stderr)
        report = bounded.load(self.root / 'failed/experiment.json')
        self.assertEqual(report['stop_reason'], 'adapter_failed_result_unknown')
        self.mode('generator', 'timeout')
        self.config['adapters']['generator']['timeout_seconds'] = .1
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'adapter_timeout_result_unknown')
        self.assertEqual(len(report['calls']), 1)

    def test_evaluator_needs_evidence_and_candidate_binding(self):
        self.mode('evaluator', 'no-evidence')
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'evaluation_requires_normalized_score_and_evidence')
        self.assertIsNone(report['best'])
        self.assertTrue((self.root / 'experiment/candidates/0001/generator/candidate.mp4').is_file())
        self.remove_experiment()
        self.mode('evaluator', 'wrong-binding')
        self.assertEqual(self.execute()['stop_reason'], 'evaluation_input_binding_invalid')

    def test_local_patch_cannot_change_copy_role_anchor_or_unlisted_leaf(self):
        for mode, reason in [('change-copy', 'rewrite_scope_violation'),
                             ('break-anchor', 'rewrite_patch_or_anchor_rejected'),
                             ('change-role', 'rewrite_patch_or_anchor_rejected')]:
            with self.subTest(mode=mode):
                self.mode('rewriter', mode)
                report = self.execute()
                self.assertEqual(report['stop_reason'], reason)
                self.assertEqual(report['best']['id'], '0001')
                self.assertEqual(len(report['candidates']), 1)
                self.assertTrue((self.root / 'experiment/revisions/0001/response.json').is_file())
                self.remove_experiment()

    def test_result_path_escape_and_false_cost_bound_stop(self):
        self.mode('generator', 'escape')
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'adapter_result_path_invalid')
        self.assertEqual(len(report['calls']), 1)
        self.remove_experiment()
        self.mode('generator', 'overcost')
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'adapter_cost_upper_bound_violated')
        self.assertEqual(report['actual_cost_known'], '99')
        self.assertEqual(len(report['calls']), 1)

    def test_no_resume_or_configuration_change_into_old_experiment(self):
        first = self.execute()
        before = (self.root / 'experiment/experiment.json').read_bytes()
        self.config['evaluation']['weights']['motion'] = 4
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(before, (self.root / 'experiment/experiment.json').read_bytes())
        self.assertEqual(first['model']['version'], 'fixture-v1')

    def test_input_hashes_limits_shell_tokens_secrets_and_duplicate_json_are_rejected(self):
        valid = copy.deepcopy(self.config)
        for mutate in (lambda c: c['reference'].update(sha256='0' * 64),
                       lambda c: c['limits'].update(max_rounds=100),
                       lambda c: c['model']['config'].update(api_key='do-not-store'),
                       lambda c: c['adapters']['generator'].update(argv='unsafe shell string'),
                       lambda c: c['adapters']['generator']['argv'].append(';'),
                       lambda c: c['adapters']['generator']['argv'].append('{unknown}')):
            self.config = copy.deepcopy(valid)
            mutate(self.config)
            with self.assertRaises((ValueError, TypeError)):
                bounded.validate(self.config_file())
        target = self.root / 'duplicate.json'
        target.write_text('{"schema_version":1,"schema_version":1}', encoding='utf-8')
        with self.assertRaises(ValueError):
            bounded.load(target)

    def test_needs_structural_control_stops_without_global_rule_activation(self):
        self.mode('rewriter', 'needs-input')
        report = self.execute()
        self.assertEqual(report['stop_reason'], 'needs_structural_controls')
        self.assertFalse(report['global_rules_activated'])
        self.assertEqual(len(report['candidates']), 1)

    def test_full_spec_authorization_and_adapter_file_pins(self):
        authorize(self.config)
        self.config['model']['config']['temperature'] = .1
        config = self.config_file(authorized=False)
        with self.assertRaises(ValueError):
            bounded.run(config, self.root / 'experiment', execute=True)
        authorize(self.config)
        self.config['evaluation']['weights']['motion'] = 3
        with self.assertRaises(ValueError):
            bounded.validate(self.config_file(authorized=False), execute=True)
        self.config['adapters']['generator']['files'][str(self.root / 'adapter.py')] = '0' * 64
        with self.assertRaises(ValueError):
            bounded.validate(self.config_file())

    def test_output_cap_and_total_time_stop_without_retry(self):
        self.mode('generator', 'huge')
        self.config['limits']['max_output_bytes'] = 40000
        report = self.execute()
        self.assertIn(report['stop_reason'], ('output_byte_limit', 'output_byte_limit_result_unknown'))
        self.assertLessEqual(len(report['calls']), 1)
        self.remove_experiment()
        self.mode('generator', 'timeout')
        self.config['limits']['max_output_bytes'] = 32 * 1024 * 1024
        self.config['limits']['max_seconds'] = .15
        report = self.execute()
        self.assertIn(report['stop_reason'], ('time_budget_exhausted', 'adapter_timeout_result_unknown'))
        self.assertLessEqual(len(report['calls']), 1)

    def test_missing_actual_cost_keeps_reserved_bound(self):
        self.mode('generator', 'missing-cost')
        self.config['limits']['max_rounds'] = 1
        report = self.execute()
        self.assertFalse(report['actual_cost_complete'])
        self.assertEqual(report['reserved_cost_upper_bound'], '0.2')
        self.assertIsNone(report['best']['actual_cost'])

    def test_ledger_does_not_overwrite_preexisting_temporary_path(self):
        locked = bounded.validate(self.config_file(authorized=False))
        experiment = bounded.Experiment(locked, self.root / 'ledger')
        sentinel = experiment.root / '.ledger.tmp'
        sentinel.write_bytes(b'existing evidence, do not overwrite')
        experiment.save()
        self.assertEqual(sentinel.read_bytes(), b'existing evidence, do not overwrite')
        self.assertTrue((experiment.root / 'experiment.json').is_file())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg unavailable for optional local container smoke check')
    def test_real_tiny_video_is_only_copied_by_local_simulated_adapter(self):
        reference = self.root / 'reference.mp4'
        p = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'color=c=blue:s=64x64:r=10:d=0.4', '-c:v', 'libx264', str(reference)],
                           shell=False, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.config['reference']['sha256'] = bounded.sha(reference)
        self.config['limits']['max_rounds'] = 1
        report = self.execute()
        artifact = self.root / 'experiment' / report['best']['artifact']['path']
        self.assertEqual(bounded.sha(artifact), bounded.sha(reference))
        self.assertEqual(report['semantic_review'], 'unreviewed')


if __name__ == '__main__':
    unittest.main()
