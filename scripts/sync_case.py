"""Optional case publication through authenticated CLIs; preview is the default."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


class SyncError(Exception):
    """A safe-to-display failure without command output or credentials."""


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise SyncError('Cannot read JSON input') from None
    if not isinstance(value, dict):
        raise SyncError('JSON input must be an object')
    return value


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.sync-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextlib.contextmanager
def state_lock(path):
    lock = Path(str(path) + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SyncError('State is locked; check the running process before removing a stale lock') from None
    try:
        os.close(fd)
        yield
    finally:
        lock.unlink()


def run_cli(argv, cwd=None):
    executable = shutil.which(argv[0])
    if not executable:
        raise SyncError('Required CLI is unavailable; configure a native executable or node launcher')
    if os.name == 'nt' and Path(executable).suffix.lower() in ('.cmd', '.bat', '.ps1'):
        raise SyncError('Windows requires a native CLI or lark_command=[node, absolute run.js path]')
    try:
        result = subprocess.run([executable, *argv[1:]], cwd=cwd, capture_output=True,
                                encoding='utf-8', errors='replace', timeout=180, shell=False)
    except (OSError, subprocess.TimeoutExpired):
        raise SyncError('CLI invocation failed or timed out; remote result may be unknown') from None
    if result.returncode:
        # Never echo argv/stdout/stderr: authentication helpers may include secrets.
        if result.returncode == 10:
            raise SyncError('CLI confirmation gate rejected the action; obtain the required approval')
        raise SyncError(f'CLI failed (exit {result.returncode}); inspect CLI authentication/permissions separately')
    return result.stdout


def parse_result(text):
    try:
        result = json.loads(text)
    except ValueError:
        raise SyncError('CLI returned an unrecognized JSON response; reconcile remote state before retrying') from None
    if isinstance(result, dict) and (result.get('ok') is False or result.get('code', 0) not in (0, None)):
        raise SyncError('CLI reported an application error; reconcile remote state before retrying')
    return result


def unwrap(value):
    return value.get('data', value) if isinstance(value, dict) else value


def validate_payload(payload):
    allowed = {'schema_version', 'case_id', 'revision', 'title', 'body', 'content_sha256', 'attachments'}
    if set(payload) - allowed or payload.get('schema_version') != 1:
        raise SyncError('Unsupported payload schema or unselected extra fields')
    for key in ('case_id', 'revision'):
        if not isinstance(payload.get(key), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}', payload[key]):
            raise SyncError('case_id and revision must be short stable identifiers')
    for key in ('title', 'body'):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise SyncError('Payload requires title and body')
    if len(payload['title']) > 200 or len(payload['body']) > 50000:
        raise SyncError('Payload exceeds conservative publication length limits')
    if payload.get('attachments', []) != []:
        raise SyncError('Payload must not supply attachments; select each file explicitly with --attachment')
    if payload.get('content_sha256') != digest(payload['body']):
        raise SyncError('Payload content hash does not match body')


def validate_config(config):
    backend = config.get('backend')
    if backend == 'github':
        repo = config.get('repository', '')
        if not isinstance(repo, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
            raise SyncError('GitHub repository must be an explicit owner/name')
        target = {'backend': backend, 'repository': repo}
    elif backend == 'lark':
        for key, prefix in (('base_token', ''), ('table_id', 'tbl')):
            value = config.get(key)
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value) or not value.startswith(prefix):
                raise SyncError('Lark requires explicit base_token and table_id')
        fields = config.get('fields')
        if not isinstance(fields, dict) or set(fields) != {'case_id', 'revision', 'title', 'body', 'content_sha256'}:
            raise SyncError('Lark fields must map all five text payload fields')
        if not all(isinstance(v, str) and v.strip() for v in fields.values()) or len(set(fields.values())) != 5:
            raise SyncError('Lark field names or IDs must be distinct')
        identity = config.get('identity', 'user')
        if identity not in ('user', 'bot'):
            raise SyncError('Invalid Lark identity')
        prefix = config.get('lark_command', ['lark-cli'])
        if not isinstance(prefix, list) or not prefix or not all(isinstance(v, str) and v for v in prefix):
            raise SyncError('lark_command must be an executable argument array')
        target = {key: config[key] for key in ('backend', 'base_token', 'table_id', 'fields')}
        target['identity'] = identity
        target['attachment_field'] = config.get('attachments', {}).get('field_id')
    else:
        raise SyncError('backend must be github or lark')
    return digest(json.dumps(target, sort_keys=True, ensure_ascii=False))


def attachment_files(config, paths):
    if not paths:
        return []
    options = config.get('attachments', {})
    if config['backend'] != 'lark':
        raise SyncError('Attachment publication is supported only for Lark Base')
    if options.get('enabled') is not True or options.get('consent_acknowledged') is not True:
        raise SyncError('Attachment upload requires separate enabled and consent settings')
    roots = [Path(p).resolve(strict=True) for p in options.get('allowed_roots', [])]
    extensions = options.get('allowed_extensions', [])
    if not roots or not extensions or not options.get('field_id'):
        raise SyncError('Attachments require approved roots, extensions and attachment field')
    files, seen = [], set()
    for value in paths:
        path = Path(value).resolve(strict=True)
        if not path.is_file() or not any(path.is_relative_to(root) for root in roots):
            raise SyncError('Attachment is outside the approved file roots')
        if path.suffix.lower() not in extensions:
            raise SyncError('Attachment extension is not approved')
        maximum = options.get('max_bytes', 20 * 1024 * 1024)
        if not isinstance(maximum, int) or maximum < 1 or path.stat().st_size > maximum:
            raise SyncError('Attachment exceeds configured size limit')
        sha = hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                sha.update(chunk)
        fingerprint = sha.hexdigest()
        if fingerprint not in seen:
            files.append((path, fingerprint))
            seen.add(fingerprint)
    return files


def lark_base(config):
    return [*config.get('lark_command', ['lark-cli']), 'base']


def lark_scope(config):
    return ['--base-token', config['base_token'], '--table-id', config['table_id'],
            '--as', config.get('identity', 'user'), '--format', 'json']


def check_lark_fields(config, runner, has_attachments):
    result = unwrap(parse_result(runner([*lark_base(config), '+field-list', *lark_scope(config)])))
    fields = result.get('fields', result.get('items', [])) if isinstance(result, dict) else result
    if not isinstance(fields, list):
        raise SyncError('Cannot read Lark field schema')
    lookup = {}
    for field in fields:
        if isinstance(field, dict):
            for key in ('id', 'field_id', 'name', 'field_name'):
                if isinstance(field.get(key), str):
                    lookup[field[key]] = field
    for name in config['fields'].values():
        field = lookup.get(name, {})
        if field.get('type') not in ('text', 1) or field.get('readonly') or field.get('read_only'):
            raise SyncError('Configured Lark text field is missing, read-only or not text')
    if has_attachments:
        field = lookup.get(config['attachments']['field_id'], {})
        if field.get('type') not in ('attachment', 17):
            raise SyncError('Configured Lark attachment field is missing or not attachment')


def synchronize(payload, config, state_path, apply=False, attachments=(), runner=run_cli):
    validate_payload(payload)
    target = validate_config(config)
    files = attachment_files(config, attachments)
    state_path = Path(state_path)
    if apply and (config.get('enabled') is not True or config.get('consent_acknowledged') is not True):
        raise SyncError('Publication requires enabled=true and consent_acknowledged=true')
    # A single local state belongs to one case and one destination, never silently retarget it.
    with state_lock(state_path):
        state = read_json(state_path) if state_path.exists() else {
            'schema_version': 1, 'case_id': payload['case_id'], 'target': target,
            'backend': config['backend'], 'remote_id': None, 'completed': {},
            'attachments': {}, 'pending': None}
        if state.get('case_id') != payload['case_id'] or state.get('target') != target:
            raise SyncError('State belongs to another case or destination; use a separately reviewed state file')
        if state.get('pending'):
            raise SyncError('Previous write has an unknown result; reconcile the remote object before another write')
        key = payload['revision']
        publication_hash = digest(payload['title'] + '\n' + payload['body'])
        previous = state['completed'].get(key)
        if previous and previous != publication_hash:
            raise SyncError('Published revision is immutable; choose a new revision')
        remaining = [(p, sha) for p, sha in files if sha not in state['attachments']]
        action = 'skip' if previous else ('create' if not state['remote_id'] else 'append' if config['backend'] == 'github' else 'update')
        result = {'backend': config['backend'], 'case_id': payload['case_id'], 'revision': key,
                  'mode': 'apply' if apply else 'dry-run', 'action': action,
                  'attachment_count': len(remaining), 'remote_id': state['remote_id']}
        if not apply or (action == 'skip' and not remaining):
            return result
        if config['backend'] == 'lark':
            check_lark_fields(config, runner, bool(remaining))
        marker = f"<!-- case:{payload['case_id']} revision:{key} sha256:{publication_hash} -->"
        body = payload['body'] + '\n\n' + marker + '\n'
        if action != 'skip':
            state['pending'] = {'operation': action, 'revision': key, 'sha256': publication_hash}
            save_json(state_path, state)
            if config['backend'] == 'github':
                with tempfile.TemporaryDirectory(prefix='case-publish-') as temp:
                    body_file = Path(temp) / 'body.md'
                    body_file.write_text(body, encoding='utf-8')
                    if action == 'create':
                        command = ['gh', 'issue', 'create', '--repo', config['repository'], '--title', payload['title'], '--body-file', str(body_file)]
                    else:
                        command = ['gh', 'issue', 'comment', str(state['remote_id']), '--repo', config['repository'], '--body-file', str(body_file)]
                    response = runner(command).strip()
                match = re.search(r'https://github\.com/' + re.escape(config['repository']) + r'/issues/(\d+)(?:#issuecomment-\d+)?\s*$', response)
                if not match or (state['remote_id'] and int(match[1]) != state['remote_id']):
                    raise SyncError('Unrecognized GitHub receipt; reconcile remote state before retrying')
                state['remote_id'] = int(match[1])
            else:
                fields = {config['fields'][name]: (body if name == 'body' else payload[name]) for name in config['fields']}
                command = [*lark_base(config), '+record-upsert', *lark_scope(config), '--json', json.dumps(fields, ensure_ascii=False)]
                if state['remote_id']:
                    command.extend(['--record-id', state['remote_id']])
                raw_response = parse_result(runner(command))
                response = unwrap(raw_response)
                if (isinstance(raw_response, dict) and raw_response.get('ignored_fields')) or (isinstance(response, dict) and response.get('ignored_fields')):
                    raise SyncError('Lark ignored requested fields; reconcile remote state before retrying')
                record = response.get('record', {}) if isinstance(response, dict) else {}
                record_id = record.get('record_id', record.get('id'))
                if record_id is None and isinstance(record.get('record_id_list'), list):
                    ids = record['record_id_list']
                    if len(ids) == 1:
                        record_id = ids[0]
                # Current CLI updates acknowledge the applied field map without repeating the ID.
                if (record_id is None and state['remote_id'] and response.get('updated') is True
                        and isinstance(record.get('update'), dict)
                        and all(record['update'].get(name) == value for name, value in fields.items())):
                    record_id = state['remote_id']
                if not isinstance(record_id, str) or not re.fullmatch(r'rec[A-Za-z0-9_-]+', record_id):
                    raise SyncError('Unrecognized Lark receipt; reconcile remote state before retrying')
                if state['remote_id'] and state['remote_id'] != record_id:
                    raise SyncError('Lark receipt does not match expected record')
                state['remote_id'] = record_id
            state['completed'][key] = publication_hash
            state['pending'] = None
            save_json(state_path, state)
        for path, sha in remaining:
            state['pending'] = {'operation': 'attachment', 'revision': key, 'sha256': sha}
            save_json(state_path, state)
            # Lark accepts cwd-relative paths only; pass a basename and set cwd explicitly.
            command = [*lark_base(config), '+record-upload-attachment', *lark_scope(config),
                       '--record-id', state['remote_id'], '--field-id', config['attachments']['field_id'],
                       '--file', './' + path.name]
            receipt = parse_result(runner(command, cwd=path.parent))
            def has_file_receipt(value):
                if isinstance(value, dict):
                    if isinstance(value.get('file_token'), str) and value['file_token']:
                        return True
                    tokens = value.get('file_tokens')
                    if isinstance(tokens, list) and tokens and all(isinstance(t, str) and t for t in tokens):
                        return True
                    return any(has_file_receipt(v) for v in value.values())
                return isinstance(value, list) and any(has_file_receipt(v) for v in value)
            if not has_file_receipt(receipt):
                raise SyncError('Missing attachment receipt; reconcile remote state before retrying')
            state['attachments'][sha] = {'name': path.name, 'revision': key}
            state['pending'] = None
            save_json(state_path, state)
        result['remote_id'] = state['remote_id']
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', required=True, type=Path)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--state', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--attachment', action='append', default=[])
    args = parser.parse_args()
    try:
        result = synchronize(read_json(args.payload), read_json(args.config), args.state,
                             apply=args.apply, attachments=args.attachment)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (SyncError, OSError, ValueError) as exc:
        message = str(exc) if isinstance(exc, SyncError) else 'Local file or configuration error'
        parser.exit(1, f'Sync stopped: {message}\n')


if __name__ == '__main__':
    main()
