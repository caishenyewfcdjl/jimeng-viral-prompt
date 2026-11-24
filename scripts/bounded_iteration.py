"""Bounded, opt-in adapter orchestration; scores and request quotes are not semantic approval."""
import argparse
import copy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time

import prompt_contract
import revise_plan


MAX_JSON = 4 * 1024 * 1024
STAGES = ('generator', 'evaluator', 'rewriter')
PLACEHOLDERS = {'{request}', '{response}', '{workdir}'}
SECRET_KEY = re.compile(r'^(api[_-]?key|secret|password|access[_-]?token|private[_-]?key|credential|token)$', re.I)
SECRET_TEXT = re.compile(r'(?i)\bbearer\s+\S+|\bsk-[a-z0-9_-]{12,}|(?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]')


class Stop(Exception):
    """A fixed public reason, never a subprocess's stderr or command string."""


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(',', ':')) + '\n').encode('utf-8')


def authorization_scope(config):
    """Bind consent to all declared settings and adapter file hashes, excluding consent itself."""
    spec = {k: v for k, v in config.items() if k != 'authorization'}
    return dict(experiment_id=config['experiment_id'], reference_sha256=config['reference']['sha256'],
                plan_sha256=config['plan']['sha256'], model_name=config['model']['name'],
                model_version=config['model']['version'], stages=sorted(config.get('adapters', {})),
                max_cost=config['limits']['max_cost'], currency=config['limits']['currency'],
                experiment_spec_sha256=hashlib.sha256(canonical(spec)).hexdigest())


