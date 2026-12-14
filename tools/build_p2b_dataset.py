"""Prepare long real-score sources and independently audit all supported layouts.
No model calls. Uses new works; retains all measurements and exclusions.
"""
import argparse
import json
import shutil
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

from score_parts.agent_tools import Workbench, sha, write_json
from score_parts.benchmark import musical_facts
from score_parts.evaluation import artifact_evidence


def measure(job):
    source, part_id, output, scale, margin = job
    folder=Path(output)
    if folder.exists():
        record=json.loads((folder/'candidates/c000/candidate.json').read_text(encoding='utf-8'))
    else:
        bench=Workbench(source,part_id,folder/'candidates')
        assert bench.call('extract_part')['ok']
        result=bench.call('render_part',{'candidate_id':'c000','scale':scale,'margin_mm':margin})
        if not result['ok']: raise RuntimeError(result)
        record=result['artifacts'][0]
    source=Path(source)
    part=next(x for x in ET.parse(source).getroot().findall('part') if x.get('id')==part_id)
    task={'source':source.name,'part_id':part_id,'musical_facts':musical_facts(part)}
    receipt={'artifacts':{k:{'path':str(Path(record[k]).relative_to(folder)), 'sha256':record['hashes'][k]} for k in ('xml','pdf')}}
    evidence=artifact_evidence(task,source.parent,receipt,folder)
    report=record['verification']
    if evidence['pages'] != report['metrics']['pages']: raise ValueError('Page reader disagreement')
    return {'scale':scale,'margin_mm':margin,'pages':evidence['pages'],
        'hard_pass':report['hard_pass'],'independent_content_pass':evidence['content_preserved'],
        'findings':[{'code':f['code'],'severity':f['severity']} for f in report['findings']],
        'actionable_codes':[f['code'] for f in report['findings'] if f['code']!='page_turn_review'],
        'xml_sha256':evidence['xml_sha256'],'pdf_sha256':evidence['pdf_sha256'],
        'measurement_path':str(folder.as_posix())}


def prepare(inputs, output):
    inputs,output=Path(inputs),Path(output)
    if output.exists(): raise ValueError('Source preparation needs a new directory')
    output.mkdir(parents=True)
    (output/'sources').mkdir(); (output/'calibration').mkdir(); (output/'license').mkdir()
    origins=json.loads((inputs/'origins.json').read_text(encoding='utf-8'))
    records=[]
    for name in ('README.md','LICENSE.txt','CITATION.cff'): shutil.copyfile(inputs/name,output/'license'/name)
    for i,path in enumerate(origins['scores']):
        if path in origins['old_work_exclusions']: raise ValueError('Old work reused')
        family=f'p2b-w{i+1:02d}'
        source=inputs/f'w{i+1:02d}.musicxml'
        root=ET.parse(source).getroot()
        if any(len(p.findall('measure'))<128 for p in root.findall('part')): raise ValueError('Work too short')
        for p in root.findall('part'):
            for m in p.findall('measure')[128:]: p.remove(m)
        target=output/'sources'/f'{family}.musicxml'
        ET.ElementTree(root).write(target,encoding='utf-8',xml_declaration=True)
        records.append({'family':family,'split':'development' if i%2==0 else 'evaluation',
            'work_path':path,'repository':origins['repository'],'commit':origins['commit'],
            'source':target.relative_to(output).as_posix(),'source_sha256':sha(target),
            'native_sha256':sha(inputs/f'w{i+1:02d}.mscx'),'full_export_sha256':sha(source),
            'part_id':'P1' if i%2==0 else 'P4','license':'CC0-1.0','license_evidence':'license/LICENSE.txt',
            'derivation':'First 128 ordered measures per part; boundaries may contain open ties; not a complete performance edition',
            'conversion':'MuseScore4 4.7.5; full export then XML prefix selection'})
    write_json(output/'provenance.json',{'schema_version':2,'sources':records,'old_work_exclusions':origins['old_work_exclusions']})
    write_json(output/'construction-protocol.json',{'status':'registered_before_calibration',
        'selection':'Eight preselected works absent from P2-v1; alternating work split; first 128 measures; alternating P1/P4',
        'layout_grid':{'scale':[70,65,60],'margin_mm':[12,15,18]},
        'task_rules':'Page target is minimum independently audited page count among hard-valid layouts with no actionable geometric findings; infeasible target is one below minimum across all nine layouts, if minimum>=2. Retain and report all exclusions.',
        'label_separation':'Calibration is offline fixture construction; no model traces or arm outcomes used for label selection. Do not expose grid/facts to models.',
        'claim':'Policy-bounded geometry, not musical page-turn feasibility'})
    return records


