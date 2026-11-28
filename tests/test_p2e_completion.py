"""Mutation tests for the independent post-execution budget audit."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from audit_p2e_completion import audit_budget_trace


class P2ECompletionTests(unittest.TestCase):
    def fixture(self):
        plan={'budget_policy':{'mode':'economic','prices':{'input':.3,'cached':.006,'output':1.2},
                               'cost_limit_usd':.0048,'raw_safety_tokens':64000},'limits':{'tokens':64000}}
        events=[{'event_type':'model_context','input_estimate':1000},
                {'event_type':'model_usage','tokens_in':1000,'tokens_out':10,'cache_read':800,'cost_usd':.0000768},
                {'event_type':'decision','action':{'tool':'finish'}}]
        receipt={'controller_calls':1,'cost_usd':.0000768}
        return plan,receipt,events

    def test_valid_trace_passes_but_underfunded_request_is_rejected(self):
        args=list(self.fixture());self.assertTrue(audit_budget_trace(*args)['pass'])
        args[0]['budget_policy']['cost_limit_usd']=.0005
        args[2][0]['input_estimate']=10000
        with self.assertRaisesRegex(ValueError,'monetary reservation'):
            audit_budget_trace(*args)

    def test_finish_after_actual_cost_overrun_is_rejected(self):
        plan,receipt,events=self.fixture()
        events[1].update(tokens_in=20000,tokens_out=10,cache_read=0,cost_usd=.006012)
        receipt['cost_usd']=.006012
        with self.assertRaisesRegex(ValueError,'after monetary overrun'):
            audit_budget_trace(plan,receipt,events)

    def test_forged_costs_or_false_guard_are_rejected(self):
        plan,receipt,events=self.fixture()
        events[1]['cost_usd']=.00001
        with self.assertRaisesRegex(ValueError,'Decimal'):
            audit_budget_trace(plan,receipt,events)
        plan,receipt,events=self.fixture()
        events.append({'event_type':'budget_guard','cause':'cost_request_estimate',
                       'input_estimate':100,'request_cost_upper_usd':.0003372})
        with self.assertRaisesRegex(ValueError,'incorrectly rejected'):
            audit_budget_trace(plan,receipt,events)


if __name__=='__main__':unittest.main()
