"""Immutable specifications and knowledge package for the independent P2e probe."""
import json
from pathlib import Path
from score_parts.agent_tools import sha
from score_parts import skill_library
SPECS = Path('docs/p2e-specs')


def validate_specs():
    manifest = json.loads((SPECS / 'freeze.json').read_text(encoding='utf-8'))
    actual = {p.name for p in SPECS.iterdir() if p.is_file() and p.name != 'freeze.json'}
    if actual != set(manifest['files']):
        raise ValueError('P2e specification file set changed')
    for name, digest in manifest['files'].items():
        if sha(SPECS / name) != digest:
            raise ValueError('Frozen P2e specification changed: ' + name)
    knowledge = json.loads((SPECS / 'knowledge.json').read_text(encoding='utf-8'))
    for name, digest in knowledge['files'].items():
        if sha(Path(name)) != digest:
            raise ValueError('Frozen skill content changed')
    if skill_library.fingerprint() != knowledge['skill_fingerprint']:
        raise ValueError('Skill fingerprint changed')
    return manifest