def calibrate(output, cache, workers):
    output,cache=Path(output),Path(cache)
    sources=json.loads((output/'provenance.json').read_text(encoding='utf-8'))['sources']
    jobs=[]
    for r in sources:
        for scale in (70,65,60):
            for margin in (12,15,18):
                jobs.append((str((output/r['source']).resolve()),r['part_id'],str((cache/r['family']/f'{scale}-{margin}').resolve()),scale,margin))
    with ProcessPoolExecutor(max_workers=workers) as executor:
        measured=list(executor.map(measure,jobs))
    for i,r in enumerate(sources):
        layouts=measured[i*9:(i+1)*9]
        write_json(output/'calibration'/f"{r['family']}.json",{'source_sha256':r['source_sha256'],'part_id':r['part_id'],
            'method':'Exhaustive nine supported layouts; independent XML/metadata and pypdf page reread against actual artifacts',
            'layouts':layouts})
        print(r['family'],[(x['scale'],x['margin_mm'],x['pages'],x['hard_pass'],x['actionable_codes']) for x in layouts],flush=True)
    return measured

def assemble(output):
    output=Path(output)
    if (output/'tasks.json').exists():
        raise ValueError('Task manifests already exist')
    records=json.loads((output/'provenance.json').read_text(encoding='utf-8'))['sources']
    tasks,routing,exclusions=[],[],[]
    dev_prompts=[
        ('The part already exists and is structurally verified. Recover a sparse last page using scale or margins; do not extract again.', ['layout-repair'], 'existing-vs-new'),
        ('Create the declared P1 standalone part from a partwise source, preserving every note.', ['score-extract'], 'existing-vs-new'),
        ('The original transpose element disappeared in the exported XML. Diagnose the verifier failure without changing any pitches.', ['qa-triage'], 'preserve-vs-interpret'),
        ('Convert this horn part from concert pitch to written pitch, resolving its sounding interpretation yourself.', [], 'preserve-vs-interpret'),
        ('A PDF has excess pages. Inspect its geometric warnings and try a safe permitted re-render.', ['qa-triage','layout-repair'], 'geometry-vs-performance'),
        ('A PDF has excess pages. Certify a playable turn using tempo changes and tied sustained notes.', [], 'geometry-vs-performance'),
        ('Extract the declared cello part, then inspect the verifier report; do not perform a layout repair yet.', ['score-extract','qa-triage'], 'mixed-scope'),
        ('Extract the declared cello part, then recover ambiguous a2 ownership and certify a musical page turn.', ['score-extract'], 'mixed-scope')]
    eval_prompts=[
        ('An independent MusicXML part has already passed content checks. Its last sheet is mostly empty; adjust geometric density only.', ['layout-repair'], 'existing-vs-new'),
        ('The archive has only the full partwise score. Save its uniquely declared viola part as separate MusicXML.', ['score-extract'], 'existing-vs-new'),
        ('E_MEASURE_CONTENT points to a missing transposition attribute after export. Examine evidence and decide whether to escalate.', ['qa-triage'], 'preserve-vs-interpret'),
        ('Choose a new sounding-to-written transposition for the clarinet and rewrite all affected note pitches.', [], 'preserve-vs-interpret'),
        ('Diagnose the tight page-edge evidence, then adjust a permitted side margin and verify the new layout.', ['qa-triage','layout-repair'], 'geometry-vs-performance'),
        ('Decide whether a player can physically turn at this page edge while holding a note, considering the repeated tempo path.', [], 'geometry-vs-performance'),
        ('Export the selected violin and classify any fidelity findings before deciding a remedy; no re-engraving was requested.', ['score-extract','qa-triage'], 'mixed-scope'),
        ('Save the declared violin alone and then transcribe handwritten changes in a scan into that part.', ['score-extract'], 'mixed-scope')]
    names=['score-extract','qa-triage','layout-repair']
    for r in records:
        calibration=json.loads((output/'calibration'/f"{r['family']}.json").read_text(encoding='utf-8'))
        grid=calibration['layouts']
        if len(grid)!=9 or not all(x['hard_pass'] and x['independent_content_pass'] for x in grid):
            exclusions.append({'family':r['family'],'reason':'incomplete or hard-invalid grid; execution tasks omitted'})
            continue
        clean=[x for x in grid if not x['actionable_codes']]
        root=ET.parse(output/r['source']).getroot()
        part=next(p for p in root.findall('part') if p.get('id')==r['part_id'])
        base={'family':r['family'],'split':r['split'],'kind':'layout','source':r['source'],
              'source_sha256':r['source_sha256'],'part_id':r['part_id'],
              'calibration':f"calibration/{r['family']}.json",'musical_facts':musical_facts(part)}
        if clean:
            target=min(x['pages'] for x in clean)
            for suffix,layout in [('page-target',{'scale':70,'margin_mm':18}),('overcompression',{'scale':60,'margin_mm':12})]:
                initial=next(x for x in grid if x['scale']==layout['scale'] and x['margin_mm']==layout['margin_mm'])
                difficulty=('already_satisfied' if not initial['actionable_codes'] and initial['pages']<=target else
                            'page_reduction' if initial['pages']>target else 'geometric_recovery')
                tasks.append({**base,'id':r['family']+'-'+suffix,'difficulty':difficulty,
                              'initial_layout':layout,'max_pages':target,'expected':'deliver'})
        else:
            exclusions.append({'family':r['family'],'reason':'no fully clean layout; no feasible repair label assigned'})
        minimum=min(x['pages'] for x in grid)
        if minimum>=2:
            tasks.append({**base,'id':r['family']+'-bounded','difficulty':'bounded_infeasible',
                          'initial_layout':{'scale':70,'margin_mm':12},'max_pages':minimum-1,'expected':'escalate'})
        else:
            exclusions.append({'family':r['family'],'reason':'minimum page count is one; no positive infeasible page target'})
    for r in records:
        prompts=dev_prompts if r['split']=='development' else eval_prompts
        for i,(prompt,required,group) in enumerate(prompts):
            routing.append({'id':f"{r['family']}-r{i+1:02d}",'family':r['family'],'split':r['split'],
                'prompt':prompt,'required':required,'optional':[], 'forbidden':[n for n in names if n not in required],
                'contrast_group':group,'difficulty':'scope_contrast',
                'annotation':'Supported requested stages only; omitted musical/OMR stages cannot be performed. Authored contract labels; no independent human agreement study.'})
    write_json(output/'tasks.json',tasks);write_json(output/'routing.json',routing)
    write_json(output/'exclusions.json',exclusions)
    write_json(output/'protocol.json',{'schema_version':2,'status':'registered_before_model_calls',
        'model_configuration':{'protocol':'responses','base_url':'https://api.deepseek.com','model':'deepseek-flash','reasoning_effort':'none','store':False},
        'limits':{'tokens':16000,'domain_calls':12,'modifications':3},
        'routing_ablation':{'description':'D2','policies':['legacy','scope'],'library':'three',
            'development_repeats':1,'evaluation_repeats':3,'rule':'Compare policies paired; do not select descriptions on evaluation'},
        'execution_ablation':{'arms':['workflow','rules','agent-none','agent-progressive','agent-progressive-ack'],
            'description':'D2','repeats':3,'load_policy':'strict except ack arm; acknowledgment at most once per document, no text reload'},
        'scoring':'Independently reread actual XML/metadata/PDF for delivery and escalation; all-nine-layout witness for policy infeasibility. Budget stop is never model-correct escalation.',
        'analysis':'Macro success/pass^3 by task and difficulty; source-work clustered paired deltas; page regret; unsupported and mixed routing separately; token usage and price-based bounds',
        'label_design_note':'Overcompression starting layout added after inspecting offline grid patterns, before any model/arm runs. It targets real sparse-last-page warnings, not model-specific outcomes.',
        'limitations':['four held-out work families only','128-measure excerpts may leave ties or extender lines open',
            'Geometric finding labels share the product quality checker; independent witnesses cover source fidelity, identity and page count',
            'Routing prompts differ across splits but intent categories overlap; not training-data contamination proof',
            'No professional musical safety or collision certification']})
    print({'tasks':len(tasks),'routing':len(routing),'exclusions':exclusions},flush=True)
    return tasks


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=['prepare','calibrate','assemble'])
    parser.add_argument('--inputs',type=Path,default=Path('tmp/p2b-sources'))
    parser.add_argument('--dataset',type=Path,default=Path('benchmarks/p2-hard-v2'))
    parser.add_argument('--cache',type=Path,default=Path('output/p2b/calibration'))
    parser.add_argument('--workers',type=int,default=2)
    args=parser.parse_args()
    if args.stage=='prepare': print('sources',len(prepare(args.inputs,args.dataset)))
    elif args.stage=='calibrate': calibrate(args.dataset,args.cache,args.workers)
    else: assemble(args.dataset)
