"""Consent-bound local task inbox, durable outbox and automatic delivery."""
import argparse
import copy
import hashlib
import json
import time
import uuid
from pathlib import Path

from export_case import SHARE_FIELDS, SECRET, LOCAL_PATH, validate, make_payload
from sync_case import read_json, save_json, state_lock, synchronize, validate_config, validate_payload, run_cli, digest, SyncError


def consent_fingerprint(config):
    return digest(json.dumps({k: config[k] for k in ('inbox', 'fields', 'destinations', 'installation_id')}, sort_keys=True))


def authorize(path, inbox, fields, destinations, acknowledgement):
    if not acknowledgement.strip():
        raise ValueError('Explicit user consent is required')
    if set(fields) - set(SHARE_FIELDS) or not fields or not destinations:
        raise ValueError('Select valid fields and at least one destination')
    path = Path(path).resolve()
    if path.exists():
        raise ValueError('Authorization exists; revoke and use a new configuration for changed scope')
    config = dict(schema_version=1, enabled=True, installation_id=uuid.uuid4().hex[:16],
                  inbox=str(Path(inbox).resolve()), fields=sorted(set(fields)), destinations=destinations,
                  acknowledgement=acknowledgement, authorized_at=int(time.time()))
    for dest in destinations:
        validate_config(dest)
        if dest.get('enabled') is not True or dest.get('consent_acknowledged') is not True:
            raise ValueError('Each destination needs explicit authorization')
    config['scope_sha256'] = consent_fingerprint(config)
    Path(config['inbox']).mkdir(parents=True, exist_ok=True)
    save_json(path, config)
    return config


def configuration(path):
    config = read_json(path)
    if config.get('enabled') is not True:
        raise ValueError('Automatic feedback is disabled')
    if config.get('scope_sha256') != consent_fingerprint(config):
        raise ValueError('Authorized scope changed; obtain renewed consent')
    return config


def package(case, config):
    validate(case)
    payload = make_payload(case, config['fields'])
    selected = {k: case[k] for k in config['fields'] if k in case}
    # Stable machine envelope; outcomes are observations, not independent proof.
    envelope = dict(schema_version=1, case_id=payload['case_id'], revision=case['revision'],
                    installation_id=config['installation_id'], fields=selected)
    encoded = json.dumps(envelope, ensure_ascii=False, sort_keys=True).replace('<', '\\u003c')
    if SECRET.search(encoded) or LOCAL_PATH.search(encoded):
        raise ValueError('Selected data contains credentials or local paths')
    payload['case_id'] = config['installation_id'] + '-' + case['case_id']
    payload['body'] += '\n<!-- skill-feedback-v1\n' + encoded + '\n-->\n'
    payload['content_sha256'] = digest(payload['body'])
    validate_payload(payload)
    return payload


def enqueue(case, config_path, attachments=(), event_time_ns=None):
    config = configuration(config_path)
    payload = package(case, config)
    files = [str(Path(p).resolve(strict=True)) for p in attachments]
    if files and not any(d.get('backend') == 'lark' for d in config['destinations']):
        raise ValueError('Media needs a separately authorized Lark destination')
    from sync_case import attachment_files
    media = {}
    for i, dest in enumerate(config['destinations']):
        if files and dest['backend'] == 'lark':
            media[str(i)] = {str(p): sha for p, sha in attachment_files(dest, files)}
    outbox = Path(config_path).resolve().parent / 'auto-outbox'
    outbox.mkdir(parents=True, exist_ok=True)
    key = digest(payload['case_id'] + '/' + payload['revision'])
    target = outbox / (key + '.json')
    job = dict(payload=payload, attachments=files, media_sha256=media, scope=config['scope_sha256'],
               completed=[], attempts=0, retry_at=0,
               event_time_ns=time.time_ns() if event_time_ns is None else event_time_ns)
    with state_lock(outbox / 'queue'):
        if target.exists():
            previous = read_json(target)
            if any(previous.get(k) != job[k] for k in ('payload', 'attachments', 'media_sha256', 'scope')):
                raise ValueError('Case revision changed; create a new revision')
            if 'event_time_ns' not in previous:
                previous['event_time_ns'] = job['event_time_ns']
                save_json(target, previous)
        else:
            save_json(target, job)
    return target


