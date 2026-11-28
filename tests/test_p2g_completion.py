"""Supplementary post-registration failure-diagnostic checks, no API calls."""
import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from analyze_p2g_posthoc import validate_blocked_proposal

class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        source=Path('output/p2g/development/runs/p2b-w07-page-target-model-0/events.jsonl')
        if not source.exists():self.skipTest('Recorded P2g failure not present')
        self.events=[json.loads(s) for s in source.read_text(encoding='utf-8').splitlines()]
    def save(self):
        (self.root/'events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in self.events),encoding='utf-8')
    def test_real_failure_is_retained_not_success(self):
        self.save();result=validate_blocked_proposal(self.root)
        self.assertTrue(result['retained_failure'])
    def test_other_tool_errors_cannot_be_relabeled(self):
        failed=next(e for e in self.events if e['event_type']=='tool_result' and not e['tool_ok'])
        failed['result']['hint']='Actual renderer crashed';self.save()
        with self.assertRaises(ValueError):validate_blocked_proposal(self.root)
    def test_candidate_creation_on_failed_call_is_rejected(self):
        failed=next(e for e in self.events if e['event_type']=='tool_result' and not e['tool_ok'])
        failed['result']['artifacts']=[{'id':'injected'}];self.save()
        with self.assertRaises(ValueError):validate_blocked_proposal(self.root)

    def test_extract_rejection_requires_existing_candidate(self):
        failed=next(e for e in self.events if e['event_type']=='tool_result' and not e['tool_ok'])
        failed['tool_name']='extract_part';failed['arguments']={};failed['result']['hint']='Part already extracted; use existing candidate'
        self.save();self.assertTrue(validate_blocked_proposal(self.root)['retained_failure'])
        self.events=[failed];self.save()
        with self.assertRaises(ValueError):validate_blocked_proposal(self.root)

if __name__=='__main__':unittest.main()
