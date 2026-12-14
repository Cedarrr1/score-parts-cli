"""Replay fixed-order deterministic continuation against the verified layout grid."""
from pathlib import Path
import hashlib
import json

from score_parts.agent_tools import MARGINS, SCALES
from score_parts.repair import classify_failure

root = Path('output/pilot-offline-20261126')
summary = json.loads((root / 'rule-probe-summary.json').read_text(encoding='utf8'))
assert summary['completed'] == summary['expected'] == 28
plan = {
    'analysis': 'posthoc_detector_only',
    'ordering': 'Descending scale, then ascending margin, skipping layouts already rendered.',
    'budgets': [1, 2, 3, 4, 5, 6],
}
cases = []
for case in summary['cases']:
    if case['rule_pass']:
        continue
    directory = root / 'rule-engineering-probe' / case['id']
    data = json.loads((directory / 'comparison.json').read_text(encoding='utf8'))
    receipt = json.loads((directory / 'receipt.json').read_text(encoding='utf8'))
    def layout(record):
        return record['layout']['scale'], record['layout']['margin_mm']
    grid = {layout(record): record for record in data['remaining_grid_candidates']}
    seen = {layout(record) for record in data['rule_candidates']}
    assert not seen.intersection(grid) and seen.union(grid) == {(s, m) for s in SCALES for m in MARGINS}
    attempts = []
    for scale, margin in sorted(grid, key=lambda pair: (-pair[0], pair[1])):
        record = grid[scale, margin]
        for kind in ('pdf', 'xml'):
            assert hashlib.sha256(Path(record[kind]).read_bytes()).hexdigest() == record['hashes'][kind]
        attempts.append({
            'scale': scale, 'margin_mm': margin,
            'detector_pass': classify_failure(record['verification']) == 'satisfied',
            'pages': record['verification']['metrics']['pages'],
            'candidate_pdf': record['pdf'],
        })
    assert len(attempts) == 6
    first_hit = next((i for i, attempt in enumerate(attempts, 1) if attempt['detector_pass']), None)
    cases.append({
        'id': case['id'], 'source': case['source'], 'part_id': case['part'],
        'rule_start': receipt['selected_candidate'], 'prior_layouts': [r['layout'] for r in data['rule_candidates']],
        'first_hit': first_hit, 'attempts': attempts,
    })
assert len(cases) == 8
recoverable = [c for c in cases if c['first_hit'] is not None]
assert len(recoverable) == summary['remaining_grid_pass']
results = {str(b): sum(1 for c in recoverable if c['first_hit'] <= b) for b in plan['budgets']}
plan.update({
    'rule_failures': len(cases), 'grid_recoverable': len(recoverable),
    'recovered_by_budget': results, 'cases': cases,
})
(root / 'deterministic-continuation.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(results)
print({c['id']: c['first_hit'] for c in recoverable})