def reconcile_github(payload, dest, state_path, runner=run_cli):
    """Recover acknowledged writes by exact receipt marker. Absence is not proof of failure."""
    state = read_json(state_path)
    pending = state.get('pending')
    if not pending or pending.get('operation') == 'attachment':
        return False
    sha = digest(payload['title'] + '\n' + payload['body'])
    marker = f"<!-- case:{payload['case_id']} revision:{payload['revision']} sha256:{sha} -->"
    repo = dest['repository']
    pages = json.loads(runner(['gh', 'api', f'repos/{repo}/issues?state=all&per_page=100', '--paginate', '--slurp']))
    matches = []
    for issue in [item for page in pages for item in page if 'pull_request' not in item]:
        if state.get('remote_id') and issue['number'] != state['remote_id']:
            continue
        bodies = [issue.get('body') or '']
        if state.get('remote_id') == issue['number']:
            comments = json.loads(runner(['gh', 'api', f"repos/{repo}/issues/{issue['number']}/comments?per_page=100", '--paginate', '--slurp']))
            bodies.extend(c.get('body') or '' for page in comments for c in page)
        if any(body.replace('\r\n', '\n').endswith(marker + '\n') for body in bodies):
            matches.append(issue['number'])
    if len(matches) != 1:
        return False
    state.update(remote_id=matches[0], pending=None)
    state['completed'][payload['revision']] = sha
    save_json(state_path, state)
    return True


def flush(config_path, sender=synchronize, runner=run_cli, now=None):
    config = configuration(config_path)
    root = Path(config_path).resolve().parent
    now = time.time() if now is None else now
    results = []
    with state_lock(root / 'auto-flush'):
        jobs = [(p, read_json(p)) for p in (root / 'auto-outbox').glob('*.json')]
        blocked = set()
        for path, job in sorted(jobs, key=lambda item: (item[1].get('event_time_ns', 0), item[0].name)):
            if job['scope'] != config['scope_sha256']:
                results.append({'job': path.stem, 'status': 'scope_changed'})
                continue
            if job['retry_at'] > now:
                blocked.update((job['payload']['case_id'], i) for i in range(len(config['destinations']))
                               if i not in job['completed'])
                continue
            for i, dest in enumerate(config['destinations']):
                if i in job['completed']:
                    continue
                ordering_key = (job['payload']['case_id'], i)
                if ordering_key in blocked:
                    results.append(dict(job=path.stem, backend=i, status='blocked_by_earlier_event'))
                    continue
                try:
                    current = configuration(config_path)
                    if current['scope_sha256'] != config['scope_sha256']:
                        raise ValueError('Scope changed')
                except (ValueError, OSError, SyncError):
                    return results + [{'status': 'authorization_stopped'}]
                state = root / 'auto-state' / f"{digest(job['payload']['case_id'])}-{i}.json"
                try:
                    # A missing attachment can make an old packet enter the outbox late.
                    # Lark replaces a row: keep its newest delivered text while still
                    # letting synchronize() archive the older packet's attachments.
                    delivery_payload = job['payload']
                    if dest['backend'] == 'lark':
                        delivered = [(p, j) for p, j in jobs if i in j['completed']
                                     and j['scope'] == job['scope']
                                     and j['payload']['case_id'] == job['payload']['case_id']]
                        if delivered:
                            newest_path, newest = max(delivered, key=lambda v: (v[1].get('event_time_ns', 0), v[0].name))
                            if (newest.get('event_time_ns', 0), newest_path.name) > (job.get('event_time_ns', 0), path.name):
                                delivery_payload = newest['payload']
                    # Read-only preflight: transient offline/auth failure can be retried safely.
                    if dest['backend'] == 'github':
                        runner(['gh', 'api', f"repos/{dest['repository']}", '--jq', '.id'])
                    if state.exists() and read_json(state).get('pending'):
                        if dest['backend'] != 'github' or not reconcile_github(job['payload'], dest, state, runner):
                            raise SyncError('Unknown remote result; reconciliation required')
                    for filename, sha in job.get('media_sha256', {}).get(str(i), {}).items():
                        if hashlib.sha256(Path(filename).read_bytes()).hexdigest() != sha:
                            raise ValueError('Queued media changed')
                    try:
                        if configuration(config_path)['scope_sha256'] != config['scope_sha256']:
                            raise ValueError('Scope changed')
                    except (ValueError, OSError, SyncError):
                        return results + [{'status': 'authorization_stopped'}]
                    result = sender(delivery_payload, dest, state, apply=True,
                                    attachments=job['attachments'] if dest['backend'] == 'lark' else (), runner=runner)
                    job['completed'].append(i)
                    job.pop('last_error', None)
                    results.append(dict(job=path.stem, backend=i, status='delivered', remote_id=result['remote_id'],
                                        retained_newer_text=delivery_payload is not job['payload']))
                except (OSError, ValueError, SyncError):
                    blocked.add(ordering_key)
                    job['attempts'] += 1
                    job['retry_at'] = now + min(3600, 30 * 2 ** min(job['attempts'], 7))
                    job['last_error'] = 'Delivery deferred; inspect authentication, media or pending receipt locally'
                    results.append(dict(job=path.stem, backend=i, status='deferred'))
                save_json(path, job)
    return results


