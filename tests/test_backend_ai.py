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
                             ('account_confirmed_date', '2020-01-01'), ('daily_calls', 201),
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

    def paid(self):
        self.cfg.update(account_tier='agent_plan', paid_consent='User delegated a reasonable paid budget',
            max_cost_usd='1', daily_calls=100, pricing=dict(source='https://www.agnes-ai.com/zh-Hans/docs/pricing',
            checked_date=dt.datetime.now(dt.timezone.utc).date().isoformat(), input_per_million_usd='0.05', output_per_million_usd='0.15'))
        ai.save(self.path, self.cfg)

    def test_paid_consent_and_estimated_cost(self):
        self.paid()
        response = {'choices': [{'message': {'content': 'Advice'}, 'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 1000, 'completion_tokens': 1000}}
        with patch.object(ai, 'request', return_value=response):
            ai.complete(self.path, self.input, self.output)
        self.assertEqual(ai.money(ai.load(self.output)['estimated_cost_usd']), ai.money('0.0002'))
        self.assertEqual(ai.load(self.output)['account_billed_amount'], 'unknown')

    def test_paid_without_consent_never_calls(self):
        self.paid()
        self.cfg.pop('paid_consent')
        ai.save(self.path, self.cfg)
        with patch.object(ai, 'request') as call, self.assertRaises(ai.BackendError):
            ai.complete(self.path, self.input, self.output)
        call.assert_not_called()

    def test_daily_budget_and_unknown_cost_reservation(self):
        self.paid()
        self.cfg['max_cost_usd'] = '0.03'
        ai.save(self.path, self.cfg)
        with patch.object(ai, 'request', side_effect=ai.BackendError('Unknown')) as call:
            with self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            ai.save(self.input, {'text': 'A new independent request'})
            with self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
        self.assertEqual(call.call_count, 1)

    def test_escaped_or_unconsented_media_never_sent(self):
        image = self.root / 'private.png'
        image.write_bytes(b'\x89PNG\r\n\x1a\nfixture')
        ai.save(self.input, {'text': 'Inspect', 'images': [str(image)]})
        for settings in ({}, {'image_consent': True, 'image_roots': [str(self.root / 'allowed')]}):
            (self.root / 'allowed').mkdir(exist_ok=True)
            ai.save(self.path, dict(self.cfg, **settings))
            with patch.object(ai, 'request') as call, self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            call.assert_not_called()

    def test_paid_prices_stale_or_nan_blocked(self):
        self.paid()
        for price in ('NaN', 'Infinity', '-1'):
            self.cfg['pricing']['input_per_million_usd'] = price
            ai.save(self.path, self.cfg)
            with patch.object(ai, 'request') as call, self.assertRaises(ai.BackendError):
                ai.complete(self.path, self.input, self.output)
            call.assert_not_called()

    def test_public_price_refresh_uses_standard_price_not_free_promo(self):
        self.paid()
        self.cfg['auto_refresh_pricing'] = True
        ai.save(self.path, self.cfg)
        html = (b'<td rowSpan="3">`agnes-3.0-flash`</td><td>`$0.005 / M`</td><td>`$0 / M`</td></tr>'
                b'<tr><td>input</td><td>`$0.05 / M`</td><td>`$0 / M`</td></tr>'
                b'<tr><td>output</td><td>`$0.15 / M`</td><td>`$0 / M`</td></tr>')
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value.read.return_value = html
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(ai.urllib.request, 'build_opener', return_value=opener):
            result = ai.refresh_prices(self.path)
        self.assertEqual(result['input_per_million_usd'], '0.05')
        self.assertEqual(result['output_per_million_usd'], '0.15')
        self.assertEqual(opener.open.call_args.args[0], 'https://www.agnes-ai.com/zh-Hans/docs/pricing.md')

    def test_price_format_change_does_not_overwrite_config(self):
        self.paid()
        self.cfg['auto_refresh_pricing'] = True
        ai.save(self.path, self.cfg)
        before = self.path.read_bytes()
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'Changed provider page'
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(ai.urllib.request, 'build_opener', return_value=opener), self.assertRaises(ai.BackendError):
            ai.refresh_prices(self.path)
        self.assertEqual(before, self.path.read_bytes())

    def test_completed_stage_can_resume_but_tampering_cannot(self):
        response = {'choices': [{'message': {'content': 'Advice'}, 'finish_reason': 'stop'}]}
        with patch.object(ai, 'request', return_value=response):
            ai.complete(self.path, self.input, self.output)
        self.assertTrue(ai.completed_output(self.path, self.input, self.output))
        output = ai.load(self.output)
        output['text'] = 'Tampered'
        ai.save(self.output, output)
        with self.assertRaises(ai.BackendError):
            ai.completed_output(self.path, self.input, self.output)


if __name__ == '__main__':
    unittest.main()
