"""Agent-reviewed source versus initial observations. No remote inference or approval."""
from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path
import tempfile

from revise_plan import loads
import prompt_contract as pc


def fingerprint(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode()).hexdigest()


def read(path):
    return loads(Path(path).read_bytes())


def require(ok, detail):
    if not ok:
        raise ValueError('agent_review: ' + detail)


def write(path, data):
    with path.open('x', encoding='utf-8', newline='\n') as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)


def fields(data):
    """Stable keys across added/removed observations. Exclude non-emitted guesses."""
    rows = {'setup': data['setup']}
    for kind, columns in (
        ('shots', 'start end anchors details fact_ids'),
        ('facts', 'shot_id role start end text status'),
        ('assets', 'slot kind role description evidence_id'),
        ('lines', 'speaker text start end visibility delivery speech_by_shot performance'),
    ):
        for item in data.get(kind, []):
            if kind == 'facts' and item['status'] not in ('observed', 'user_requested'):
                continue
            key = kind + '/' + item['id']
            require(key not in rows and '/' not in item['id'], 'duplicate or ambiguous key ' + key)
            rows[key] = {k: item[k] for k in columns.split() if k in item}
    return rows


def changes(before, after):
    diff = []
    for key in sorted(before.keys() | after.keys()):
        if key not in before or key not in after:
            diff.append(dict(target=key, kind='omission' if key in after else 'unsupported',
                             before=before.get(key), after=after.get(key)))
            continue
        a, b = before[key], after[key]
        if a == b:
            continue
        for name in sorted(a.keys() | b.keys()) if isinstance(a, dict) else ['']:
            left, right = (a.get(name), b.get(name)) if name else (a, b)
            if left != right:
                kind = {'start': 'timing', 'end': 'timing', 'details': 'contact_or_entry',
                        'speaker': 'speaker', 'visibility': 'lip_sync', 'performance': 'performance',
                        'delivery': 'tone', 'anchors': 'action_order', 'fact_ids': 'action_order'}.get(name, 'content')
                diff.append(dict(target=key, field=name, kind=kind, before=left, after=right))
    return diff


def quote(base, evidence, row):
    ev = evidence.get(row.get('request_id'), {})
    require(ev.get('channel') == 'request', 'missing request evidence')
    path = base / ev['path']
    words = row.get('quote')
    require(fingerprint(path) == ev['sha256'] and isinstance(words, str) and words.strip()
            and words in path.read_text(encoding='utf-8-sig'), 'unverified user instruction')


def quoted_change(before, after, words):
    """A real request file alone does not authorize an unrelated substitution."""
    if isinstance(after, list) and isinstance(before, list):
        return all(x in before or x in words for x in after) and any(x in words for x in after)
    if not isinstance(after, str) or not isinstance(before, str):
        return False
    # Ignore a retained field label or context around the requested replacement.
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    end = 0
    while (end < min(len(before), len(after)) - start
           and before[-1-end] == after[-1-end]):
        end += 1
    delta = after[start:len(after)-end].strip()
    return bool(delta and delta in words) or (not delta and before[start:len(before)-end] in words)


def confirm_target(result, current, evidence, base):
    quote(base, evidence, result)
    key, words = result['target'], result['quote'].strip()
    require(key in current and current[key] == result['locked'], 'confirmed content changed')
    item = current[key]
    if isinstance(item, dict):
        parts = [item.get(k) for k in ('text', 'speaker', 'delivery', 'description')]
        parts += item.get('anchors', [])
    else:
        parts = [item]
    require(any(isinstance(p, str) and p.strip() and (words in p or p in words) for p in parts),
            'confirmation does not identify affected content')


def apply_edits(reference, edits, base):
    """Scoped exceptions only. Each edit addresses an exact existing leaf."""
    data = deepcopy(reference)
    ev = {e['id']: e for e in data['evidence']}
    locked = set()
    for edit in edits:
        quote(base, ev, edit)
        target = edit['target']
        field = edit['field']
        require((target, field) not in locked, 'duplicate override')
        locked.add((target, field))
        if target == 'setup' and field == 'setup':
            item = data
        else:
            group, name = target.split('/', 1)
            allowed = {'facts': ('text',), 'assets': ('description',),
                       'lines': ('text', 'speaker', 'delivery'), 'shots': ('anchors',)}
            require(field in allowed.get(group, ()), 'unsupported edit scope')
            item = next((i for i in data[group] if i['id'] == name), {})
        require(field in item and item[field] == edit['before'] and edit['after'] != edit['before'],
                'stale edit ' + target)
        require(quoted_change(item[field], edit['after'], edit['quote']),
                'unrelated user instruction for ' + target)
        item[field] = edit['after']
    if any(t.startswith('lines/') and f == 'text' for t, f in locked):
        data['authoritative_copy'] = ''.join(line['text'] for line in data['lines'])
    return data


