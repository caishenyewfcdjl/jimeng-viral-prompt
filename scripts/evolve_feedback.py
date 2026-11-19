"""Aggregate consented feedback into a review PR. Never execute or auto-adopt submitted rules."""
import argparse
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from export_case import SECRET, LOCAL_PATH

MARKER = re.compile(r'<!-- skill-feedback-v1\n(.*?)\n-->', re.S)


def extract(body):
    matches = MARKER.findall((body or '').replace('\r\n', '\n'))
    if len(matches) != 1 or len(matches[0]) > 50000:
        return None
    try:
        value = json.loads(matches[0])
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get('schema_version') != 1:
        return None
    if not all(isinstance(value.get(k), str) and re.fullmatch(r'[a-z0-9_-]{1,100}', value[k]) for k in ('case_id', 'revision', 'installation_id')):
        return None
    if not isinstance(value.get('fields'), dict) or SECRET.search(matches[0]) or LOCAL_PATH.search(matches[0]):
        return None
    return value


def aggregate(records):
    # Keep one latest contribution per case, so repeated revisions are not independent support.
    latest = {}
    history = []
    for record in records:
        data = extract(record['body'])
        if data is not None:
            history.append((record, data))
            key = (data['installation_id'], data['case_id'])
            old = latest.get(key)
            if old is None or (record['updated_at'], record['url']) > (old[0]['updated_at'], old[0]['url']):
                latest[key] = (record, data)
    groups = {}
    # Retain evidence-bearing revisions when a later raw result has no review yet.
    # Multiple revisions/results still contribute at most one independent case.
    for record, data in sorted(history, key=lambda v: (v[0]['updated_at'], v[0]['url'])):
        key = (data['installation_id'], data['case_id'])
        fields = data['fields']
        entries = fields.get('learning', [])
        if not isinstance(entries, list): continue
        for item in entries:
            if not isinstance(item, dict) or item.get('type') not in ('candidate_rule', 'reference_update', 'regression_case', 'tooling', 'withdrawal'):
                continue
            if not all(isinstance(item.get(k), str) and item[k].strip() for k in ('rule', 'evidence', 'limitations')):
                continue
            rule = ' '.join(item['rule'].split())
            if len(rule) > 2000: continue
            identity = hashlib.sha256(rule.encode()).hexdigest()[:16]
            group = groups.setdefault(identity, dict(rule=rule, cases={}))
            if item['type'] == 'withdrawal':
                group['cases'].pop(key, None)
                continue
            category = fields.get('category', 'unspecified')
            if not isinstance(category, str): category = 'unspecified'
            group['cases'][key] = dict(url=record['url'], outcome=fields.get('outcome', 'not_reported'),
                                      evidence=item['evidence'], limitations=item['limitations'], category=category)
    candidates = []
    for identity, group in sorted(groups.items()):
        cases = sorted(group['cases'].values(), key=lambda x: x['url'])
        if not cases: continue
        candidates.append(dict(id=identity, proposed_rule=group['rule'], independent_cases=len(cases),
                               categories=sorted({case['category'] for case in cases}), evidence=cases,
                               status='needs_cross_genre_evaluation', automatically_adopted=False))
    return dict(schema_version=1, contributing_cases=len(latest), candidates=candidates,
                protected_contract=['brand_only_dialogue', 'original_shots_and_performance', 'no_overlay_text', 'minimal_product_use_adaptation'],
                evidence_limit='Reports are user/agent observations. Independent video evaluation and maintainer approval required.')


def api(repo, suffix, payload=None, method=None):
    cmd = ['gh', 'api', f'repos/{repo}/{suffix}']
    if method: cmd += ['--method', method]
    if payload is not None: cmd += ['--input', '-']
    proc = subprocess.run(cmd, input=json.dumps(payload).encode() if payload is not None else None,
                          capture_output=True, timeout=120)
    if proc.returncode: raise RuntimeError('GitHub request failed; check permissions (response withheld)')
    return json.loads(proc.stdout)


def pages(repo, suffix):
    cmd = ['gh', 'api', f'repos/{repo}/{suffix}', '--paginate', '--slurp']
    proc = subprocess.run(cmd, capture_output=True, timeout=120)
    if proc.returncode: raise RuntimeError('GitHub read failed')
    return [item for page in json.loads(proc.stdout) for item in page]


