"""Incrementally archive an explicitly configured Feishu demand table locally.

Uses lark-cli user authorization. Raw records and videos stay outside Git.
Nothing here judges a result successful or publishes a learned rule.
"""
import argparse
import difflib
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


FIELDS = ['文案修改', '画面需求描述', '即梦生成提示词', '视频原文案', '产品参考图',
          '原始分镜图镜头', '父记录', '是否生成', '分镜头场景'] + [f'AI画面成片{i}' for i in range(1, 11)]


def sha(value):
    return hashlib.sha256(value).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(encoded(value))
        name = temp.name
    os.replace(name, path)


def cli(args, cwd, timeout=240):
    executable = shutil.which('lark-cli')
    if not executable:
        raise ValueError('lark-cli unavailable')
    result = subprocess.run([executable, 'base', *args, '--as', 'user'], cwd=cwd,
                            capture_output=True, encoding='utf-8', timeout=timeout)
    if result.returncode:
        raise ValueError('Feishu CLI failed; check local access or arguments')
    payload = json.loads(result.stdout)
    if payload.get('ok') is False:
        raise ValueError('Feishu CLI returned an error')
    return result.stdout


def refresh(config, root):
    # CLI output allowlist includes its current working directory.
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        folder = Path(temporary)
        args = ['+record-list', '--base-token', config['base_token'], '--table-id', config['table_id'],
                '--format', 'ndjson', '--output', 'records.ndjson']
        for field in FIELDS:
            args += ['--field-id', field]
        cli(args, folder)
        manifest = json.loads((folder / 'records.manifest.json').read_text(encoding='utf-8-sig'))
        if manifest.get('has_more') or manifest.get('query_context', {}).get('record_scope') != 'all_records':
            raise ValueError('Incomplete export; retain previous complete snapshot')
        records = [json.loads(line) for line in (folder / 'records.ndjson').read_text(encoding='utf-8-sig').splitlines()]
        if len(records) != manifest['records_count']:
            raise ValueError('Export count mismatch')
        shutil.copyfile(folder / 'records.ndjson', root / 'records.ndjson')
        save(root / 'records.manifest.json', manifest)


def archive(records, config, root):
    index, attachments = [], {}
    for record in records:
        rid = record['record_id']
        revision = sha(encoded(record))
        # Scope the identity to this table. Equal record values remain distinct cases.
        case_id = sha((config['base_token'] + '/' + config['table_id'] + '/' + rid).encode())[:24]
        case_root = root / 'cases' / case_id
        snapshot = case_root / (revision + '.json')
        if not snapshot.exists():
            save(snapshot, record)
        previous_file = case_root / 'latest.json'
        previous = json.loads(previous_file.read_text()) if previous_file.exists() else None
        sequence = (previous or {}).get('sequence', 0)
        changed = previous is None or previous['revision'] != revision
        if changed:
            sequence += 1
        if previous and previous['revision'] != revision:
            old = json.loads((case_root / (previous['revision'] + '.json')).read_text(encoding='utf-8'))
            changes = {k: {'before': old.get(k), 'after': record.get(k)} for k in FIELDS if old.get(k) != record.get(k)}
            save(case_root / (f'diff-{sequence:08d}-' + revision + '.json'), changes)
        if changed:
            save(case_root / 'events' / f'{sequence:08d}.json',
                 dict(sequence=sequence, before=previous['revision'] if previous else None, after=revision))
        save(previous_file, {'revision': revision, 'sequence': sequence})
        media = []
        for field in FIELDS:
            value = record.get(field)
            if not isinstance(value, list):
                continue
            for file in value:
                if not isinstance(file, dict) or not file.get('file_token'):
                    continue
                token = file['file_token']
                suffix = Path(file.get('name', '')).suffix.lower()
                if suffix not in ('.mp4', '.mov', '.png', '.jpg', '.jpeg', '.webp', '.mp3', '.wav'):
                    suffix = '.bin'
                target = root / 'media' / (sha(token.encode()) + suffix)
                role = 'result' if field.startswith('AI画面成片') else 'product' if field == '产品参考图' else 'reference'
                media.append(dict(role=role, field=field, file_token=token, path=str(target), name=file.get('name')))
                attachments[token] = dict(file_token=token, record_id=rid, path=str(target), size=file.get('size'))
        index.append(dict(case_id=case_id, record_id=rid, revision=revision,
                          parent_records=record.get('父记录', []), media=media,
                          has_prompt=bool(record.get('即梦生成提示词')),
                          prompt_result_binding='unverified', outcome='pending_review',
                          request=record.get('画面需求描述'), copy=record.get('文案修改'),
                          source_copy=record.get('视频原文案')))
    save(root / 'index.local.json', index)
    return index, list(attachments.values())


def download(file, config, root):
    target = Path(file['path'])
    receipt = target.with_suffix(target.suffix + '.receipt.json')
    if target.exists() and receipt.exists():
        data = json.loads(receipt.read_text())
        if data['sha256'] == sha(target.read_bytes()):
            return dict(status='cached')
    try:
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            folder = Path(temporary)
            partial = folder / target.name
            cli(['+record-download-attachment', '--base-token', config['base_token'],
                 '--table-id', config['table_id'], '--record-id', file['record_id'],
                 '--file-token', file['file_token'], '--output', partial.name], folder,
                timeout=max(240, min(1800, (file.get('size') or 0) / 200000)))
            if not partial.is_file() or not partial.stat().st_size:
                raise ValueError('Missing downloaded file')
            if file.get('size') is not None and partial.stat().st_size != file['size']:
                raise ValueError('Attachment size mismatch')
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(partial, target)
        save(receipt, {'sha256': sha(target.read_bytes()), 'size': target.stat().st_size})
        return dict(status='downloaded')
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return dict(status='deferred', record_id=file['record_id'])