def resolve(source, report, review, issues, data, base, video, output):
    """Return a pending report or clear only individually resolved questions."""
    evidence = {e['id']: e for e in data['evidence']}
    windows, open_items, ask = [], [], []
    answers = review.get('resolutions', {})
    current = fields(data)
    for q in issues:
        require(isinstance(q, dict) and isinstance(q.get('question'), str) and q['question'].strip()
                and isinstance(q.get('next_evidence'), str) and q['next_evidence'].strip()
                and type(q.get('critical', True)) is bool
                and any(s['id'] == q['shot_id'] and s['start'] <= q['start'] <= q['end']
                        and q['start'] <= s['end'] and q['end'] <= source['duration']
                        for s in [*source['shots'], *data['shots']]), 'bad focus time or shot')
        qid = signature(q)
        result = answers.get(qid, {})
        if not result:
            center = (q['start'] + q['end']) / 2
            radius = min(1.5, max(.65, (q['end'] - q['start']) / 2))
            a, b = max(0, center - radius), min(source['duration'], center + radius)
            if b > a + 3:
                b = a + 3
            require(0 <= q['start'] <= q['end'] <= source['duration'] and a < b, 'bad focus time')
            windows.append(dict(id=qid, start=a, end=b))
            open_items.append(dict(id=qid, issue=q))
            continue
        status = result.get('status')
        require(isinstance(result.get('finding'), str) and result['finding'].strip(),
                'record the recheck finding')
        if status == 'ask':
            folder = (base / result['focus']).resolve()
            receipt = read(folder / 'focus.json')
            row = next((w for w in receipt['windows'] if w['id'] == qid), None)
            require(receipt['source_sha256'] == report['source_sha256'] and row, 'wrong focus evidence')
            proof = read(folder / 'binding.json')
            require(proof['draft'] == report['draft_sha256'] and 'focus.json' in proof['files']
                    and row['sheet'] in proof['files'] and (not row.get('audio') or row['audio'] in proof['files'])
                    and all(Path(k).name == k and fingerprint(folder / k) == v
                            for k, v in proof['files'].items()), 'stale focus result')
            options = result['options']
            require(q.get('critical', True) is True and isinstance(options, list)
                    and all(isinstance(x, str) and x.strip() for x in options)
                    and len(set(options)) >= 2, 'ask only critical questions with distinct options')
            ask.append(dict(id=qid, issue=q, finding=result['finding'], options=options,
                            sheet=str(folder / row['sheet']),
                            audio=str(folder / row['audio']) if row.get('audio') else None))
        elif status == 'minor':
            key = q.get('target', '')
            fact = next((f for f in data['facts'] + source['facts'] if key == 'facts/' + f['id']), {})
            require(q.get('critical', True) is False and not key.startswith(('lines/', 'shots/', 'assets/'))
                    and fact.get('role') not in ('action', 'camera', 'sound', 'initial', 'ending')
                    and fact.get('id') not in source.get('required_anchors', []),
                    'cannot skip critical uncertainty')
        elif status in ('agent', 'confirmed'):
            if status == 'confirmed':
                confirm_target(result, current, evidence, base)
            target = result['target']
            require(not q.get('target') or q['target'] == target, 'wrong resolution target')
            require(target in current and result['locked'] == current[target],
                    'resolution drift: update the affected observation')
            item = current[target]
            group = target.split('/')[0]
            if group in ('shots', 'facts', 'lines'):
                require(item['start'] <= q['end'] and q['start'] <= item['end']
                        and (group != 'facts' or item['shot_id'] == q['shot_id'])
                        and (group != 'shots' or target == 'shots/' + q['shot_id'])
                        and (group != 'lines' or q['shot_id'] in item['visibility']),
                        'resolution outside affected shot or time')
            else:
                require(q.get('target') == target, 'bind global question to its target')
        else:
            raise ValueError('agent_review: unhandled resolution')
        report['decisions'][qid] = result
    if not windows and not ask:
        data['open_questions'] = []
        return
    # Finish all machine work before surfacing any questions. Never publish a partial prompt.
    report.update(status='agent_recheck' if windows else 'ask_user', pending=open_items,
                  questions=[] if windows else ask)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / 'pending'
        folder.mkdir()
        if windows:
            from audit_focus import prepare
            focus = folder / 'focus'
            bundle = prepare(video, windows[:24], focus)
            report['focused'] = [w['id'] for w in windows[:24]]
            require(bundle['source_sha256'] == report['source_sha256'], 'video changed during recheck')
            write(focus / 'binding.json', dict(draft=report['draft_sha256'],
                  files={p.name: fingerprint(p) for p in focus.iterdir() if p.is_file()}))
        write(folder / 'audit.json', report)
        folder.rename(output)
    return report


