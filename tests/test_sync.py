import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('sync_case', Path(__file__).resolve().parents[1] / 'scripts' / 'sync_case.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def payload(revision='v001'):
    body = 'Synthetic selected case content\nSecond line.'
    return dict(schema_version=1, case_id='synthetic-case', revision=revision,
                title='Synthetic case', body=body, content_sha256=sync.digest(body), attachments=[])


def github():
    return dict(backend='github', repository='sample-owner/sample-repo', enabled=True, consent_acknowledged=True)


def lark():
    return dict(backend='lark', base_token='baseExample', table_id='tblExample',
                fields={name: name for name in ('case_id', 'revision', 'title', 'body', 'content_sha256')},
                identity='user', lark_command=['node', 'synthetic/run.js'],
                enabled=True, consent_acknowledged=True)


class FakeLark:
    def __init__(self):
        self.calls = []
        self.fields = [{'field_id': name, 'type': 'text'} for name in lark()['fields']]
        self.fields.append({'field_id': 'file_field', 'type': 'attachment'})

    def __call__(self, argv, cwd=None):
        self.calls.append((argv, cwd))
        if '+field-list' in argv:
            return json.dumps({'data': {'fields': self.fields}})
        if '+record-upsert' in argv:
            return json.dumps({'data': {'record': {'record_id': 'recExample'}}})
        if '+record-upload-attachment' in argv:
            return json.dumps({'ok': True, 'data': {'files': [{'file_token': 'fileExample'}]}})
        raise AssertionError('Unexpected command')


class SyncTests(unittest.TestCase):
    def test_live_cli_create_id_list_and_update_field_map(self):
        runner = FakeLark()
        def actual_shapes(argv, cwd=None):
            if '+record-upsert' in argv:
                if '--record-id' in argv:
                    values = json.loads(argv[argv.index('--json') + 1])
                    return json.dumps({'ok': True, 'data': {'updated': True, 'record': {'update': values}}})
                return json.dumps({'ok': True, 'data': {'created': True, 'record': {'record_id_list': ['recExample']}}})
            return runner(argv, cwd=cwd)
        created = sync.synchronize(payload(), lark(), self.state, apply=True, runner=actual_shapes)
        updated = sync.synchronize(payload('v002'), lark(), self.state, apply=True, runner=actual_shapes)
        self.assertEqual(created['remote_id'], updated['remote_id'])
        self.assertEqual(updated['action'], 'update')

    def test_partial_live_update_does_not_complete(self):
        sync.synchronize(payload(), lark(), self.state, apply=True, runner=FakeLark())
        runner = FakeLark()
        def partial(argv, cwd=None):
            if '+record-upsert' in argv:
                return json.dumps({'data': {'updated': True, 'record': {'update': {'title': 'only one field'}}}})
            return runner(argv, cwd=cwd)
        with self.assertRaises(sync.SyncError):
            sync.synchronize(payload('v002'), lark(), self.state, apply=True, runner=partial)
        self.assertIsNotNone(json.loads(self.state.read_text())['pending'])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.state = self.base / 'state.local.json'

    def tearDown(self):
        self.temp.cleanup()

    def test_dry_run_does_not_call_cli_or_create_state(self):
        def fail(*args, **kwargs):
            self.fail('Dry-run must be local only')
        config = github()
        config['enabled'] = config['consent_acknowledged'] = False
        result = sync.synchronize(payload(), config, self.state, runner=fail)
        self.assertEqual(result['action'], 'create')
        self.assertFalse(self.state.exists())

    def test_apply_requires_both_authorizations(self):
        for flag in ('enabled', 'consent_acknowledged'):
            config = github()
            config[flag] = False
            with self.assertRaises(sync.SyncError):
                sync.synchronize(payload(), config, self.state, apply=True)

    def test_github_create_then_revision_comment_then_noop(self):
        calls = []
        def runner(argv, cwd=None):
            calls.append(argv)
            body_file = Path(argv[argv.index('--body-file') + 1])
            content = body_file.read_text(encoding='utf-8')
            self.assertIn('case:synthetic-case', content)
            self.assertIn('\nSecond line.', content)
            self.assertNotIn('--body', argv)
            return 'https://github.com/sample-owner/sample-repo/issues/12\n'
        first = sync.synchronize(payload(), github(), self.state, True, runner=runner)
        self.assertEqual(first['remote_id'], 12)
        second = sync.synchronize(payload('v002'), github(), self.state, True, runner=runner)
        self.assertEqual(second['action'], 'append')
        self.assertEqual(calls[1][0:4], ['gh', 'issue', 'comment', '12'])
        third = sync.synchronize(payload('v002'), github(), self.state, True, runner=runner)
        self.assertEqual(third['action'], 'skip')
        self.assertEqual(len(calls), 2)

    def test_target_change_title_change_and_payload_tampering_rejected(self):
        runner = lambda *args, **kwargs: 'https://github.com/sample-owner/sample-repo/issues/12'
        sync.synchronize(payload(), github(), self.state, True, runner=runner)
        config = github()
        config['repository'] = 'different/destination'
        with self.assertRaises(sync.SyncError):
            sync.synchronize(payload(), config, self.state, True, runner=runner)
        changed = payload()
        changed['title'] = 'Changed without new revision'
        with self.assertRaises(sync.SyncError):
            sync.synchronize(changed, github(), self.state, True, runner=runner)
        changed = payload()
        changed['body'] += 'tampered'
        with self.assertRaises(sync.SyncError):
            sync.validate_payload(changed)
        changed = payload()
        changed['private_source'] = 'unexpected field'
        with self.assertRaises(sync.SyncError):
            sync.validate_payload(changed)

    def test_unknown_write_stops_future_replay(self):
        def runner(argv, cwd=None):
            raise sync.SyncError('Network result unknown')
        with self.assertRaises(sync.SyncError):
            sync.synchronize(payload(), github(), self.state, True, runner=runner)
        state = sync.read_json(self.state)
        self.assertEqual(state['pending']['operation'], 'create')
        with self.assertRaisesRegex(sync.SyncError, 'unknown result'):
            sync.synchronize(payload('v002'), github(), self.state, True, runner=lambda *a: self.fail('Must not retry'))

    def test_lark_real_argv_and_same_record_update(self):
        runner = FakeLark()
        sync.synchronize(payload(), lark(), self.state, True, runner=runner)
        sync.synchronize(payload('v002'), lark(), self.state, True, runner=runner)
        creates = [argv for argv, _ in runner.calls if '+record-upsert' in argv]
        self.assertEqual(len(creates), 2)
        self.assertNotIn('--record-id', creates[0])
        self.assertEqual(creates[1][creates[1].index('--record-id') + 1], 'recExample')
        fields = json.loads(creates[0][creates[0].index('--json') + 1])
        self.assertEqual(set(fields), set(lark()['fields']))
        self.assertNotIn('fields', fields)
        self.assertEqual(creates[0][creates[0].index('--as') + 1], 'user')

    def test_lark_checks_writable_fields_before_any_write(self):
        runner = FakeLark()
        runner.fields[0]['type'] = 'formula'
        with self.assertRaises(sync.SyncError):
            sync.synchronize(payload(), lark(), self.state, True, runner=runner)
        self.assertEqual(len(runner.calls), 1)
        self.assertFalse(self.state.exists())

    def test_lark_partial_write_is_not_reported_complete(self):
        normal = FakeLark()
        def runner(argv, cwd=None):
            if '+record-upsert' in argv:
                return json.dumps({'data': {'record': {'record_id': 'recExample'}, 'ignored_fields': ['body']}})
            return normal(argv, cwd)
        with self.assertRaisesRegex(sync.SyncError, 'ignored requested fields'):
            sync.synchronize(payload(), lark(), self.state, True, runner=runner)
        state = sync.read_json(self.state)
        self.assertTrue(state['pending'])
        self.assertFalse(state['completed'])

    def test_attachment_consent_boundary_and_deduplication(self):
        root = self.base / 'approved'
        root.mkdir()
        file = root / 'preview.png'
        file.write_bytes(b'synthetic image data')
        config = lark()
        config['attachments'] = dict(enabled=True, consent_acknowledged=True, field_id='file_field',
                                     allowed_roots=[str(root)], allowed_extensions=['.png'], max_bytes=1024)
        runner = FakeLark()
        sync.synchronize(payload(), config, self.state, True, [file, file], runner)
        uploads = [(args, cwd) for args, cwd in runner.calls if '+record-upload-attachment' in args]
        self.assertEqual(len(uploads), 1)
        self.assertTrue(uploads[0][1].samefile(root))
        self.assertEqual(uploads[0][0][-2:], ['--file', './preview.png'])
        sync.synchronize(payload(), config, self.state, True, [file], runner)
        self.assertEqual(len([a for a, _ in runner.calls if '+record-upload-attachment' in a]), 1)
        outside = self.base / 'outside.png'
        outside.write_bytes(b'not approved')
        with self.assertRaises(sync.SyncError):
            sync.attachment_files(config, [outside])
        config['attachments']['consent_acknowledged'] = False
        with self.assertRaises(sync.SyncError):
            sync.attachment_files(config, [file])
        with self.assertRaises(sync.SyncError):
            sync.attachment_files(github(), [file])

    def test_cli_error_does_not_echo_credentials(self):
        fake = subprocess.CompletedProcess(['gh'], 1, 'access_token=SECRET', 'password=SECRET')
        with patch.object(sync.shutil, 'which', return_value='gh.exe'), patch.object(sync.subprocess, 'run', return_value=fake):
            with self.assertRaises(sync.SyncError) as caught:
                sync.run_cli(['gh', 'issue', 'create'])
        self.assertNotIn('SECRET', str(caught.exception))

    def test_lock_stops_concurrent_write(self):
        with sync.state_lock(self.state):
            with self.assertRaises(sync.SyncError):
                sync.synchronize(payload(), github(), self.state, True)


if __name__ == '__main__':
    unittest.main()