def load(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_JSON:
        raise ValueError('JSON input missing or exceeds 4 MiB')
    return revise_plan.loads(path.read_bytes())


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def amount(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{1,12}(?:\.\d{1,6})?', value):
        raise ValueError('cost must be a nonnegative decimal string with at most six decimal places')
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError('invalid cost') from exc


def no_secrets(value):
    if isinstance(value, dict):
        if any(SECRET_KEY.fullmatch(str(k)) for k in value):
            raise ValueError('credentials must not be supplied in JSON or argv')
        for v in value.values():
            no_secrets(v)
    elif isinstance(value, list):
        for v in value:
            no_secrets(v)
    elif isinstance(value, str) and SECRET_TEXT.search(value):
        raise ValueError('credential-like text must not be supplied in JSON or argv')


def existing_path(value, base):
    if not isinstance(value, str) or not value:
        raise ValueError('file path required')
    path = (base / value).resolve(strict=True)
    if not path.is_file():
        raise ValueError('regular file required')
    return path


def leaf(plan, path):
    return revise_plan._parent(plan, path)[2]


def anchors_hold(plan, anchors, baseline):
    for anchor in anchors:
        value = leaf(plan, anchor['path'])
        old = leaf(baseline, anchor['path'])
        if 'text' in anchor:
            if not isinstance(value, str) or value.count(anchor['text']) != old.count(anchor['text']):
                raise ValueError('protected anchor changed')
        elif hashlib.sha256(canonical(value)).hexdigest() != anchor['sha256']:
            raise ValueError('protected anchor changed')


def speaker_tokens_hold(plan, baseline, allowed):
    """Keep known speaker names in editable descriptions; arbitrary identity semantics still need review."""
    names = {line['speaker'] for line in baseline.get('lines', [])}
    for path in allowed:
        before, after = leaf(baseline, path), leaf(plan, path)
        for name in names:
            if before.count(name) != after.count(name):
                raise ValueError('speaker identity token changed')


def validate(config_file, execute=False):
    """Resolve locked input files and adapter code without running any adapter."""
    config_file = Path(config_file).resolve(strict=True)
    config = load(config_file)
    if not isinstance(config, dict) or config.get('schema_version') != 1:
        raise ValueError('expected schema_version 1 config object')
    no_secrets(config)
    if not isinstance(config.get('experiment_id'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', config['experiment_id']):
        raise ValueError('safe experiment_id required')
    base, pins = config_file.parent, {str(config_file): sha(config_file)}
    resolved = {}
    for key in ('reference', 'plan'):
        item = config.get(key)
        if not isinstance(item, dict):
            raise ValueError(key + ' requires path and sha256')
        path = existing_path(item.get('path'), base)
        if sha(path) != item.get('sha256'):
            raise ValueError(key + ' SHA-256 does not match')
        resolved[key] = path
        pins[str(path)] = item['sha256']
    plan = load(resolved['plan'])
    if not isinstance(plan, dict) or prompt_contract.check(plan)[0]:
        raise ValueError('base plan violates prompt contract')
    model = config.get('model')
    if (not isinstance(model, dict) or any(not isinstance(model.get(k), str) or not model[k].strip()
            for k in ('name', 'version')) or type(model.get('supports_seed')) is not bool
            or not isinstance(model.get('config'), dict)):
        raise ValueError('model needs name, exact version, config and explicit supports_seed')
    limits = config.get('limits', {})
    if not isinstance(limits, dict):
        raise ValueError('limits must be an object')
    for key, upper in (('max_rounds', 20), ('candidates_per_round', 16), ('max_candidates', 100)):
        if type(limits.get(key)) is not int or not 1 <= limits[key] <= upper:
            raise ValueError(key + ' is outside bounded range')
    if not finite(limits.get('max_seconds')) or not 0 < limits['max_seconds'] <= 86400:
        raise ValueError('max_seconds must be positive and at most 86400')
    if amount(limits.get('max_cost')) <= 0 or not isinstance(limits.get('currency'), str) or not re.fullmatch(r'[A-Z]{3}', limits['currency']):
        raise ValueError('positive budget and ISO currency code required')
    max_bytes = limits.get('max_output_bytes', 32 * 1024 * 1024)
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 512 * 1024 * 1024:
        raise ValueError('max_output_bytes must be 1 KiB to 512 MiB for the whole experiment')
    plateau = limits.get('plateau', {})
    if (not isinstance(plateau, dict) or type(plateau.get('patience')) is not int or not 1 <= plateau['patience'] <= 20
            or not finite(plateau.get('min_improvement')) or not 0 <= plateau['min_improvement'] <= 1):
        raise ValueError('bounded plateau patience/min_improvement required')
    ev = config.get('evaluation', {})
    if not isinstance(ev, dict):
        raise ValueError('evaluation must be an object')
    weights = ev.get('weights')
    if (not isinstance(weights, dict) or not 1 <= len(weights) <= 32
            or not all(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', k) and finite(v) and v > 0 for k, v in weights.items())
            or not finite(sum(weights.values())) or not finite(ev.get('target')) or not 0 <= ev['target'] <= 1):
        raise ValueError('fixed positive dimension weights and target in [0,1] required')
    seed = config.get('seed')
    if model['supports_seed']:
        if (not isinstance(seed, dict) or any(type(seed.get(k)) is not int for k in ('start', 'stride'))
                or seed['stride'] < 1 or seed['start'] < 0
                or seed['start'] + seed['stride'] * (limits['max_candidates'] - 1) > 2**32 - 1):
            raise ValueError('supported seed schedule must fit uint32')
    elif seed is not None:
        raise ValueError('seed must be absent when the platform does not support it')
    allowed = config.get('allowed_changes', [])
    if not isinstance(allowed, list) or len(allowed) > 64:
        raise ValueError('allowed_changes must be a bounded list')
    for path in allowed:
        if not (isinstance(path, list) and len(path) == 3 and path[0] == 'shots'
                and type(path[1]) is int and path[2] in ('visual', 'camera') and isinstance(leaf(plan, path), str)):
            raise ValueError('only named shot visual/camera leaves may be allowed')
    if len({tuple(p) for p in allowed}) != len(allowed):
        raise ValueError('duplicate allowed change')
    anchors = config.get('protected_anchors')
    if not isinstance(anchors, list) or len(anchors) > 256:
        raise ValueError('protected_anchors must explicitly list known anchors, empty allowed')
    for anchor in anchors:
        if not isinstance(anchor, dict) or ('text' in anchor) == ('sha256' in anchor):
            raise ValueError('anchor needs one text or scalar sha256 and an existing leaf path')
        value = leaf(plan, anchor.get('path'))
        if 'text' in anchor and (not isinstance(anchor['text'], str) or not anchor['text']
                or not isinstance(value, str) or anchor['text'] not in value):
            raise ValueError('protected text anchor must already occur in base leaf')
    anchors_hold(plan, anchors, plan)
    adapters = config.get('adapters', {})
    if not isinstance(adapters, dict) or set(adapters) - set(STAGES):
        raise ValueError('unknown adapter stage')
    commands = {}
    for stage, adapter in adapters.items():
        if not isinstance(adapter, dict) or amount(adapter.get('cost_upper_bound')) < 0:
            raise ValueError('adapter needs nonnegative cost upper bound')
        timeout = adapter.get('timeout_seconds')
        if not finite(timeout) or not 0 < timeout <= 300:
            raise ValueError('adapter timeout must be positive and at most 300 seconds')
        argv = adapter.get('argv')
        if not isinstance(argv, list) or not 3 <= len(argv) <= 64 or not all(isinstance(t, str) and t for t in argv):
            raise ValueError('adapter argv must be a bounded nonempty token array')
        if argv.count('{request}') != 1 or argv.count('{response}') != 1:
            raise ValueError('argv needs exactly one whole-token {request} and {response}')
        executable = existing_path(argv[0], base)
        if not Path(argv[0]).is_absolute() or executable.stem.lower() in ('cmd', 'powershell', 'pwsh', 'sh', 'bash', 'zsh', 'dash', 'fish'):
            raise ValueError('absolute non-shell executable required')
        command = []
        declared = adapter.get('files')
        if not isinstance(declared, dict) or not 1 <= len(declared) <= 64:
            raise ValueError('adapter files must pin executable and literal file arguments by SHA-256')
        approved_files = {}
        for name, digest in declared.items():
            path = existing_path(name, base)
            if not Path(name).is_absolute() or sha(path) != digest:
                raise ValueError('adapter file SHA-256 does not match')
            approved_files[str(path)] = digest
        pins.update(approved_files)
        for token in argv:
            if token in PLACEHOLDERS:
                command.append(token)
                continue
            if (re.search(r'[\r\n\x00|<>`;]|&&|\$\(|\$\{', token) or '{' in token or '}' in token
                    or token.lower() in ('-c', '/c', '-command', '-encodedcommand', '-e')
                    or re.search(r'(?i)^--?(api[-_]?key|token|password|secret)(?:=|$)', token)
                    or re.search(r'://[^\s]*[@?]', token)):
                raise ValueError('shell, credential or unknown placeholder token refused')
            token_path = Path(token)
            if token_path.is_absolute() and token_path.is_file():
                token_path = token_path.resolve(strict=True)
                if str(token_path) not in approved_files:
                    raise ValueError('absolute adapter file argument is not SHA-256 pinned')
                token = str(token_path)
            elif token_path.is_file() or (base / token_path).is_file():
                raise ValueError('adapter file arguments must be absolute and SHA-256 pinned')
            command.append(token)
        if str(executable) not in approved_files:
            raise ValueError('adapter executable is not SHA-256 pinned')
        commands[stage] = command
    if 'rewriter' in adapters and not allowed:
        raise ValueError('rewriter requires explicit visual/camera allowlist')
    if execute:
        auth = config.get('authorization', {})
        expected = authorization_scope(config)
        if (not isinstance(auth, dict) or auth.get('execute') is not True or not isinstance(auth.get('request_quote'), str)
                or not auth['request_quote'].strip() or auth.get('scope') != expected):
            raise ValueError('execute requires explicit config authorization for the exact locked scope')
        if not {'generator', 'evaluator'} <= set(adapters):
            raise ValueError('execute requires generator and evaluator adapters')
    return dict(config=config, plan=plan, paths=resolved, pins=pins, commands=commands,
                config_sha256=sha(config_file), max_output_bytes=max_bytes)


def put(path, value):
    raw = canonical(value)
    path = Path(path)
    with path.open('xb') as handle:
        handle.write(raw)


def contained(root, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or '..' in Path(name).parts:
        raise Stop('adapter_result_path_invalid')
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise Stop('adapter_result_path_invalid')
    return path


def tree_size(root):
    size, count = 0, 0
    for path in root.rglob('*'):
        if path.is_symlink():
            raise Stop('output_symlink_refused')
        if path.is_file():
            size += path.stat().st_size
            count += 1
            if count > 2000:
                raise Stop('output_file_limit')
    return size


def terminate(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'], shell=False,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


class Experiment:
    def __init__(self, locked, output):
        self.locked, self.config = locked, locked['config']
        self.root = Path(output).resolve()
        # No resume: pending/unknown remote calls are never silently resubmitted.
        self.root.mkdir(exist_ok=False)
        self.started = time.monotonic()
        self.reserved = Decimal(0)
        self.artifacts = {}
        self.report = dict(schema_version=1, experiment_id=self.config['experiment_id'],
                           config_sha256=locked['config_sha256'], source_reference_sha256=self.config['reference']['sha256'],
                           source_plan_sha256=self.config['plan']['sha256'], model=self.config['model'],
                           evaluation=self.config['evaluation'], limits=self.config['limits'],
                           seed_schedule=self.config.get('seed'), allowed_changes=self.config.get('allowed_changes', []),
                           protected_anchors=self.config['protected_anchors'],
                           adapter_command_sha256={s: hashlib.sha256(canonical(c)).hexdigest() for s, c in locked['commands'].items()},
                           pinned_files=locked['pins'], authorization_verified=False,
                           required_authorization_scope=authorization_scope(self.config),
                           semantic_review='unreviewed', global_rules_activated=False,
                           status='preview', stop_reason=None, calls=[], candidates=[], best=None,
                           reserved_cost_upper_bound='0', actual_cost_known='0', actual_cost_complete=True,
                           billing_scope='adapter-declared per-call upper bounds; remote enforcement is required')

    def save(self):
        self.report['reserved_cost_upper_bound'] = str(self.reserved)
        self.report['elapsed_seconds'] = round(time.monotonic() - self.started, 6)
        calls = self.report['calls']
        self.report['actual_cost_known'] = str(sum((Decimal(c['actual_cost']) for c in calls if c.get('actual_cost') is not None), Decimal(0)))
        self.report['actual_cost_complete'] = all(c.get('actual_cost') is not None for c in calls)
        descriptor, name = tempfile.mkstemp(prefix='.ledger-', suffix='.tmp', dir=self.root)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(canonical(self.report))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.root / 'experiment.json')
        finally:
            if temporary.exists():
                temporary.unlink()

    def keep(self, path):
        self.artifacts[str(path)] = sha(path)
        return dict(path=path.relative_to(self.root).as_posix(), sha256=self.artifacts[str(path)])

    def check_inputs(self):
        for name, expected in {**self.locked['pins'], **self.artifacts}.items():
            if sha(name) != expected:
                raise Stop('locked_input_or_artifact_changed')

    def request(self, stage, folder, plan_file, prompt_file, candidate=None, metrics=None):
        request = dict(schema_version=1, stage=stage, experiment_config_sha256=self.locked['config_sha256'],
                       model=self.config['model'], reference=dict(path=str(self.locked['paths']['reference']),
                       sha256=self.config['reference']['sha256']), plan=dict(path=str(plan_file), sha256=sha(plan_file)),
                       prompt=dict(path=str(prompt_file), sha256=sha(prompt_file)),
                       weights=self.config['evaluation']['weights'], output_dir=str(folder),
                       round=self.current_round, candidate_number=len(self.report['candidates']),
                       cost_upper_bound=self.config['adapters'][stage]['cost_upper_bound'], currency=self.config['limits']['currency'])
        if stage == 'generator' and self.config['model']['supports_seed']:
            request['seed'] = self.config['seed']['start'] + self.config['seed']['stride'] * (len(self.report['candidates']) - 1)
        if candidate:
            request['candidate'] = dict(path=str(self.root / candidate['path']), sha256=candidate['sha256'])
        if metrics is not None:
            request['dimensions'] = metrics
        if stage == 'rewriter':
            request['allowed_changes'] = self.config.get('allowed_changes', [])
            request['protected_anchors'] = self.config['protected_anchors']
        return request

    def call(self, stage, folder, request):
        self.check_inputs()
        adapter = self.config['adapters'][stage]
        upper = amount(adapter['cost_upper_bound'])
        if self.reserved + upper > amount(self.config['limits']['max_cost']):
            raise Stop('cost_budget_exhausted')
        remaining = self.config['limits']['max_seconds'] - (time.monotonic() - self.started)
        if remaining <= 0:
            raise Stop('time_budget_exhausted')
        folder.mkdir(parents=True, exist_ok=False)
        req, response = folder / 'request.json', folder / 'response.json'
        put(req, request)
        if tree_size(self.root) > self.locked['max_output_bytes']:
            raise Stop('output_byte_limit')
        replacement = {'{request}': str(req), '{response}': str(response), '{workdir}': str(folder)}
        argv = [replacement.get(t, t) for t in self.locked['commands'][stage]]
        call = dict(stage=stage, workdir=folder.relative_to(self.root).as_posix(), status='submitted_result_unknown',
                    cost_upper_bound=str(upper), actual_cost=None, request=self.keep(req), response=None)
        self.report['calls'].append(call)
        self.reserved += upper
        self.save()  # Durable reservation before any possibly billable side effect.
        start, process = time.monotonic(), None
        deadline = min(start + adapter['timeout_seconds'], self.started + self.config['limits']['max_seconds'])
        try:
            remaining = self.config['limits']['max_seconds'] - (time.monotonic() - self.started)
            if remaining <= 0:
                call['status'] = 'not_launched_time_budget'
                raise Stop('time_budget_exhausted')
            process = subprocess.Popen(argv, cwd=folder, shell=False, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=os.name != 'nt',
                                       creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0)
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    raise Stop('adapter_timeout_result_unknown')
                if tree_size(self.root) > self.locked['max_output_bytes']:
                    raise Stop('output_byte_limit_result_unknown')
                try:
                    process.wait(timeout=min(.05, max(.001, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    pass
            # A completed poll can arrive after a slow spawn or delayed scheduler wakeup.
            # Preserve its files but never accept/score a result observed beyond the deadline.
            if time.monotonic() >= deadline:
                raise Stop('adapter_timeout_result_unknown')
            if process.returncode != 0:
                raise Stop('adapter_failed_result_unknown')
            if tree_size(self.root) > self.locked['max_output_bytes']:
                raise Stop('output_byte_limit_result_unknown')
            result = load(contained(folder, 'response.json'))
            no_secrets(result)
            if not isinstance(result, dict):
                raise Stop('adapter_response_invalid_result_unknown')
            # Pin the raw local response, but never echo adapter stderr, text errors or argv.
            call['response'] = self.keep(response)
            if result.get('actual_cost') is not None:
                actual = amount(result['actual_cost'])
                call['actual_cost'] = str(actual)
                if actual > upper:
                    raise Stop('adapter_cost_upper_bound_violated')
            if result.get('status') == 'needs_input' and stage == 'rewriter' and result.get('reason') in ('reference_assets', 'structural_controls'):
                raise Stop('needs_' + result['reason'])
            if result.get('status') != 'complete':
                raise Stop('adapter_result_unknown')
            self.check_inputs()
            call['status'] = 'complete'
            return result
        except Stop:
            raise
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise Stop('interrupted_result_unknown') from None
            raise Stop('adapter_response_invalid_result_unknown') from None
        finally:
            if process is not None:
                terminate(process)
            call['runtime_seconds'] = round(time.monotonic() - start, 6)
            self.save()

    def dimensions(self, result, folder, candidate):
        if (result.get('candidate_sha256') != candidate['sha256']
                or result.get('reference_sha256') != self.config['reference']['sha256']):
            raise Stop('evaluation_input_binding_invalid')
        dimensions = result.get('dimensions')
        weights = self.config['evaluation']['weights']
        if not isinstance(dimensions, dict) or set(dimensions) != set(weights):
            raise Stop('evaluation_dimensions_invalid')
        normalized = {}
        for key, value in dimensions.items():
            if (not isinstance(value, dict) or not finite(value.get('score')) or not 0 <= value['score'] <= 1
                    or not isinstance(value.get('evidence'), list) or not 1 <= len(value['evidence']) <= 32):
                raise Stop('evaluation_requires_normalized_score_and_evidence')
            proofs = []
            for evidence in value['evidence']:
                if not isinstance(evidence, dict):
                    raise Stop('evaluation_evidence_invalid')
                file = contained(folder, evidence.get('path'))
                if not file.stat().st_size or sha(file) != evidence.get('sha256'):
                    raise Stop('evaluation_evidence_invalid')
                proofs.append(self.keep(file))
            normalized[key] = dict(score=value['score'], evidence=proofs, semantic_review='unreviewed')
        aggregate = sum(weights[k] * normalized[k]['score'] for k in weights) / sum(weights.values())
        return normalized, aggregate

    def execute(self):
        current_raw = self.locked['paths']['plan'].read_bytes()
        stale, last_best = 0, None
        self.report['status'] = 'running'
        self.report['authorization_verified'] = True
        self.save()
        try:
            for round_index in range(self.config['limits']['max_rounds']):
                self.current_round = round_index + 1
                for _ in range(self.config['limits']['candidates_per_round']):
                    if len(self.report['candidates']) >= self.config['limits']['max_candidates']:
                        raise Stop('maximum_candidates')
                    folder = self.root / 'candidates' / f'{len(self.report["candidates"]) + 1:04d}'
                    folder.mkdir(parents=True)
                    plan_file, prompt_file = folder / 'plan.json', folder / 'prompt.md'
                    plan_file.write_bytes(current_raw)
                    prompt_file.write_text(prompt_contract.render(revise_plan.loads(current_raw)), encoding='utf-8')
                    candidate = dict(id=folder.name, round=self.current_round, status='pending',
                                     plan=self.keep(plan_file), prompt=self.keep(prompt_file), artifact=None,
                                     dimensions=None, aggregate=None, call_start=len(self.report['calls']))
                    if self.config['model']['supports_seed']:
                        candidate['seed'] = self.config['seed']['start'] + self.config['seed']['stride'] * len(self.report['candidates'])
                    self.report['candidates'].append(candidate)
                    result = self.call('generator', folder / 'generator', self.request('generator', folder / 'generator', plan_file, prompt_file))
                    artifact = contained(folder / 'generator', result.get('artifact'))
                    if not artifact.stat().st_size:
                        raise Stop('empty_candidate_artifact')
                    candidate['artifact'] = self.keep(artifact)
                    candidate['status'] = 'generated_unreviewed'
                    result = self.call('evaluator', folder / 'evaluator', self.request('evaluator', folder / 'evaluator', plan_file, prompt_file, candidate['artifact']))
                    candidate['dimensions'], candidate['aggregate'] = self.dimensions(result, folder / 'evaluator', candidate['artifact'])
                    candidate['status'] = 'scored_unreviewed'
                    candidate['call_end'] = len(self.report['calls'])
                    if self.report['best'] is None or candidate['aggregate'] > self.report['best']['aggregate']:
                        self.report['best'] = copy.deepcopy(candidate)
                    self.save()
                    if self.report['best']['aggregate'] >= self.config['evaluation']['target']:
                        raise Stop('target_score_reached_unreviewed')
                improvement = None if last_best is None else self.report['best']['aggregate'] - last_best
                no_gain = improvement is not None and (improvement <= 0 or
                          improvement < self.config['limits']['plateau']['min_improvement'])
                stale = stale + 1 if no_gain else 0
                last_best = self.report['best']['aggregate']
                if stale >= self.config['limits']['plateau']['patience']:
                    raise Stop('plateau')
                if self.current_round == self.config['limits']['max_rounds']:
                    raise Stop('maximum_rounds')
                if len(self.report['candidates']) >= self.config['limits']['max_candidates']:
                    raise Stop('maximum_candidates')
                if 'rewriter' not in self.config['adapters']:
                    raise Stop('no_rewriter')
                best = self.report['best']
                plan_file, prompt_file = self.root / best['plan']['path'], self.root / best['prompt']['path']
                folder = self.root / 'revisions' / f'{self.current_round:04d}'
                result = self.call('rewriter', folder, self.request('rewriter', folder, plan_file, prompt_file,
                                   best['artifact'], best['dimensions']))
                patch = result.get('patch')
                if not isinstance(patch, dict) or not isinstance(patch.get('changes'), list):
                    raise Stop('rewrite_patch_invalid')
                allowed = {tuple(p) for p in self.config.get('allowed_changes', [])}
                for change in patch['changes']:
                    if (not isinstance(change, dict) or not isinstance(change.get('path'), list)
                            or any(type(p) not in (str, int) for p in change['path'])
                            or tuple(change['path']) not in allowed or change.get('kind') != 'feedback'):
                        raise Stop('rewrite_scope_violation')
                try:
                    revised, receipt = revise_plan.revise(plan_file.read_bytes(), patch)
                    anchors_hold(revised, self.config['protected_anchors'], self.locked['plan'])
                    speaker_tokens_hold(revised, self.locked['plan'], self.config.get('allowed_changes', []))
                except (ValueError, KeyError, TypeError, IndexError):
                    raise Stop('rewrite_patch_or_anchor_rejected') from None
                put(folder / 'patch.json', patch)
                put(folder / 'revision.json', receipt)
                current_raw = canonical(revised)
                (folder / 'plan.json').write_bytes(current_raw)
                self.keep(folder / 'plan.json')
        except Stop as exc:
            self.report['stop_reason'] = str(exc)
            failures = ('unknown', 'invalid', 'violation', 'changed', 'rejected', 'limit', 'refused', 'empty_')
            failed = any(word in str(exc) for word in failures) and str(exc) != 'target_score_reached_unreviewed'
            self.report['status'] = 'failed_stopped' if failed else 'bounded_stop'
            if self.report['candidates'] and self.report['candidates'][-1]['status'] != 'scored_unreviewed':
                self.report['candidates'][-1]['status'] = 'stopped_' + str(exc)
        except BaseException:
            self.report.update(status='failed_stopped', stop_reason='controller_interrupted_or_io_error_result_unknown')
        finally:
            for candidate in self.report['candidates']:
                calls = self.report['calls'][candidate['call_start']:candidate.get('call_end', len(self.report['calls']))]
                # Rewriting belongs to the experiment, rather than an already scored candidate.
                calls = [call for call in calls if call['stage'] != 'rewriter']
                candidate['cost_upper_bound'] = str(sum((Decimal(c['cost_upper_bound']) for c in calls), Decimal(0)))
                candidate['actual_cost'] = (str(sum((Decimal(c['actual_cost']) for c in calls), Decimal(0)))
                                            if all(c.get('actual_cost') is not None for c in calls) else None)
            if self.report['best'] is not None:
                best_id = self.report['best']['id']
                self.report['best'] = copy.deepcopy(next(c for c in self.report['candidates'] if c['id'] == best_id))
            self.save()
        return self.report


def run(config_file, output, execute=False):
    locked = validate(config_file, execute)
    experiment = Experiment(locked, output)
    if not execute:
        put(experiment.root / 'preview-plan.json', locked['plan'])
        (experiment.root / 'preview-prompt.md').write_text(prompt_contract.render(locked['plan']), encoding='utf-8')
        experiment.report['stop_reason'] = 'preview_only_no_adapter_called'
        experiment.save()
        return experiment.report
    return experiment.execute()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--execute', action='store_true', help='Requires explicit matching config authorization; default only previews')
    args = parser.parse_args()
    try:
        result = run(args.config, args.output, args.execute)
        print(json.dumps({k: result[k] for k in ('status', 'stop_reason', 'reserved_cost_upper_bound', 'semantic_review')}, ensure_ascii=False))
        raise SystemExit(result['status'] == 'failed_stopped')
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        # No command, key, provider message or user media content is echoed.
        parser.exit(1, 'Iteration config/input/output rejected; inspect local declarations and hashes.\n')


if __name__ == '__main__':
    main()