def verify_media(manifest_path, review, data):
    manifest = read(manifest_path)
    video = Path(manifest['source']).resolve()
    require(manifest['status'] == 'evidence_ready' and
            fingerprint(video) == manifest['source_sha256'] == review['source_sha256'],
            're-read matching original video')
    require(abs(manifest['duration'] - data['duration']) <= .05, 'source duration mismatch')
    require(review.get('visual_review') == 'independent_source', 'independent visual pass required')
    if manifest.get('audio_file'):
        audio = manifest_path.parent / manifest['audio_file']
        require(fingerprint(audio) == manifest['audio_sha256'] and
                review.get('audio_review') == 'listened', 'listen to the matching soundtrack')
    else:
        require(manifest.get('audio_status') == review.get('audio_review') == 'no_audio',
                'missing soundtrack evidence')
        require(not data['lines'] and not any(f['role'] == 'sound' and f['status'] == 'observed'
                                             for f in data['facts']), 'silent source cannot verify speech')
    # The camera proof must really use frames indexed by the named extraction(s).
    frames = set()
    for path in [manifest_path] + [manifest_path.parent / p for p in review.get('extra_frames', [])]:
        doc = read(path)
        require(doc['status'] == 'evidence_ready' and doc['source_sha256'] == review['source_sha256'],
                'different source in extra frames')
        frames.update((f['sha256'], round(f['time'], 5)) for f in doc['frames'])
    # A full file can be cited at a shot-local interval. Uploaded references
    # are not source observations unless also used to support a fact.
    used = {eid for fact in data['facts'] if fact['status'] == 'observed'
            for eid in fact.get('evidence_ids', [])}
    uploads = {asset['evidence_id'] for asset in data.get('assets', [])}
    for ev in data['evidence']:
        if ev['id'] in uploads - used:
            continue
        if ev['channel'] == 'audio':
            require(manifest.get('audio_file') and ev['sha256'] == manifest['audio_sha256'],
                    'unmatched source audio ' + ev['id'] + ': cite manifest audio with source interval')
        if ev['channel'] == 'clip':
            require(ev['sha256'] == manifest['source_sha256'],
                    'unmatched source clip ' + ev['id'] + ': cite original with source interval')
        if ev['channel'] == 'frame':
            require((ev['sha256'], round(ev['start'], 5)) in frames, 'unmatched frame ' + ev['id'])
    return video


