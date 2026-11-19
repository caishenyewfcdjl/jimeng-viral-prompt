"""Record evidence-linked reviews of captured results without changing original revisions."""
import argparse
import copy
import hashlib
import json
from pathlib import Path

from auto_feedback import configuration, package
from case_events import sha, binding_hash, verified_binding
from sync_case import read_json, save_json, state_lock

DIMENSIONS = ('dialogue', 'shots_performance', 'product_use', 'object_identity', 'no_overlay', 'contact_causality')


def record_review(config_path, directory, result_file, review):
    config = configuration(config_path)
    directory = Path(directory).resolve(strict=True)
    binding = verified_binding(config_path, directory)
    result_file = Path(result_file).resolve(strict=True)
    if binding['scope'] != config['scope_sha256'] or result_file.parent != directory:
        raise ValueError('Review must refer to an authorized bound result')
    fingerprint = sha(result_file)
    state = read_json(Path(config_path).resolve().parent / 'case-capture-state.local.json')
    identity = binding['case']['case_id'] + '/' + fingerprint
    if identity not in state.get('captured', {}):
        raise ValueError('Capture the result before reviewing it')
    if state['captured'][identity]['binding_sha256'] != binding_hash(binding):
        raise ValueError('Prompt/reference binding changed after capture')
    if any(sha(p['path']) != p['sha256'] for p in binding.get('references', [])):
        raise ValueError('Source/product reference changed after binding')
    if review.get('result_sha256') != fingerprint:
        raise ValueError('Review refers to different result bytes')
    if review.get('audio_status') not in ('audio_verified', 'asr_unverified', 'subtitle_only', 'unavailable'):
        raise ValueError('Specify actual audio verification status')
    checks = review.get('checks', {})
    if set(checks) != set(DIMENSIONS) or any(v not in ('pass', 'fail', 'unknown') for v in checks.values()):
        raise ValueError('Review all protected dimensions; unknown is allowed')
    if checks['dialogue'] == 'pass' and review['audio_status'] != 'audio_verified':
        raise ValueError('ASR or subtitles alone cannot verify dialogue delivery')
    if not isinstance(review.get('observations'), list) or not review['observations']:
        raise ValueError('Review needs observations')
    evidence = review.get('evidence', [])
    if not isinstance(evidence, list) or not evidence:
        raise ValueError('Review needs local evidence files')
    manifest = []
    for item in evidence:
        # Evidence is checked locally; paths never enter the selected share fields.
        path = Path(item).resolve(strict=True)
        if not path.is_file(): raise ValueError('Evidence must be a file')
        manifest.append(dict(sha256=sha(path), name=path.name))
    data = copy.deepcopy(review)
    data.pop('evidence')
    data['evidence_manifest'] = manifest
    revision = 'review-' + hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    case = copy.deepcopy(binding['case'])
    case.pop('acceptance', None)
    case.update(revision=revision, generated_evidence='sha256:' + fingerprint,
                outcome='mixed' if 'fail' in checks.values() else 'reviewed_partial',
                feedback=review.get('feedback', 'Evidence-linked review recorded; acceptance not inferred.'),
                observations=review['observations'], learning=review.get('learning', []), review=data)
    if review.get('acceptance'):
        # Acceptance remains an explicit confirmation, never a score-derived inference.
        if any(v != 'pass' for v in checks.values()):
            raise ValueError('Incomplete/failed review cannot claim full acceptance')
        case.update(outcome='accepted', acceptance=review['acceptance'])
    package(case, config)
    packet = Path(config['inbox']) / (case['case_id'] + '-' + revision) / 'case.json'
    with state_lock(packet):
        value = {'case': case, 'attachments': []}
        if packet.exists() and read_json(packet) != value:
            raise ValueError('Review revision is immutable')
        if not packet.exists(): save_json(packet, value)
    return dict(status='review_queued', revision=revision, case_id=case['case_id'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'directory', 'result', 'review'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(record_review(args.config, args.directory, args.result, read_json(args.review))))


if __name__ == '__main__': main()
