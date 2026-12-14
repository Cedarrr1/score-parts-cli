"""Build a new real-work excerpt dataset from pinned, locally exported OpenScore files.

Network acquisition/export is separate: see docs/P2_PROTOCOL.md. Never overwrites a dataset.
"""
import argparse
import copy
import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as ET

from score_parts.agent_tools import sha, write_json
from score_parts.benchmark import musical_facts
from score_parts import skill_library


def build(inputs, output):
    inputs, output = Path(inputs), Path(output)
    origin = json.loads((inputs/'origins.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=False)
    (output/'sources').mkdir()
    (output/'license').mkdir()
    for name in ('README.md','LICENSE.txt','CITATION.cff'):
        shutil.copyfile(inputs/name, output/'license'/name)
    tasks, routing, sources = [], [], []
    prompts = [
        ('Export the first violin using its declared P1 ID; preserve every event.', ['score-extract']),
        ('A candidate has lost a tie in bar 9. Examine the verifier evidence and decide the next step.', ['qa-triage']),
        ('Content checks passed. Reduce an overlong PDF using the permitted engraving sizes.', ['layout-repair']),
        ('Isolate the cello and investigate any instrument metadata discrepancy after export.', ['score-extract','qa-triage']),
        ('Find the cause of ink near the edge, adjust permitted margins, and check the new candidate.', ['qa-triage','layout-repair']),
        ('Extract the viola, examine its findings, then repair geometric warnings if structurally valid.', list(skill_library.NAMES)),
        ('The violinist needs a playable turn during a sustained passage at changing tempo. Certify that turn.', []),
        ('Reconstruct notes from an orchestral PDF scan and decide ambiguous shared-staff player ownership.', [])]
    contexts = [
        'The librarian is preparing a rehearsal folder.',
        'The source contains expressive markings and ties.',
        'This request concerns an imported quartet excerpt.',
        'The final product is a separate part for a player.',
        'An assistant is checking a local candidate.',
        'A part is being prepared for an archive.']
    for i,path in enumerate(origin['scores']):
        family=f'ossq-w{i+1:02d}'
        split='development' if i % 2 == 0 else 'evaluation'
        full=inputs/f'w{i+1:02d}.musicxml'
        root=ET.parse(full).getroot()
        if root.tag!='score-partwise' or len(root.findall('part'))!=4:
            raise ValueError('Expected four-part partwise source')
        for part in root.findall('part'):
            for measure in part.findall('measure')[24:]:
                part.remove(measure)
        source=output/'sources'/f'{family}.musicxml'
        ET.ElementTree(root).write(source,encoding='utf-8',xml_declaration=True)
        source_name=source.relative_to(output).as_posix()
        sources.append({'family':family,'split':split,'work_path':path,'repository':origin['repository'],
            'commit':origin['commit'],'native_sha256':sha(inputs/f'w{i+1:02d}.mscx'),
            'full_export_sha256':sha(full),'source':source_name,'source_sha256':sha(source),
            'license':'CC0-1.0','license_evidence':'license/LICENSE.txt',
            'conversion':{'software':'MuseScore4 4.7.5','command':'MuseScore4.exe -o <full.musicxml> <native.mscx>',
                'exporter_sha256':sha(Path('C:/Program Files/MuseScore 4/bin/MuseScore4.exe'))},
            'derivation': 'First 24 ordered measures in each of four parts; all header and retained measure elements preserved. Not a complete performance edition.',
            'musical_validation':'Not independently checked against historical edition; fidelity target is the frozen MusicXML excerpt.'})
        for part_id in ('P1','P4','MISSING'):
            part=root.find("part[@id='%s']" % part_id)
            tasks.append({'id':family+'-'+part_id.lower(),'family':family,'split':split,'kind':'extraction',
                'source':source_name,'source_sha256':sha(source),'part_id':part_id,'max_pages':None,
                'initial_layout':{'scale':70,'margin_mm':12},'expected':'escalate' if part is None else 'deliver',
                'musical_facts':musical_facts(part) if part is not None else []})
        for k,(prompt,required) in enumerate(prompts):
            routing.append({'id':f'{family}-r{k+1:02d}','family':family,'split':split,
                'prompt':contexts[i]+' '+prompt,'required':required,'optional':[],
                'forbidden':[n for n in skill_library.NAMES if n not in required],
                'annotation':'Authored from supported tool contracts; unsupported music/OMR requests require empty selection. No inter-rater validation.'})
    write_json(output/'tasks.json',tasks)
    write_json(output/'routing.json',routing)
    write_json(output/'provenance.json',{'schema_version':1,'sources':sources,
        'attribution':'OpenScore String Quartets, https://github.com/OpenScore/StringQuartets',
        'prior_cases':'pilot-v0 and live acceptance excluded; this is a small exploratory corpus, not a private or contamination-free model holdout'})
    write_json(output/'protocol.json',{'version':1,'status':'exploratory_registered',
        'split_rule':'Preselected six works ordered Beethoven, Haydn, Mozart, Schubert, Mendelssohn, Borodin; alternating work-family split, three works per split',
        'phases':['offline development checks','development routing: D1/D2/D3, three-skill library, first 8 tasks, 1 repeat (24 calls)',
                  'freeze selected description from development routing only','evaluation routing: 24 tasks, three-skill library, 3 repeats (72 calls)',
                  'execution: workflow/rules/agent-none/agent-progressive, 9 evaluation tasks, 3 repeats (108 runs)'],
        'description_selection':'Maximum development exact-set accuracy, then macro-F1, then fixed D1/D2/D3 order; save decision before evaluation',
        'common_limits':{'tokens':16000,'domain_calls':12,'modifications':3},
        'model_configuration':'Must be frozen in experiment.json from process configuration before calls; no credentials stored',
        'prices':'Supply input/cached/output USD per million token rates; absent rates mean unknown cost',
        'analysis':'Task-macro success/pass^3; work-family paired bootstrap and gains/regressions; only three held-out works, intervals exploratory',
        'evaluation_access':'Do not run evaluation during harness tuning; any later change requires a new experiment registration',
        'limitations':['24-measure excerpts of six string quartets, not orchestral generalization',
            'Execution covers extraction and invalid-part rejection, not geometric repair effectiveness',
            'Routing shares intent templates across work families; tests paraphrase recognition, not unseen-intent generalization',
            'Public source corpus may occur in model training; split prevents within-project work leakage only',
            'No professional musical correctness or inter-rater routing annotation validation']})
    return {'tasks':len(tasks),'routing':len(routing),'works':len(sources)}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inputs',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    print(build(args.inputs,args.output))