def collect(repo):
    records = []
    for issue in pages(repo, 'issues?state=open&per_page=100'):
        if 'pull_request' in issue or not extract(issue.get('body')): continue
        # Revisions are immutable messages. Issue.updated_at also changes on new
        # comments and would incorrectly make the original body a newer event.
        records.append(dict(body=issue['body'], updated_at=issue['created_at'], url=issue['html_url']))
        for comment in pages(repo, f"issues/{issue['number']}/comments?per_page=100"):
            records.append(dict(body=comment.get('body', ''), updated_at=comment['created_at'], url=comment['html_url']))
    return records


def retire_legacy_proposals(repo):
    legacy_body = '自动汇总已授权案例中的候选规则。仅提交提案文档，正式 skill 未改变。\n\n合并提案不代表规则已验证；采纳需要单独实现、跨题材评价及维护者审核。'
    retired = []
    for old in pages(repo, 'pulls?state=open&per_page=100'):
        if (old.get('draft') is True and re.fullmatch(r'codex/learning-[a-f0-9]{16}', old.get('head', {}).get('ref', ''))
                and old.get('body') == legacy_body):
            api(repo, 'pulls/' + str(old['number']), dict(state='closed'), 'PATCH')
            retired.append(old['number'])
    return retired


def publish(repo, report):
    branch = 'codex/learning-inbox'
    existing = api(repo, 'pulls?state=open&head=' + repo.split('/')[0] + ':' + branch)
    if not report['candidates']:
        for old in existing:
            if old.get('draft') is True and '<!-- skill-learning-rolling-v1 -->' in (old.get('body') or ''):
                api(repo, 'pulls/' + str(old['number']), dict(state='closed'), 'PATCH')
        return {'status': 'no_candidates', 'retired': retire_legacy_proposals(repo)}
    # Candidate text is inert JSON in a review-only PR, never source code or workflow input.
    content = '# 自动学习候选提案\n\n状态：待跨题材验证和维护者审核，未修改正式规则。\n\n'
    content += '审核须核对原始证据、与现有规则冲突、保留案例的新旧效果及实际生成费用授权。\n'
    content += '原文只换品牌、保留原片镜头表演、无画面叠字是固定要求，反馈不能覆盖。\n\n'
    content += '```json\n' + json.dumps(report, ensure_ascii=False, indent=2).replace('`', '\\u0060').replace('<', '\\u003c') + '\n```\n'
    branches = pages(repo, 'branches?per_page=100')
    if not any(b['name'] == branch for b in branches):
        main = api(repo, 'git/ref/heads/main')['object']['sha']
        api(repo, 'git/refs', {'ref': 'refs/heads/' + branch, 'sha': main}, 'POST')
    path = 'evolution/proposals/current.md'
    tree_sha = api(repo, 'git/ref/heads/' + branch)['object']['sha']
    tree_id = api(repo, 'git/commits/' + tree_sha)['tree']['sha']
    tree = api(repo, 'git/trees/' + tree_id + '?recursive=1')
    previous = next((i for i in tree['tree'] if i['path'] == path), None)
    encoded = content.encode('utf-8')
    blob_sha = hashlib.sha1(b'blob ' + str(len(encoded)).encode() + b'\0' + encoded).hexdigest()
    changed = previous is None or previous['sha'] != blob_sha
    if changed:
        payload = dict(message='Update evidence-linked learning proposal', branch=branch,
                       content=base64.b64encode(encoded).decode())
        if previous: payload['sha'] = previous['sha']
        api(repo, 'contents/' + path, payload, 'PUT')
    body = '自动汇总已授权案例中的候选规则。仅提交提案文档，正式 skill 未改变。\n\n合并提案不代表规则已验证；采纳需要单独实现、跨题材评价及维护者审核。\n\n<!-- skill-learning-rolling-v1 -->'
    title = '学习候选：' + str(len(report['candidates'])) + ' 条待验证规则'
    if existing:
        result = existing[0]
        if result.get('title') != title:
            api(repo, 'pulls/' + str(result['number']), dict(title=title), 'PATCH')
    else:
        result = api(repo, 'pulls', dict(title=title, head=branch, base='main', body=body, draft=True), 'POST')
    # Retire only unchanged legacy drafts created by this script, never arbitrary PRs.
    retired = retire_legacy_proposals(repo)
    return {'status': 'proposal_updated' if changed else 'existing_proposal', 'url': result['html_url'], 'retired': retired}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository): parser.error('Invalid repository')
    report = aggregate(collect(args.repository))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(publish(args.repository, report) if args.publish else {'candidates': len(report['candidates'])}))


if __name__ == '__main__':
    main()
