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
    for record in records:
        data = extract(record['body'])
        if data is not None:
            key = (data['installation_id'], data['case_id'])
            old = latest.get(key)
            if old is None or (record['updated_at'], record['url']) > (old[0]['updated_at'], old[0]['url']):
                latest[key] = (record, data)
    groups = {}
    for key, (record, data) in latest.items():
        fields = data['fields']
        entries = fields.get('learning', [])
        if not isinstance(entries, list): continue
        for item in entries:
            if not isinstance(item, dict) or item.get('type') not in ('candidate_rule', 'reference_update', 'regression_case', 'tooling'):
                continue
            if not all(isinstance(item.get(k), str) and item[k].strip() for k in ('rule', 'evidence', 'limitations')):
                continue
            rule = ' '.join(item['rule'].split())
            if len(rule) > 2000: continue
            identity = hashlib.sha256(rule.encode()).hexdigest()[:16]
            group = groups.setdefault(identity, dict(rule=rule, cases={}, categories=set()))
            category = fields.get('category', 'unspecified')
            if not isinstance(category, str): category = 'unspecified'
            group['categories'].add(category)
            group['cases'][key] = dict(url=record['url'], outcome=fields.get('outcome', 'not_reported'),
                                      evidence=item['evidence'], limitations=item['limitations'])
    candidates = []
    for identity, group in sorted(groups.items()):
        cases = sorted(group['cases'].values(), key=lambda x: x['url'])
        candidates.append(dict(id=identity, proposed_rule=group['rule'], independent_cases=len(cases),
                               categories=sorted(group['categories']), evidence=cases,
                               status='needs_cross_genre_evaluation', automatically_adopted=False))
    return dict(schema_version=1, contributing_cases=len(latest), candidates=candidates,
                protected_contract=['brand_only_dialogue', 'original_shots_and_performance', 'no_overlay_text'],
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
        records.append(dict(body=issue['body'], updated_at=issue['updated_at'], url=issue['html_url']))
        for comment in pages(repo, f"issues/{issue['number']}/comments?per_page=100"):
            records.append(dict(body=comment.get('body', ''), updated_at=comment['updated_at'], url=comment['html_url']))
    return records


def publish(repo, report):
    if not report['candidates']:
        return {'status': 'no_candidates'}
    # Candidate text is inert JSON in a review-only PR, never source code or workflow input.
    content = '# 自动学习候选提案\n\n状态：待跨题材验证和维护者审核，未修改正式规则。\n\n'
    content += '审核须核对原始证据、与现有规则冲突、保留案例的新旧效果及实际生成费用授权。\n'
    content += '原文只换品牌、保留原片镜头表演、无画面叠字是固定要求，反馈不能覆盖。\n\n'
    content += '```json\n' + json.dumps(report, ensure_ascii=False, indent=2).replace('`', '\\u0060').replace('<', '\\u003c') + '\n```\n'
    fingerprint = hashlib.sha256(content.encode()).hexdigest()[:16]
    branch = 'codex/learning-' + fingerprint
    existing = api(repo, 'pulls?state=all&head=' + repo.split('/')[0] + ':' + branch)
    if existing:
        return {'status': 'existing_proposal', 'url': existing[0]['html_url']}
    branches = pages(repo, 'branches?per_page=100')
    if not any(b['name'] == branch for b in branches):
        main = api(repo, 'git/ref/heads/main')['object']['sha']
        api(repo, 'git/refs', {'ref': 'refs/heads/' + branch, 'sha': main}, 'POST')
    path = 'evolution/proposals/' + fingerprint + '.md'
    tree_sha = api(repo, 'git/ref/heads/' + branch)['object']['sha']
    tree = api(repo, 'git/trees/' + tree_sha + '?recursive=1')
    if not any(i['path'] == path for i in tree['tree']):
        api(repo, 'contents/' + path, dict(message='Add evidence-linked learning proposal', branch=branch,
            content=base64.b64encode(content.encode()).decode()), 'PUT')
    body = '自动汇总已授权案例中的候选规则。仅提交提案文档，正式 skill 未改变。\n\n合并提案不代表规则已验证；采纳需要单独实现、跨题材评价及维护者审核。'
    result = api(repo, 'pulls', dict(title='学习候选：' + str(len(report['candidates'])) + ' 条待验证规则',
                                   head=branch, base='main', body=body, draft=True), 'POST')
    return {'status': 'proposal_created', 'url': result['html_url']}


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