def preflight(source, audit_file, output, check):
    """A separate agent observation pass supplies semantic judgments, never the renderer."""
    base = source.parent
    draft = read(source)
    review = read(audit_file)
    require(review.get('draft_sha256') == fingerprint(source), 'audit bound to a different draft')
    reference = review['reference']
    video = verify_media(base / review['manifest'], review, reference)
    for name in ('delivery', 'reference_mode', 'max_duration_seconds', 'preserve_timing',
                 'director_contract', 'detail_contract'):
        require(draft.get(name) == reference.get(name), 'do not change ' + name)
    require(draft['duration'] == reference['duration'], 'do not retime the review')
    data = apply_edits(reference, review.get('edits', []), base)
    report = dict(status='agent_review', draft_sha256=review['draft_sha256'],
                  source_sha256=review['source_sha256'], review_sha256=fingerprint(audit_file),
                  decisions={}, corrections=[], warnings=[], questions=[])
    # Carry forward unresolved items from BOTH passes, including missing audio verification.
    gaps = [*draft.get('open_questions', []), *reference.get('open_questions', [])]
    for line in reference['lines']:
        if line.get('audio_status') != 'audio_verified':
            gaps.append(dict(shot_id=next(iter(line['visibility'])), start=line['start'], end=line['end'],
                             question='核对原声说话人、台词及音量 ' + line['id'], next_evidence='回听原声',
                             target='lines/' + line['id']))
    reviewed_ids = {f['id'] for f in reference['facts']}
    missing = [f for f in draft['facts'] if f['id'] not in reviewed_ids]
    for f in [*reference['facts'], *missing]:
        if f['status'] in ('inferred', 'unknown'):
            gaps.append(dict(shot_id=f['shot_id'], start=f['start'], end=f['end'],
                             question=f['text'], next_evidence='复查未证实事实 ' + f['id'],
                             critical=f.get('critical', True), target='facts/' + f['id']))
    issues = list({signature(q): q for q in gaps}.values())
    if resolve(draft, report, review, issues, data, base, video, output):
        return None, report
    require(not data['lines'] or data.get('performance_contract') == 1, 'performance review required')
    for line in data['lines']:
        if line['audio_status'] != 'audio_verified':
            require(any(decision.get('target') == 'lines/' + line['id']
                        and decision['status'] == 'confirmed' for decision in report['decisions'].values()),
                    'recheck the line and mark audio_verified only after listening')
    for key, resolution in review.get('resolutions', {}).items():
        if resolution['status'] == 'confirmed' and key not in report['decisions']:
            confirm_target(resolution, fields(data), {e['id']: e for e in data['evidence']}, base)

    require(all(key in report['decisions'] or result['status'] == 'confirmed'
                for key, result in review.get('resolutions', {}).items()),
            'remove stale Agent decisions when the source issue is resolved')
    # Optional details may be omitted, but never replace an unknown event with a guess.
    if any(f['status'] in ('unknown', 'inferred') and f.get('critical', True) for f in data['facts']):
        raise ValueError('agent_review: resolve critical unknown facts in the reviewed record')
    require(set(draft.get('required_anchors', [])) <= set(data.get('required_anchors', [])),
            'lost required anchors')
    for line in draft.get('lines', []):
        locked = [b for b in line.get('performance', []) if b.get('basis') == 'user_direction']
        if locked:
            actual = next((l for l in data['lines'] if l['id'] == line['id']), {})
            require(line['speaker'] == actual.get('speaker') and
                    locked == [b for b in actual.get('performance', []) if b.get('basis') == 'user_direction'],
                    'changed user-directed performance ' + line['id'])
    require([a['id'] for a in data.get('assets', [])] == [a['id'] for a in draft.get('assets', [])],
            'reference uploads changed')
    for asset, old in zip(data.get('assets', []), draft.get('assets', [])):
        for key in ('slot', 'role', 'kind', 'evidence_id'):
            require(asset[key] == old[key], 'reference binding changed')
        def asset_hash(doc):
            return next((e['sha256'] for e in doc['evidence'] if e['id'] == asset['evidence_id']), None)
        require(asset_hash(draft) == asset_hash(data), 'product reference changed')
    # The user's copy and previously approved replacements cannot be silently overwritten.
    if data['authoritative_copy'] != draft['authoritative_copy']:
        # Only a first-pass transcription (never approved copy) may be repaired from audio.
        require(draft.get('copy_origin') == 'source_transcript' and
                not any(e['target'].startswith('lines/') for e in review.get('edits', []))
                and all(l['audio_status'] == 'audio_verified' for l in data['lines'])
                and data['lines'] and review.get('transcript_recheck', '').strip(),
                'reconcile locked copy before changing words')
        report['transcript_recheck'] = review['transcript_recheck']
    before, after = fields(draft), fields(data)
    for f in data['facts']:
        if f['status'] == 'user_requested':
            ev = {e['id']: e for e in data['evidence'] if e['id'] in f['evidence_ids']}
            request = next((k for k, item in ev.items() if item['channel'] == 'request'), None)
            quote(base, ev, dict(request_id=request, quote=f.get('request_quote')))
    for f in draft['facts']:
        if f['status'] == 'user_requested':
            key = 'facts/' + f['id']
            require(before[key] == after.get(key), 'changed approved fact ' + key)
    # A second pass may legitimately refute a sound or a cut. Require an
    # explicit, scoped explanation before erasing an earlier observation.
    dropped = {k for k in before.keys() - after.keys()
               if k.startswith(('shots/', 'lines/')) or before[k].get('role') == 'sound'}
    for shot in draft['shots']:
        key = 'shots/' + shot['id']
        old = shot.get('details', {}).get('contacts', [])
        new = after.get(key, {}).get('details', {}).get('contacts', [])
        if len(new) < len(old) or sum(bool(c.get('sound')) for c in new) < sum(bool(c.get('sound')) for c in old):
            dropped.add(key)
    rechecks = review.get('rechecks', {})
    require(all(isinstance(rechecks.get(k), str) and rechecks[k].strip() for k in dropped),
            'recheck missing events against original ' + ', '.join(sorted(dropped)))
    report['rechecks'] = {k: rechecks[k] for k in sorted(dropped)}
    errors, warnings = check(data, base)
    require(not errors, '\n'.join(errors))
    report.update(corrections=changes(before, after), warnings=warnings,
                  reviewed_shots=len(data['shots']), reviewed_lines=len(data['lines']),
                  authorized_edits=review.get('edits', []))
    if review.get('continuity'):
        continuity = read(base / review['continuity'])
        require(not pc.direction_conflict(continuity), 'conflicting subtitle instruction in continuity')
        report['continuity_sha256'] = continuity_signature(continuity)
    return data, report


