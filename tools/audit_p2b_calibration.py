"""Audit retained P2b calibration files without rendering or trusting stored pass flags."""
import json
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.benchmark import musical_facts
from score_parts.engine import _read_musicxml
from score_parts.evaluation import artifact_evidence
from score_parts.verifier import verify_part


def audit(dataset='benchmarks/p2-hard-v2', cache='output/p2b/calibration'):
    dataset,cache=Path(dataset),Path(cache)
    records=json.loads((dataset/'provenance.json').read_text(encoding='utf-8'))['sources']
    audited=[]
    for source in records:
        task={'source':source['source'],'part_id':source['part_id'],
              'musical_facts':musical_facts(next(p for p in _read_musicxml(dataset/source['source']).findall('part') if p.get('id')==source['part_id']))}
        grid_path=dataset/'calibration'/f"{source['family']}.json"
        grid=json.loads(grid_path.read_text(encoding='utf-8'))
        for row in grid['layouts']:
            folder=cache/source['family']/f"{row['scale']}-{row['margin_mm']}"
            files={k:folder/'candidates/c000'/('part.musicxml' if k=='xml' else 'part.pdf') for k in ('xml','pdf')}
            receipt={'artifacts':{k:{'path':str(p.relative_to(folder)), 'sha256':row[k+'_sha256']} for k,p in files.items()}}
            evidence=artifact_evidence(task,dataset,receipt,folder)
            fresh=verify_part(dataset/task['source'],files['xml'],task['part_id'],files['pdf'])
            actionable=[f['code'] for f in fresh['findings'] if f['code']!='page_turn_review']
            if evidence['pages']!=row['pages'] or fresh['hard_pass']!=row['hard_pass'] or actionable!=row['actionable_codes']:
                raise ValueError('Calibration recheck mismatch')
            audited.append({'family':source['family'],'scale':row['scale'],'margin_mm':row['margin_mm'],
                            'pages':evidence['pages'],'hard_pass':fresh['hard_pass'],
                            'independent_content_pass':True,'pdf_sha256':evidence['pdf_sha256']})
    output={'audited_layouts':len(audited),'families':len(records),'all_hard_pass':all(r['hard_pass'] for r in audited),
            'calibration_hashes':{p.name:sha(p) for p in sorted((dataset/'calibration').glob('*.json'))},'layouts':audited}
    write_json(Path('docs/p2b-evidence/calibration-audit.json'),output)
    print({k:v for k,v in output.items() if k not in {'layouts','calibration_hashes'}})
    return output

if __name__=='__main__':
    audit()
