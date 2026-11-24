import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backend_ai as ai


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = dict(schema_version=1, provider='agnes', base_url=ai.HOSTS[0],
                        model=ai.MODEL, credential_file=str(self.root / 'key.dpapi'),
                        inference_enabled=True, account_tier='default', max_cost_usd='0',
                        inference_consent='Explicit test consent', daily_calls=1,
                        free_price_checked_date=dt.datetime.now(dt.timezone.utc).date().isoformat(),
                        account_confirmed_date=dt.datetime.now(dt.timezone.utc).date().isoformat())
        self.path = self.root / 'backend.local.json'
        self.input = self.root / 'input.local.json'
        self.output = self.root / 'output.local.json'
        ai.save(self.path, self.cfg)
        ai.save(self.input, {'text': 'Connection test only'})

    def test_readonly_never_sends_inference(self):
        self.cfg['inference_enabled'] = False
        ai.save(self.path, self.cfg)
        with patch.object(ai, 'request') as call, self.assertRaises(ai.BackendError):
            ai.complete(self.path, self.input, self.output)
        call.assert_not_called()

    def test_paid_unknown_and_stale_accounts_blocked(self):
        today = self.cfg['free_price_checked_date']
        for field, value in [('account_tier', 'agentplan'), ('account_tier', 'unknown'),
                             ('max_cost_usd', '0.01'), ('free_price_checked_date', '2020-01-01'),
                             ('account_confirmed_date', '2020-01-01'), ('daily_calls', 100),
                             ('inference_consent', '')]:
            cfg = dict(self.cfg, **{field: value})
            with self.subTest(field=field, value=value), self.assertRaises(ai.BackendError):
                ai.gate(cfg, today)

    def test_endpoint_and_model_pinned(self):
        for field, value in [('base_url', 'https://attacker.example/v1'), ('model', 'paid-pro')]:
            ai.save(self.path, dict(self.cfg, **{field: value}))
            with self.assertRaises(ai.BackendError):
                ai.config(self.path)

    def test_unknown_result_consumes_attempt_and_blocks_retry(self):
        with patch.object(ai, 'request', side_effect=ai.BackendError('Network result unknown')) as call:
            with self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            with self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            self.assertEqual(call.call_count, 1)
        state = ai.load(self.root / 'backend-ai-state.local.json')
        self.assertEqual(state['calls'][0]['status'], 'started_result_unknown')

    def test_success_remains_advisory_and_cap_holds(self):
        response = {'choices': [{'message': {'content': 'Unverified advice'}, 'finish_reason': 'stop'}]}
        with patch.object(ai, 'request', return_value=response) as call:
            self.assertTrue(ai.complete(self.path, self.input, self.output)['inference_tested'])
            result = ai.load(self.output)
            self.assertFalse(result['rule_activated'])
            self.assertEqual(result['audio_status'], 'unavailable')
            ai.save(self.input, {'text': 'Different request'})
            with self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            self.assertEqual(call.call_count, 1)

    def test_doctor_does_not_claim_inference_or_quota(self):
        with patch.object(ai, 'request', return_value={'data': [{'id': ai.MODEL}]}) as call:
            result = ai.doctor(self.path)
        self.assertEqual(call.call_args.args[1], '/models')
        self.assertFalse(result['inference_tested'])
        self.assertEqual(result['remaining_quota'], 'unknown')

    def test_truncated_response_not_successful(self):
        response = {'choices': [{'message': {'content': 'Partial'}, 'finish_reason': 'length'}]}
        with patch.object(ai, 'request', return_value=response), self.assertRaises(ai.BackendError):
            ai.complete(self.path, self.input, self.output)
        self.assertFalse(self.output.exists())

    def test_no_redirect(self):
        self.assertIsNone(ai.NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_output_cannot_overwrite_private_inputs(self):
        for output in (self.path, self.input, self.root / 'key.dpapi',
                       self.root / 'backend-ai-state.local.json', self.root / 'backend-ai-state.local.lock'):
            with self.subTest(output=output), patch.object(ai, 'request') as call:
                with self.assertRaises(ai.BackendError):
                    ai.complete(self.path, self.input, output)
                call.assert_not_called()


if __name__ == '__main__':
    unittest.main()
