"""Independent fixture evidence: read actual files instead of trusting a run receipt."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from pypdf import PdfReader

from .agent_tools import sha


def events(element):
    if element.tag == 'print':
        return []
    result = [(element.tag, (element.text or '').strip(), sorted(element.attrib.items()))]
    for child in element:
        result.extend(events(child))
    return json.loads(json.dumps(result))


def artifact_evidence(task, dataset, receipt, run_dir):
    source = ET.parse(Path(dataset)/task['source']).getroot()
    root = Path(run_dir).resolve()
    files = {}
    for kind in ('xml', 'pdf'):
        record = receipt['artifacts'][kind]
        path = (root/record['path']).resolve()
        if Path(record['path']).is_absolute() or not path.is_relative_to(root) or sha(path) != record['sha256']:
            raise ValueError('Artifact identity mismatch')
        files[kind] = path
    candidate = ET.parse(files['xml']).getroot()
    parts, declarations = candidate.findall('part'), candidate.findall('./part-list/score-part')
    if len(parts) != 1 or len(declarations) != 1 or parts[0].get('id') != task['part_id'] or declarations[0].get('id') != task['part_id']:
        raise ValueError('Wrong part identity')
    original = next(p for p in source.findall('part') if p.get('id') == task['part_id'])
    metadata = next(p for p in source.findall('./part-list/score-part') if p.get('id') == task['part_id'])
    if events(original) != events(parts[0]) or events(metadata) != events(declarations[0]):
        raise ValueError('Musical content or metadata changed')
    if events(parts[0]) != json.loads(json.dumps(task['musical_facts'])):
        raise ValueError('Frozen musical facts mismatch')
    reader = PdfReader(files['pdf'])
    pages = len(reader.pages)
    if not pages or any(abs(float(p.mediabox.width)-595.276) > 2 or abs(float(p.mediabox.height)-841.890) > 2 for p in reader.pages):
        raise ValueError('Invalid PDF page geometry')
    return {'content_preserved': True, 'pages': pages, 'xml_sha256': sha(files['xml']), 'pdf_sha256': sha(files['pdf'])}


def calibration_evidence(task, dataset):
    """The frozen exhaustive grid bounds *this* layout policy, not musical impossibility."""
    path = Path(dataset)/task['calibration']
    calibration = json.loads(path.read_text(encoding='utf-8'))
    if calibration['source_sha256'] != task['source_sha256'] or calibration['part_id'] != task['part_id']:
        raise ValueError('Calibration source mismatch')
    rows = calibration['layouts']
    expected = {(s, m) for s in (70, 65, 60) for m in (12, 15, 18)}
    if {(r['scale'], r['margin_mm']) for r in rows} != expected or len(rows) != 9:
        raise ValueError('Incomplete layout grid')
    if not all(r['independent_content_pass'] and r['hard_pass'] for r in rows):
        raise ValueError('Unverified layout grid')
    return rows
