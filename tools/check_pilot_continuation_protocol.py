"""Validate the continuation protocol using recorded layouts and a real offline render."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from score_parts.agent_tools import MARGINS, SCALES, Workbench
from score_parts.repair import classify_failure

ROOT = Path('output/pilot-offline-20261126').resolve()
PREP = ROOT / 'continuation-comparison-prep'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def exercise(state, limit, proposals, render):
    tried = {(r['layout']['scale'], r['layout']['margin_mm']) for r in state['attempted']}
    allowed = {(scale, margin) for scale in SCALES for margin in MARGINS}
    events = []
    used = 0
    for scale, margin in proposals:
        layout = scale, margin
        if used >= limit:
            events.append({'layout': layout, 'status': 'budget_exhausted'})
            break
        if layout not in allowed or layout in tried:
            events.append({'layout': layout, 'status': 'invalid_or_duplicate'})
            continue
        used += 1
        tried.add(layout)
        candidate = render(scale, margin)
        verified = classify_failure(candidate['verification']) == 'satisfied'
        events.append({'layout': layout, 'status': 'rendered', 'detector_pass': verified})
        if verified:
            break
    return {'additional_renders': used, 'events': events}


def main():
    spec = load(PREP / 'start-states.json')
    replay = load(ROOT / 'deterministic-continuation.json')
    comparison_by_id = {r['id']: r for r in replay['cases']}
    rows = []
    for state in spec['cases']:
        case_id = state['case_id']
        linked = load(ROOT / 'rule-engineering-probe' / case_id / 'comparison.json')
        selected = next(r for r in linked['rule_candidates'] if r['id'] == state['current_candidate'])
        assert linked['selected_candidate'] == state['current_candidate']
        assert sha256(Path(selected['xml']).read_bytes()).hexdigest() == selected['hashes']['xml']
        assert sha256(Path(selected['pdf']).read_bytes()).hexdigest() == selected['hashes']['pdf']
        grid = {(r['layout']['scale'], r['layout']['margin_mm']): r for r in linked['remaining_grid_candidates']}
        order = [(r['scale'], r['margin_mm']) for r in comparison_by_id[case_id]['attempts']]
        trace = exercise(state, spec['max_additional_renders'],
                         [(70, 12), (99, 12), *order], lambda s,m: grid[s,m])
        assert [r['status'] for r in trace['events'][:2]] == ['invalid_or_duplicate'] * 2
        assert trace['additional_renders'] <= 2
        rows.append({'case_id': case_id, **trace})
        if case_id != '085':
            continue
        source = ROOT / 'corpus-input/pilot-corpus-20261126' / linked['source']
        expected_hash = load(ROOT / 'rule-engineering-probe' / case_id / 'plan.json')['source_sha256']
        assert sha256(source.read_bytes()).hexdigest() == expected_hash
        def render(scale, margin):
            bench = Workbench(source, state['part_id'], destination / f'{scale}-{margin}')
            assert bench.call('extract_part')['ok']
            assert bench.candidates['c000']['hashes']['xml'] == selected['hashes']['xml']
            response = bench.call('render_part', {'candidate_id': 'c000', 'scale': scale, 'margin_mm': margin})
            assert response['ok'], response
            result = response['artifacts'][0]
            assert result['verification']['hard_pass'], result['verification']
            return result
        with TemporaryDirectory(prefix='protocol-smoke-', dir=PREP) as temporary:
            destination = Path(temporary)
            actual = exercise(state, 2, [(70, 12), (99, 12), *order], render)
        assert actual == trace
        assert actual['additional_renders'] == 2 and actual['events'][-1]['status'] == 'budget_exhausted'
    counts = Counter(r['events'][-1]['status'] for r in rows)
    assert counts == {'rendered': 3, 'budget_exhausted': 1}
    result = {'scope':'offline_protocol_smoke', 'model_requests':0, 'replayed_cases':rows, 'live_local_render_cases':['085']}
    (PREP / 'protocol-smoke.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(dict(counts), 'live local renders:', actual['additional_renders'])

if __name__ == '__main__':
    main()
