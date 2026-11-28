"""Freeze and validate research datasets without invoking a model or renderer."""
import json
import platform
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path

from .agent_tools import sha, write_json, tool_schemas
from .agent import ACTION_LIMIT, TOKEN_LIMIT
from . import skill_library


def package_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def runtime_identity():
    root = Path(__file__).parent
    return {'files': {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob('*'))
                      if p.suffix in {'.py', '.md'}},
            'environment': {'python': platform.python_version(), 'packages': {name: package_version(name) for name in ('verovio', 'pypdf', 'pypdfium2', 'reportlab', 'svglib', 'openai')}},
            'tools': tool_schemas(), 'skill_sha256': skill_library.fingerprint(),
            'limits': {'domain_calls': ACTION_LIMIT, 'modifications': 3, 'tokens': TOKEN_LIMIT, 'controller_steps': ACTION_LIMIT + 9}}


def contained(root, name):
    path = (root / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError('Dataset path escapes root')
    return path


def validate_dataset(directory, *, check_runtime=True):
    root = Path(directory)
    manifest = json.loads((root/'freeze.json').read_text(encoding='utf-8'))
    for name, digest in manifest['files'].items():
        if sha(contained(root, name)) != digest:
            raise ValueError('Frozen file changed: ' + name)
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p != root/'freeze.json'}
    if actual != set(manifest['files']):
        raise ValueError('Frozen file set changed')
    if check_runtime and manifest['runtime'] != runtime_identity():
        raise ValueError('Frozen runtime changed; register a new experiment version')
    tasks = json.loads((root/'tasks.json').read_text(encoding='utf-8'))
    routing = json.loads((root/'routing.json').read_text(encoding='utf-8'))
    families, sources = {}, {}
    provenance = json.loads((root/'provenance.json').read_text(encoding='utf-8')) if (root/'provenance.json').exists() else None
    if provenance:
        records = provenance['sources']
        source_records = {r['source']: r for r in records}
        works = {}
        for r in records:
            if not r.get('license') or not contained(root, r['license_evidence']).is_file():
                raise ValueError('Missing license evidence')
            previous = works.setdefault(r['work_path'], r['split'])
            if previous != r['split']:
                raise ValueError('Work crosses split')
        for t in tasks:
            record = source_records.get(t['source'])
            if record is None or any(t[k] != record[k] for k in ('family', 'split', 'source_sha256')):
                raise ValueError('Task does not match source provenance')
    for collection in (tasks, routing):
        if len({t['id'] for t in collection}) != len(collection):
            raise ValueError('Duplicate task ID')
        for t in collection:
            if t['split'] not in {'development', 'evaluation'}:
                raise ValueError('Invalid split')
            previous = families.setdefault(t['family'], t['split'])
            if previous != t['split']:
                raise ValueError('Work family crosses split')
    for t in tasks:
        if sha(contained(root, t['source'])) != t['source_sha256']:
            raise ValueError('Source hash mismatch')
        if t.get('calibration'):
            from .evaluation import calibration_evidence
            grid = calibration_evidence(t, root)
            target = t['max_pages']
            if type(target) is not int or target < 1:
                raise ValueError('Invalid calibrated page target')
            if t['expected'] == 'escalate' and not all(r['pages'] > target for r in grid):
                raise ValueError('Infeasible label contradicted by grid')
            if t['expected'] == 'deliver' and not any(r['pages'] <= target and not r['actionable_codes'] for r in grid):
                raise ValueError('Repair label has no valid witness')
        previous = sources.setdefault(t['source_sha256'], t['split'])
        if previous != t['split']:
            raise ValueError('Source crosses split')
    for t in routing:
        sets = [set(t[k]) for k in ('required','optional','forbidden')]
        if any(sets[i] & sets[j] for i in range(3) for j in range(i)) or set.union(*sets) != set(skill_library.NAMES):
            raise ValueError('Invalid routing label partition')
    return {'valid': True, 'freeze_sha256': sha(root/'freeze.json'), 'execution_tasks': len(tasks),
            'routing_tasks': len(routing), 'families': len(families), 'runtime_checked': check_runtime}


def freeze_dataset(directory):
    root = Path(directory)
    if (root/'freeze.json').exists():
        raise ValueError('Dataset already frozen')
    files = {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}
    manifest = {'schema_version': 2, 'files': files, 'runtime': runtime_identity(),
                'claims': 'Small exploratory real-score excerpt pilot; no musical correctness or skill benefit claim'}
    write_json(root/'freeze.json', manifest)
    try:
        return validate_dataset(root)
    except Exception:
        (root/'freeze.json').unlink()
        raise


def validate_model_configuration(directory, configuration):
    path = Path(directory)/'protocol.json'
    if not path.exists():
        return
    protocol = json.loads(path.read_text(encoding='utf-8'))
    expected = protocol.get('model_configuration')
    if isinstance(expected, dict) and configuration != expected:
        raise ValueError('Model configuration differs from registered protocol')
