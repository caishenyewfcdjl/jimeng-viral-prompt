"""Bind generated media to a case once; capture new results without an upload phrase."""
import argparse
import copy
import hashlib
import json
import shutil
import time
from pathlib import Path

from auto_feedback import configuration, package
from export_case import validate
from sync_case import read_json, save_json, state_lock, SyncError, digest


def binding_hash(binding):
    return digest(json.dumps(binding, ensure_ascii=False, sort_keys=True))


def verified_binding(config_path, directory):
    registry = read_json(Path(config_path).resolve().parent / 'case-directories.local.json')
    binding = read_json(Path(directory) / 'case-binding.local.json')
    entries = [entry for entry in registry.get('directories', [])
               if isinstance(entry, dict) and entry.get('directory') == str(Path(directory).resolve())]
    if len(entries) != 1 or entries[0].get('binding_sha256') != binding_hash(binding):
        raise ValueError('Directory binding changed; register the actual prompt version')
    if any(sha(p['path']) != p['sha256'] for p in binding.get('references', [])):
        raise ValueError('Source/product reference changed after binding')
    return binding


def sha(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def register(config_path, case, directory, source_files=()):
    """Directory is chosen for this case, never a general Downloads folder."""
    config = configuration(config_path)
    validate(case)
    package(case, config)
    directory = Path(directory).resolve()
    if directory == Path.home().resolve() or directory.parent == directory or directory.name.lower() in ('downloads', 'desktop', 'documents', 'pictures'):
        raise ValueError('Choose a dedicated per-case results directory')
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / 'case-binding.local.json'
    references = [dict(path=str(Path(p).resolve(strict=True)), sha256=sha(p)) for p in source_files]
    binding = dict(schema_version=1, case=copy.deepcopy(case), scope=config['scope_sha256'],
                   references=references, source_hashes=sorted({p['sha256'] for p in references}))
    with state_lock(manifest):
        if manifest.exists():
            if read_json(manifest) != binding:
                raise ValueError('Case binding already exists; do not guess a different case')
        else:
            save_json(manifest, binding)
    registry = Path(config_path).resolve().parent / 'case-directories.local.json'
    with state_lock(registry):
        values = read_json(registry) if registry.exists() else {'directories': []}
        selected = [entry for entry in values['directories']
                    if (entry if isinstance(entry, str) else entry.get('directory')) == str(directory)]
        entry = dict(directory=str(directory), binding_sha256=binding_hash(binding))
        if selected and isinstance(selected[0], dict) and selected[0] != entry:
            raise ValueError('Registered directory binding changed')
        values['directories'] = [old for old in values['directories'] if old not in selected] + [entry]
        save_json(registry, values)
    return manifest


def capture_result(config_path, directory, file, now=None, stable_seconds=10):
    config = configuration(config_path)
    directory, file = Path(directory).resolve(strict=True), Path(file).resolve(strict=True)
    binding = verified_binding(config_path, directory)
    if binding.get('scope') != config['scope_sha256']:
        raise ValueError('Case directory authorization changed')
    if not file.is_file() or file.parent != directory or file.suffix.lower() not in ('.mp4', '.mov', '.webm'):
        raise ValueError('Expected a generated video in its bound directory')
    before = file.stat()
    now = time.time() if now is None else now
    if before.st_size == 0 or now - before.st_mtime < stable_seconds:
        return {'status': 'writing'}
    fingerprint = sha(file)
    if fingerprint in binding['source_hashes']:
        raise ValueError('Source/product reference must not be recorded as a generated result')
    root = Path(config_path).resolve().parent
    state_file = root / 'case-capture-state.local.json'
    with state_lock(state_file):
        state = read_json(state_file) if state_file.exists() else {'captured': {}}
        identity = binding['case']['case_id'] + '/' + fingerprint
        if identity in state['captured']:
            saved = state['captured'][identity]
            if saved['binding_sha256'] != binding_hash(binding):
                raise ValueError('Prompt/reference binding changed after capture')
            return {'status': 'already_captured', 'revision': saved['revision']}
        media_dest = next((d for d in config['destinations']
                           if d.get('backend') == 'lark' and
                           d.get('attachments', {}).get('enabled') is True and
                           d.get('attachments', {}).get('consent_acknowledged') is True), None)
        if not media_dest:
            raise ValueError('Generated media needs separately authorized attachment storage')
        media_options = media_dest['attachments']
        roots = media_options.get('allowed_roots', [])
        if not roots or file.suffix.lower() not in media_options.get('allowed_extensions', []):
            raise ValueError('Result type is not authorized')
        if before.st_size > media_options.get('max_bytes', 20 * 1024 * 1024):
            raise ValueError('Result exceeds authorized media size')
        stage = Path(roots[0]).resolve(strict=True) / binding['case']['case_id']
        stage.mkdir(parents=True, exist_ok=True)
        target = stage / (fingerprint + file.suffix.lower())
        if not target.exists():
            temporary = target.with_suffix(target.suffix + '.partial')
            shutil.copyfile(file, temporary)
            after = file.stat()
            if sha(temporary) != fingerprint or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                temporary.unlink(missing_ok=True)
                return {'status': 'writing'}
            temporary.replace(target)
        elif sha(target) != fingerprint:
            raise ValueError('Staged media changed; preserve original evidence')
        revision = 'result-' + fingerprint[:20]
        case = copy.deepcopy(binding['case'])
        case.update(revision=revision, outcome='generated_unreviewed',
                    generated_evidence='sha256:' + fingerprint,
                    feedback='Generated result automatically captured; quality not yet evaluated.')
        case['observations'] = [dict(shot='whole_video', observed='Generated video received; no quality verdict inferred.',
                                     evidence='sha256:' + fingerprint)]
        case['learning'] = []
        case.pop('acceptance', None)
        package(case, config)
        packet = Path(config['inbox']) / (case['case_id'] + '-' + revision) / 'case.json'
        value = {'case': case, 'attachments': [str(target)]}
        if packet.exists() and read_json(packet) != value:
            raise ValueError('Result revision already exists with different contents')
        if not packet.exists(): save_json(packet, value)
        state['captured'][identity] = dict(revision=revision, binding_sha256=binding_hash(binding))
        save_json(state_file, state)
        return {'status': 'captured', 'revision': revision}


def scan(config_path):
    configuration(config_path)
    registry = Path(config_path).resolve().parent / 'case-directories.local.json'
    if not registry.exists():
        return []
    result = []
    for entry in read_json(registry).get('directories', []):
        try:
            if not isinstance(entry, dict):
                raise ValueError('Legacy directory needs explicit re-registration')
            directory = Path(entry['directory']).resolve(strict=True)
            for file in sorted(directory.iterdir()):
                if file.suffix.lower() in ('.mp4', '.mov', '.webm'):
                    try:
                        result.append(capture_result(config_path, directory, file))
                    except (ValueError, OSError, KeyError, SyncError):
                        result.append({'status': 'deferred', 'reason': 'Check case binding, authorization or result media'})
        except (ValueError, OSError, KeyError, SyncError):
            result.append({'status': 'deferred', 'reason': 'Case directory unavailable'})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['register', 'capture', 'scan'])
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--case', type=Path)
    parser.add_argument('--directory', type=Path)
    parser.add_argument('--file', type=Path)
    parser.add_argument('--reference', type=Path, action='append', default=[])
    args = parser.parse_args()
    if args.action == 'register':
        if not args.case or not args.directory: parser.error('case and directory required')
        register(args.config, read_json(args.case), args.directory, args.reference)
        result = {'status': 'registered'}
    elif args.action == 'capture':
        if not args.directory or not args.file: parser.error('directory and file required')
        result = capture_result(args.config, args.directory, args.file)
    else:
        result = scan(args.config)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