def start_review(source, output):
    """Give the Agent a blind pass to fill, without prefilling answers from the draft."""
    output.mkdir(parents=True, exist_ok=False)
    write(output / 'audit-template.json', dict(draft_sha256=fingerprint(source),
          manifest='', source_sha256='', visual_review='', audio_review='', reference={},
          edits=[], resolutions={}, rechecks={}, continuity=''))
    return dict(status='agent_review', warnings=['Agent 请独立回看原片并复听，完成 references/source-audit.md，用户无需填表。'])


def continuity_signature(data):
    # Base hash is attached after compilation. An actual continuation frame
    # may replace the proposed anchor after the preceding take is rendered.
    stable = deepcopy(data)
    stable.pop('base_sha256', None)
    for edge in stable.get('boundaries', []):
        edge.pop('anchor', None)
    return signature(stable)


def seal(plan):
    return signature({k: v for k, v in plan.items() if k != 'source_audit'})


def verify_plan(plan):
    if 'source_audit' in plan:
        require(isinstance(plan['source_audit'], dict) and not plan['source_audit'].get('pending'),
                'revision requires renewed source comparison')
        require(plan['source_audit'].get('plan_sha256') == seal(plan), 'plan changed, repeat source comparison')


def final_check(plan, prompt):
    """Only inspect actual clipboard content, after length budgeting and time adaptation."""
    errors, _ = pc.check_delivery(plan, prompt)
    require(not errors, 'final text drift ' + str(errors[:1]))
    require(pc.units(prompt) <= pc.PROMPT_LIMIT and prompt.startswith(pc.NO_TEXT), 'prefix or length drift')
    return dict(units=pc.units(prompt), sha256=hashlib.sha256(prompt.encode()).hexdigest())


def verify_split(source, takes, receipt):
    """Recheck source anchors, speaker identity and point events even across internal cuts."""
    verify_plan(source)
    if 'source_audit' not in source:
        return
    scale = receipt.get('timing_scale', 1)
    for old in source['shots']:
        pieces = [(shot, row) for take, row in zip(takes, receipt['segments'])
                  for shot in take['shots'] if shot['id'] == old['id']]
        require([a for part, _ in pieces for a in part.get('anchors', [])] == old.get('anchors', []),
                'lost or repeated action ' + old['id'])
        def hits(shot, start, ratio):
            return [(round(float(t) / ratio + start, 4), cue) for t, cue in
                    re.findall(r'\(([\d.]+)–\1s\) (接触瞬间，无额外拟音|接触与现场声同步)', shot['visual'])]
        require([item for part, row in pieces for item in hits(part, row['source_start'], scale)]
                == hits(old, 0, 1), 'contact lost or moved ' + old['id'])
    def speech(plans):
        return [(l['id'], l['speaker'], l['text'], l['visibility']) for p in plans for l in p['lines']]
    require(speech([source]) == speech(takes), 'speech drift across takes')
    receipt['source_audit'] = dict(source['source_audit'], prompts=[final_check(t, pc.render(t)) for t in takes])
