"""Register and run the P2e budget-policy development probe, never rewrite P2b."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import random
import time
from score_parts.agent import run
from score_parts.agent_tools import sha, write_json
from score_parts.benchmark import oracle
from score_parts.dataset import runtime_identity, validate_dataset
from score_parts.diagnostics import STRATA, run_metrics
from score_parts.model_adapter import APIController
from p2e_specs import SPECS, validate_specs


def schedule(tasks, spec):
    rng = random.Random(20261125)
    ordered = sorted(tasks, key=lambda t: t['id'])
    rng.shuffle(ordered)
    cells = []
    for repeat in range(spec['repeats']):
        for task in ordered:
            conditions = list(spec['conditions'])
            rng.shuffle(conditions)
            for condition in conditions:
                cells.append({'task_id': task['id'], 'repeat': repeat, 'condition': condition})
    return cells


def code_hashes():
    files = [Path('tools/run_p2e.py'), Path('tools/supervise_p2e.py'), Path('tools/p2e_specs.py'), Path('tools/audit_p2e.py'), Path('tools/cost_ledger.py'), Path('tools/diagnose_p2e.py'), Path('tools/summarize_p2e.py')]
    return {str(p): sha(p) for p in files}


def register(output):
    validate_specs()
    spec = json.loads((SPECS / 'experiment.json').read_text(encoding='utf-8'))
    data = Path(spec['base_dataset'])
    base = validate_dataset(data, check_runtime=False)
    if base['freeze_sha256'] != spec['base_freeze_sha256']:
        raise ValueError('Base dataset changed')
    tasks = [t for t in json.loads((data / 'tasks.json').read_text(encoding='utf-8')) if t['split'] == spec['split']]
    cells = schedule(tasks, spec)
    if len(cells) != spec['cells']:
        raise ValueError('Registered cell count differs')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    registration = {'schema_version': 1, 'classification': spec['classification'],
                    'spec_freeze_sha256': sha(SPECS / 'freeze.json'), 'spec': spec,
                    'projection_spec_sha256': sha(SPECS / 'projection.json'),
                    'runtime': runtime_identity(), 'scripts': code_hashes(),
                    'base_dataset': base, 'schedule': cells,
                    'created_unix': time.time(), 'output': str(output.resolve())}
    write_json(output / 'registration.json', registration)
    return registration


def validate_registration(path):
    validate_specs()
    reg = json.loads(Path(path).read_text(encoding='utf-8'))
    if reg['spec'] != json.loads((SPECS / 'experiment.json').read_text(encoding='utf-8')):
        raise ValueError('Registered experiment differs from frozen specification')
    if reg['projection_spec_sha256'] != sha(SPECS / 'projection.json'):
        raise ValueError('Registered state schema differs from frozen specification')
    if reg['spec_freeze_sha256'] != sha(SPECS / 'freeze.json'):
        raise ValueError('Registered specifications changed')
    if reg['runtime'] != runtime_identity() or reg['scripts'] != code_hashes():
        raise ValueError('Registered runtime or analysis scripts changed')
    current = validate_dataset(reg['spec']['base_dataset'], check_runtime=False)
    if current['freeze_sha256'] != reg['base_dataset']['freeze_sha256']:
        raise ValueError('Registered data changed')
    tasks = [t for t in json.loads((Path(reg['spec']['base_dataset']) / 'tasks.json').read_text(encoding='utf-8'))
             if t['split'] == reg['spec']['split']]
    if reg['schedule'] != schedule(tasks, reg['spec']):
        raise ValueError('Registered schedule changed')
    return reg, tasks


def execute_cell(payload):
    task, cell, reg, registration_sha256 = payload
    if runtime_identity() != reg['runtime']:
        raise ValueError('Worker runtime drift')
    adapter = APIController()
    if adapter.configuration != reg['spec']['model_configuration']:
        raise ValueError('Worker model configuration drift')
    condition = cell['condition']
    cell_id = f"{cell['task_id']}-{condition['id']}-{cell['repeat']}"
    folder = Path(reg['output']) / 'runs' / cell_id
    data = Path(reg['spec']['base_dataset'])
    receipt = run(data / task['source'], task['part_id'], folder, controller='agent',
                  skill_mode=condition['skill_mode'], adapter=adapter, max_pages=task['max_pages'],
                  initial_layout=task['initial_layout'], variant=reg['spec']['description'],
                  token_budget=reg['spec']['token_caps'][condition['budget_mode']], load_policy=reg['spec']['load_policy'],
                  context_mode=condition['context_mode'], projection_spec_sha256=reg['projection_spec_sha256'],
                  task_id=task['id'], repeat=cell['repeat'], tool_visibility='preloaded',
                  budget_mode=condition['budget_mode'], cost_limit_usd=reg['spec']['cost_limit_usd'],
                  prices=reg['spec']['prices'], raw_safety_tokens=reg['spec']['raw_safety_tokens'])
    events = [json.loads(x) for x in (folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
    metrics = run_metrics(events, max_pages=task['max_pages'])
    result = {'task_id': task['id'], 'repeat': cell['repeat'], 'arm': condition['id'],
              'context_mode': condition['context_mode'], 'skill_mode': condition['skill_mode'],
              'budget_mode': condition['budget_mode'], 'termination_detail': receipt['termination_detail'], 'cost_usd': receipt['cost_usd'],
              'family': task['family'], 'difficulty': task['difficulty'], 'stratum': STRATA[task['difficulty']],
              'success': oracle(task, data, receipt, folder), 'stop_reason': receipt['stop_reason'],
              'termination_kind': receipt['termination_kind'], 'hard_pass': receipt['hard_pass'],
              'geometric_pass': receipt['geometric_pass'], 'usage': receipt['usage'],
              'usage_complete': receipt['usage_complete'], 'wall_ms': receipt['wall_ms'],
              'domain_calls': receipt['domain_calls'], 'controller_calls': receipt['controller_calls'],
              'receipt_sha256': sha(folder / 'receipt.json'), 'registration_sha256': registration_sha256,
              'run_dir': str(folder), **metrics}
    write_json(folder / 'diagnostic-result.json', result)
    return result


def execute(registration, workers):
    reg, tasks = validate_registration(registration)
    if not 1 <= workers <= 4:
        raise ValueError('Workers must be 1..4')
    # Validate configuration before allocating the exclusive start marker or any model request.
    adapter = APIController()
    if adapter.configuration != reg['spec']['model_configuration']:
        raise ValueError('Model configuration differs from registration')
    output = Path(reg['output'])
    with (output / 'started.json').open('x', encoding='utf-8') as stream:
        json.dump({'pid': os.getpid(), 'workers': workers, 'unix': time.time(),
                   'registration_sha256': sha(registration)}, stream, indent=2)
    by_id = {t['id']: t for t in tasks}
    payloads = [(by_id[cell['task_id']], cell, reg, sha(registration)) for cell in reg['schedule']]
    completed = []
    failures = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(execute_cell, payload): payload[1] for payload in payloads}
        for future in as_completed(futures):
            cell = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                failures.append({'cell': cell, 'error_type': type(exc).__name__, 'message': str(exc)})
            else:
                completed.append(result)
                with (output / 'results.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(result, ensure_ascii=False) + '\n')
            write_json(output / 'progress.json', {'terminal_cells': len(completed) + len(failures),
                       'completed_cells': len(completed), 'total_cells': len(payloads),
                       'failures': failures, 'updated_unix': time.time()})
            print(json.dumps({'terminal': len(completed) + len(failures), 'total': len(payloads),
                              'task': cell['task_id'], 'condition': cell['condition']['id']}, ensure_ascii=True), flush=True)
    write_json(output / 'terminal.json', {'completed': len(completed), 'failures': failures,
               'total': len(payloads), 'registration_sha256': sha(registration), 'unix': time.time()})
    if failures:
        raise RuntimeError('Worker failures retained; no automatic reruns; inspect progress.json')
    from summarize_p2e import summarize_experiment
    summarize_experiment(registration)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('register', 'execute'))
    parser.add_argument('--output', type=Path, default=Path('output/p2e/budget-development'))
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.stage == 'register':
        value = register(args.output)
        print(json.dumps({'cells': len(value['schedule']), 'registration': str(args.output / 'registration.json')}, indent=2))
    else:
        execute(args.output / 'registration.json', args.workers)
