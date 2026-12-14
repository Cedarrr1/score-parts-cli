"""Public-data diagnostic. Install duckdb, ijson, tiktoken, httpx."""
import hashlib, re, math, json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import duckdb,ijson,tiktoken
from g10_data import OUT
from g5_eval import client,ask,save,read,MODEL
from score_parts.memory_core import Memory

ENC=tiktoken.get_encoding("cl100k_base")
ARMS=["recent","bm25","tfidf","scan","graph","temporal"]
PROMPT='Use only supplied facts. Later numbered facts supersede earlier conflicting facts. Follow chains if needed. Return JSON {"answer":"short name only"} or answer "unknown".'
def words(text):
    return Counter(re.findall(r"\w+",text.casefold()))

def rank(docs,query,cos=False):
    df=Counter(w for d in docs for w in d)
    avg=sum(sum(d.values()) for d in docs)/len(docs)
    idf={w:math.log((len(docs)+1)/(n+.5)) for w,n in df.items()}
    def score(d):
        if cos:
            return sum(d[w]*idf[w]**2 for w in query if w in d)/(sum((n*idf[w])**2 for w,n in d.items())**.5 or 1)
        k=.3+.9*sum(d.values())/avg
        return sum(idf[w]*d[w]*2.2/(d[w]+k) for w in query if w in d)
    return sorted(range(len(docs)),key=lambda i:(score(docs[i]),i),reverse=True)

def retrieve(texts,query,fact=False):
    docs=list(map(words,texts))
    ordered=rank(docs,words(query))
    freq=Counter(w for d in docs for w in d)
    posts=defaultdict(list)
    memory=Memory()
    for i,(s,d) in enumerate(zip(texts,docs)):
        for w in d:
            posts[w].append(i)
        # Restrict supersession to explicit functional relation templates.
        line=re.sub(r"^\d+\. ","",s)
        match=re.match(r"(.+? (?:was born in the city of|died in the city of|plays the position of|is a citizen of|is located in|is married to|was written by|was created by|was performed by|is the capital of)|The .+? of .+? is) .+",line)
        memory.append("facts",match[1] if fact and match else str(i),s)
    active={e.revision-1 for e in memory.resolve_state("facts").values()}
    def expand(graph):
        result=[]
        for i in ordered[:5]:
            result.append(i)
            rare=[w for w in docs[i] if 1<freq[w]<=12 and len(w)>2 and w not in words(query)]
            rare.sort(key=lambda w:freq[w])
            for w in rare[:2]:
                related=posts[w] if graph else [j for j,d in enumerate(docs) if w in d]
                result.extend(j for j in reversed(related) if j!=i)
        return list(dict.fromkeys(result+ordered))
    links=expand(True)
    return dict(recent=list(reversed(range(len(docs)))),bm25=ordered,tfidf=rank(docs,words(query),True),
                scan=expand(False),graph=links,temporal=[i for i in links if i in active],
                bm25_time=[i for i in ordered if i in active])

def pack(texts,ids,budget):
    picked=[]
    for i in ids:
        cost=len(ENC.encode_ordinary(texts[i]))+1
        if cost<=budget:
            picked.append(i)
            budget-=cost
    return sorted(picked)

def longmem():
    rows=[]
    seen=Counter()
    with (OUT/"long.json").open("rb") as f:
        for x in ijson.items(f,"item"):
            kind=x["question_type"]
            if kind not in ("knowledge-update","temporal-reasoning","multi-session","single-session-preference") or seen[kind]>=20 or x["question_id"].endswith("_abs"):
                continue
            seen[kind]+=1
            texts=[]
            gold=set()
            for date,session in zip(x["haystack_dates"],x["haystack_sessions"]):
                for t in session:
                    if t.get("has_answer"):
                        gold.add(len(texts))
                    texts.append(date+" "+t["role"]+" "+t["content"])
            if not gold:
                continue
            arms=retrieve(texts,x["question"])
            arms["oracle"]=sorted(gold)
            for arm,order in arms.items():
                ids=pack(texts,order,2048)
                rows.append(dict(id=x["question_id"],kind=kind,arm=arm,all_hit=gold<=set(ids),
                                 recall=len(gold.intersection(ids))/len(gold),hits=len(gold.intersection(ids)),
                                 picked=len(ids),tokens=sum(len(ENC.encode_ordinary(texts[i]))+1 for i in ids)))
    save(OUT/"retrieval.json",rows)
    return rows

def fetch(job):
    key,obs=job
    path=OUT/"responses"/(key+".json")
    if not path.exists():
        save(path,ask(api,PROMPT,obs))
    reply=read(path)
    assert reply["observation"]==obs
    return reply

def norm(s):
    return " ".join(re.findall(r"\w+",str(s).casefold()))

def facts():
    queries={}
    trials=[]
    for context,questions,answers,meta in duckdb.read_parquet(str(OUT/"cr.parquet")).fetchall():
        if "_6k_" not in meta["qa_pair_ids"][0]:
            continue
        texts=[s for s in context.splitlines() if re.match(r"^\d+\. ",s)]
        for i in range(1,100,4):
            q=questions[i]
            orders=retrieve(texts,q,True)
            orders["full"]=list(range(len(texts)))
            for arm,order in orders.items():
                ids=order if arm=="full" else pack(texts,order,512)
                obs=dict(question=q,facts=[texts[j] for j in ids])
                key=hashlib.sha256(json.dumps(obs).encode()).hexdigest()[:24]
                queries[key]=obs
                trials.append(dict(arm=arm,id=meta["qa_pair_ids"][i],key=key,answers=answers[i]))
    print("calls",len(queries),flush=True)
    with ThreadPoolExecutor(8) as p:
        responses=dict(zip(queries,p.map(fetch,queries.items())))
    for t in trials:
        r=responses[t["key"]]
        answer=r["action"].get("answer","")
        t.update(correct=norm(answer) in [norm(x) for x in t["answers"]],tokens=r["usage"]["prompt_tokens"])
    save(OUT/"facts.json",trials)
    return trials

if __name__=="__main__":
    (OUT/"responses").mkdir(exist_ok=True)
    plan=dict(model=MODEL,prompt=PROMPT,arms=ARMS,long="first 20 non-abstentions per type, turn recall @2048",
              facts="6k sh and mh, indices 1:100:4, @512 plus full; normalized exact match")
    if not (OUT/"plan.json").exists():
        save(OUT/"plan.json",plan)
    assert read(OUT/"plan.json")==plan
    api=client()
    long=longmem()
    results=facts()
    summary={}
    for arm in ARMS+["bm25_time","full","oracle"]:
        ls=[t for t in long if t["arm"]==arm]
        fs=[t for t in results if t["arm"]==arm]
        summary[arm]=dict(n=len(ls),all_hit=sum(t["all_hit"] for t in ls),recall=round(sum(t["recall"] for t in ls)/(len(ls) or 1),3),
                          correct=[sum(t["correct"] for t in fs if k in t["id"]) for k in ("_sh_","_mh_")],tokens=sum(t["tokens"] for t in fs))
        if not ls:
            for k in ("all_hit","recall"):
                summary[arm][k]=None
        if not fs:
            summary[arm]["correct"]=None
        print(arm,summary[arm])
    save(OUT/"summary.json",summary)
