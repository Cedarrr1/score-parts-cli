"""Fetch two public benchmarks via a configurable HF endpoint. Verify repository LFS hashes."""
import os, hashlib, httpx, json
from pathlib import Path

OUT=Path("output/g10")
FILES=[("ai-hyz/MemoryAgentBench","data/Conflict_Resolution-00000-of-00001.parquet","cr.parquet"),
       ("xiaowu0162/longmemeval-cleaned","longmemeval_s_cleaned.json","long.json")]


def fetch(repo,name,local):
    root=os.getenv("HF_ENDPOINT","https://hf-mirror.com")
    meta=httpx.get(f"{root}/api/datasets/{repo}?blobs=true",timeout=45,follow_redirects=True)
    meta.raise_for_status()
    info=meta.json()
    obj=next(x for x in info["siblings"] if x["rfilename"]==name)
    print(local,obj,flush=True)
    path=OUT/local
    if not path.exists():
        url=f"{root}/datasets/{repo}/resolve/main/{name}?download=true"
        with httpx.stream("GET",url,timeout=60,follow_redirects=True) as src:
            print(src.status_code,src.url.host,flush=True)
            if src.status_code!=200:
                raise ValueError("download unavailable")
            with path.with_suffix(".partial").open("wb") as f:
                for block in src.iter_bytes(1024*512):
                    f.write(block)
        path.with_suffix(".partial").replace(path)
    with path.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    assert digest==obj["lfs"]["sha256"]
    (OUT/(local+".meta")).write_text(json.dumps(dict(repo=repo,revision=info["sha"],sha256=digest)))


if __name__=="__main__":
    OUT.mkdir(exist_ok=True,parents=True)
    for entry in FILES:
        try:
            fetch(*entry)
        except Exception as e:
            print(type(e).__name__,str(e)[:130])