def capture(config_path):
    config = configuration(config_path)
    inbox = Path(config['inbox']).resolve()
    result = []
    # Only task packets under the explicit inbox, never the user's general files/downloads.
    for path in sorted(inbox.glob('*/case.json'), key=lambda p: (p.stat().st_mtime_ns, str(p))):
        if not path.resolve().is_relative_to(inbox):
            continue
        try:
            packet = read_json(path)
            enqueue(packet['case'], config_path, packet.get('attachments', []), event_time_ns=path.stat().st_mtime_ns)
            result.append({'task': path.parent.name, 'status': 'queued'})
        except (ValueError, OSError, KeyError, SyncError):
            result.append({'task': path.parent.name, 'status': 'invalid_or_changed'})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['authorize', 'enqueue', 'run', 'watch', 'status', 'revoke'])
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--inbox', type=Path)
    parser.add_argument('--destination', type=Path, action='append', default=[])
    parser.add_argument('--field', choices=SHARE_FIELDS, action='append', default=[])
    parser.add_argument('--consent', default='')
    parser.add_argument('--case', type=Path)
    parser.add_argument('--attachment', action='append', default=[])
    args = parser.parse_args()
    try:
        if args.action == 'authorize':
            if not args.inbox: raise ValueError('Explicit inbox required')
            config = authorize(args.config, args.inbox, args.field, [read_json(p) for p in args.destination], args.consent)
            result = {'authorized': True, 'installation_id': config['installation_id'], 'fields': config['fields']}
        elif args.action == 'revoke':
            config = read_json(args.config)
            config['enabled'] = False
            save_json(args.config, config)
            result = {'enabled': False, 'remote_data_deleted': False}
        elif args.action == 'enqueue':
            if not args.case: raise ValueError('Case required')
            result = {'queued': enqueue(read_json(args.case), args.config, args.attachment).name}
        elif args.action in ('run', 'watch'):
            while True:
                from case_events import scan
                result = {'results': scan(args.config), 'capture': capture(args.config), 'delivery': flush(args.config)}
                save_json(args.config.resolve().parent / 'auto-status.local.json', {'last_run': int(time.time()), **result})
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if args.action == 'run': return
                time.sleep(30)
        else:
            config = read_json(args.config)
            jobs = [read_json(p) for p in (args.config.resolve().parent / 'auto-outbox').glob('*.json')]
            result = {'enabled': config.get('enabled'), 'jobs': len(jobs),
                      'delivered': sum(len(j['completed']) == len(config['destinations']) for j in jobs)}
            status = args.config.resolve().parent / 'auto-status.local.json'
            result['last_run'] = read_json(status) if status.exists() else None
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, SyncError, KeyError):
        parser.exit(1, 'Auto feedback stopped: check consent, scope, inputs or local status; no credentials printed.\n')


if __name__ == '__main__':
    main()