def download_retry(file, config, root):
    result = download(file, config, root)
    for delay in (2, 5):
        if result['status'] != 'deferred':
            break
        time.sleep(delay)
        result = download(file, config, root)
    return result


def run(config_path, refresh_records=False, download_media=False):
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if config.get('enabled') is not True or not config.get('consent'):
        raise ValueError('Explicit intake consent required')
    root = Path(config['root']).resolve()
    if (root / '.git').exists() or any((p / '.git').exists() for p in root.parents):
        raise ValueError('Private intake root must be outside Git worktrees')
    root.mkdir(parents=True, exist_ok=True)
    lock = root / '.intake.lock'
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return {'status': 'busy'}
    try:
        os.close(descriptor)
        if refresh_records:
            refresh(config, root)
        records = [json.loads(line) for line in (root / 'records.ndjson').read_text(encoding='utf-8-sig').splitlines()]
        index, files = archive(records, config, root)
        results = []
        if download_media:
            if config.get('download_media') is not True:
                raise ValueError('Media download consent required')
            with ThreadPoolExecutor(max_workers=2) as pool:
                for result in pool.map(lambda f: download_retry(f, config, root), files):
                    results.append(result)
                    print(json.dumps({'media_progress': len(results), **result}), flush=True)
        report = dict(status='complete', records=len(index), attachments=len(files),
                      bytes=sum(f.get('size') or 0 for f in files),
                      available_media=sum(Path(f['path']).is_file() and Path(f['path']).with_suffix(Path(f['path']).suffix + '.receipt.json').is_file() for f in files),
                      with_prompt=sum(c['has_prompt'] for c in index),
                      results=results, review_status='pending_evidence_review')
        save(root / 'intake-status.local.json', report)
        return report
    finally:
        lock.unlink(missing_ok=True)


def link_tasks(config_path):
    """Link local analysis by source bytes; current table text never proves submission."""
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if config.get('enabled') is not True or not config.get('consent') or not config.get('tasks_root'):
        raise ValueError('Authorized tasks_root required')
    root = Path(config['root'])
    tasks = []
    for manifest_file in Path(config['tasks_root']).glob('*/evidence/manifest.json'):
        manifest = json.loads(manifest_file.read_text(encoding='utf-8-sig'))
        prompt_file = manifest_file.parent.parent / 'prompt.md'
        if manifest.get('source_sha256') and prompt_file.is_file():
            tasks.append(dict(task_path=str(manifest_file.parent.parent),
                              source_sha256=manifest['source_sha256'],
                              prompt_sha256=sha(prompt_file.read_bytes()),
                              prompt=prompt_file.read_text(encoding='utf-8-sig').replace('\r\n', '\n').strip()))
    records = {r['record_id']: r for r in (json.loads(l) for l in (root / 'records.ndjson').read_text(encoding='utf-8-sig').splitlines())}
    links = []
    for case in json.loads((root / 'index.local.json').read_text(encoding='utf-8')):
        hashes = set()
        for media in case['media']:
            path = Path(media['path'])
            receipt = path.with_suffix(path.suffix + '.receipt.json')
            if media['role'] == 'reference' and receipt.exists() and path.is_file():
                # Verify against current bytes rather than trusting an old receipt.
                hashes.add(sha(path.read_bytes()))
        table_prompt = (records[case['record_id']].get('即梦生成提示词') or '').replace('\r\n', '\n').strip()
        matches = []
        for task in tasks:
            if task['source_sha256'] in hashes:
                diff = list(difflib.unified_diff(task['prompt'].splitlines(), table_prompt.splitlines(),
                                               fromfile='local delivery', tofile='current table text'))
                difference_path = root / 'comparisons' / case['case_id'] / (task['prompt_sha256'] + '-' + sha(table_prompt.encode()) + '.json')
                save(difference_path, dict(local_prompt_sha256=task['prompt_sha256'],
                                           table_text_sha256=sha(table_prompt.encode()), diff=diff))
                matches.append({k: v for k, v in task.items() if k != 'prompt'} | dict(
                    current_table_prompt_matches=bool(table_prompt) and table_prompt == task['prompt'],
                    difference_path=str(difference_path)))
        links.append(dict(case_id=case['case_id'], record_id=case['record_id'], matches=matches,
                          submission_binding='unverified', outcome='pending_review'))
    save(root / 'task-links.local.json', links)
    return {'linked_records': sum(bool(l['matches']) for l in links), 'records': len(links)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--link-tasks', action='store_true')
    args = parser.parse_args()
    try:
        result = run(args.config, args.refresh, args.download)
        if args.link_tasks and result.get('status') == 'complete':
            result['links'] = link_tasks(args.config)
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(any(r['status'] == 'deferred' for r in result.get('results', [])))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        parser.exit(1, 'Intake stopped; inspect local configuration and CLI access.\n')


if __name__ == '__main__':
    main()
