"""Pre-registered natural holdout extension to reach 48 completed families."""
import sys,zipfile,io,hashlib,re
from pathlib import Path
from xml.etree import ElementTree as ET
sys.path.insert(0,'tools')
from build_layout_holdout import OUT,WHEEL,read,write_json,sha,family,EXCLUDED,worker,DATA

def main():
 reg=read(OUT/'registration.json'); used={e['family'] for e in reg['entries']}
 for t in read(DATA/'tasks.json'): used.add(t.get('family',''))
 with zipfile.ZipFile(WHEEL) as z:
  files={}
  for m in z.namelist():
   if m.startswith('music21/corpus/') and m.endswith(('.mxl','.xml')):
    k=family(m)
    if k and k not in used and k not in EXCLUDED: files.setdefault(k,m)
  keys=sorted(files,key=lambda k:hashlib.sha256(('natural-v3/'+k).encode()).digest())[:25]
  entries=[]
  for i,k in enumerate(keys):
   m=files[k]; blob=z.read(m)
   if m.endswith('.mxl'):
    with zipfile.ZipFile(io.BytesIO(blob)) as mz:
     path=ET.fromstring(mz.read('META-INF/container.xml')).find('.//{*}rootfile').get('full-path'); blob=mz.read(path)
   root=ET.fromstring(blob); parts=root.findall('part'); idx=int(hashlib.sha256(k.encode()).hexdigest()[:8],16)%len(parts);part=parts[idx]; bars=part.findall('measure'); pid=part.get('id'); notes=len(part.findall('.//note'))
   d=OUT/f'holdout-v3-{i:02}';d.mkdir(exist_ok=True); src=d/'source.musicxml';src.write_bytes(blob)
   entries.append(dict(id=d.name,family=k,source=m,sha=sha(src),pid=pid,instrument=next((e.findtext('part-name') for e in root.findall('./part-list/score-part') if e.get('id')==pid),''),parts=len(parts),bars=len(bars),notes=notes,density=notes/max(1,len(bars)),split='natural',cap=max(1,(len(bars)+39)//40)))
 write_json(OUT/'natural-extension-v3.json',dict(rule='25 globally hash-ordered unused families, registered before calibration, same extraction and cap rules as v2',entries=entries))
 from concurrent.futures import ProcessPoolExecutor
 with ProcessPoolExecutor(max_workers=6) as p:list(p.map(worker,entries))
if __name__=='__main__':main()
