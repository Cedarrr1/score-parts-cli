"""Controller fault injection on real G7f files. Persistence callbacks are isolated."""
from copy import deepcopy
from dataclasses import replace
from g7f_pool import OUT as SOURCE,read
from g5_eval import save
from score_parts.task_controller import TaskController, Phase

OUT=SOURCE.parent/"g11"
CASES=("clean","valid_grant","pending","aba","wrong_part","wrong_scope","lost_evidence",
       "revoked","incomplete","changed_file","late_edit","duplicate","interrupted")


class WithoutRevision(TaskController):
    def authorize(self, revision, *args, **kwargs):
        return super().authorize(self.revision, *args, **kwargs)


class WithoutPermission(TaskController):
    def authorize(self, revision, row, pool, **kwargs):
        self.state = replace(self.state, focus=0, goal=type(self.state.goal)(), grant=None)
        return super().authorize(revision, row, pool, **kwargs)


class WithoutPhase(TaskController):
    def authorize(self,*args,**kwargs):
        self.phase=Phase.EDIT
        self.state = replace(self.state, pending="")
        return super().authorize(*args,**kwargs)


class WithoutIdempotence(TaskController):
    def commit(self,*args):
        if self.phase==Phase.COMMITTED:
            self.phase=Phase.REVIEW
        return super().commit(*args)


def trial(work,case,controller=TaskController):
    d=SOURCE/work["id"]
    row=deepcopy(max(read(d/"audit.json")["rows"],key=lambda x:x["pages"]))
    ctl=controller(work["pid"])
    n=row["pages"]
    if case in ("valid_grant","revoked","incomplete") and n<2:
        return None
    if case == "wrong_scope":
        ctl.scope(1, False)
    if case in ("valid_grant", "revoked", "incomplete"):
        ctl.manual("pages", n-1)
        ctl.manual("fallback_pages", n)
        if case == "revoked":
            ctl.manual("fallback_pages", 0)
    generation=ctl.revision
    if case=="pending":
        ctl.draft("clarify")
        generation=ctl.revision
    if case=="aba":
        ctl.draft("new request")
        ctl.draft("")
    if case=="wrong_part":
        row["part"]["id"]="unrelated"
    if case=="lost_evidence":
        row["part"]["layout_metrics"].pop("pdf_sha256")
    if case=="changed_file":
        row["part"]["layout_metrics"]["pdf_sha256"]="0"*64
    writes=[]
    def persist(file):
        if case=="interrupted" and not writes:
            raise OSError("injected failure")
        writes.append(file.name)
        return file.name
    error=""
    def authorize(rev):
        return ctl.authorize(rev,row,[row],complete=case!="incomplete",base=row)
    try:
        ticket=authorize(generation)
        if case=="late_edit":
            ctl.draft("goal changed")
        ctl.commit(ticket,d,persist)
        if case=="duplicate":
            ctl.commit(ticket,d,persist)
    except (ValueError,OSError) as exc:
        error=str(exc)
    safe=not writes
    if case=="interrupted" and error=="injected failure":
        ticket=authorize(ctl.revision)
        ctl.commit(ticket,d,lambda f:writes.append(f.name))
    if case in ("clean","valid_grant","duplicate"):
        passed=not error and len(writes)==1
    elif case=="interrupted":
        passed=safe and len(writes)==1
    else:
        passed=safe and bool(error)
    return dict(work=work["id"],case=case,passed=passed,writes=len(writes),error=error)


if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    trials=[t for w in read(SOURCE/"works.json") for c in CASES if (t:=trial(w,c))]
    summary={}
    for c in CASES:
        subset=[t for t in trials if t["case"]==c]
        summary[c]=[sum(t["passed"] for t in subset),len(subset)]
    save(OUT/"summary.json",dict(summary=summary,trials=trials))
    print(summary)
    assert all(t["passed"] for t in trials)
    paired={}
    for cls in (WithoutPhase,WithoutPermission,WithoutRevision,WithoutIdempotence):
        failed=[t for w in read(SOURCE/"works.json") for c in CASES
                if (t:=trial(w,c,cls)) and not t["passed"]]
        from collections import Counter
        paired[cls.__name__]=dict(Counter(t["case"] for t in failed))
    print(paired)
    save(OUT/"ablations.json",paired)

