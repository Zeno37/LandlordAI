"""Pure tests. No project imports, model reads, engine calls, or file writes."""
import copy
import math
import unittest

from selection import named_candidates, evaluate_candidates


class CandidateTests(unittest.TestCase):
    def test_parent_and_center_duplicate_then_first_distinct_by_rank(self):
        parent = [1.0]
        pop = [parent, [1.0], [1.1], [1.2], [1.0]]
        inputs = (parent, pop, [0, 1, 4, 3, 2], [1.3], [1.4], [1.7])
        original = copy.deepcopy(inputs)
        named = named_candidates(*inputs)
        self.assertEqual(inputs, original)
        self.assertEqual(named, [("parent",[1.0]), ("mutant",[1.2]),
                                 ("mean",[1.3]), ("increment",[1.4]),
                                 ("refit",[1.7]), ("blend",[1.5])])

    def test_center_can_win_and_is_labeled_correctly(self):
        p, c, m = [1.0], [1.2], [1.5]
        for ranking in ([1,0,2], [0,1,2]):
            self.assertEqual(named_candidates(p, [p,c,m], ranking, c,c,c),
                             [("parent",p), ("center",c)])

    def test_winning_mutant_kept_if_it_already_beats_parent(self):
        p, c, m = [1.0], [1.2], [1.5]
        self.assertEqual(named_candidates(p, [p,c,m], [2,1,0], m,m,m),
                         [("parent",p), ("mutant",m)])

    def test_blend_uses_named_sources_even_if_refit_matches_parent(self):
        p, m = [1.0], [1.5]
        self.assertEqual(named_candidates(p, [p,p,m], [0,1,2], m,m,p),
                         [("parent",p), ("mutant",m), ("blend",[1.25])])

    def test_blend_duplicates_earlier_proposal(self):
        p = [1.0]
        self.assertEqual(named_candidates(p, [p,p], [1,0], [1.5],[1.75],[2.0]),
                         [("parent",p), ("mean",[1.5]), ("increment",[1.75]),
                          ("refit",[2.0])])

    def test_no_rounding_near_parent(self):
        p, q = [1.0], [math.nextafter(1.0, 2.0)]
        self.assertEqual(named_candidates(p, [p,p], [0,1], p,q,p),
                         [("parent",p), ("increment",q)])

    def test_all_duplicates_no_fake_gate(self):
        p = [1.0]
        named = named_candidates(p, [p,p,p], [0,1,2], p,p,p)
        self.assertEqual(named, [("parent",p)])
        def fail(*args):
            self.fail("unexpected evaluation")
        selected, fields, n = evaluate_candidates(named, 2, 32, 42, 91,
                                                  batch=fail, compare=fail, promote=fail)
        self.assertEqual(selected, p)
        self.assertEqual((n,fields["screen_count"],fields["gate_runs"]), (0,0,0))
        self.assertFalse(fields["accepted"])
        self.assertIsNone(fields["paired"])
        self.assertIsNone(fields["candidate"])

    def test_deduplicated_winner_name_independent_seeds_and_actual_counts(self):
        p, m, i = [1.0], [1.5], [1.25]
        named = named_candidates(p, [p,p,m], [0,1,2], m,i,p)
        self.assertEqual(named, [("parent",p), ("mutant",m), ("increment",i)])
        for validation in (32,4096,250000):
            calls = []
            size = min(500000,4*validation)
            def batch(weights, threads, seed, n, domain):
                calls.append((weights,threads,seed,n,domain))
                if domain == 2:
                    return [{"value":x} for x in (0.1,0.3)], 0
                return [{"rate":0.2},{"rate":0.3 if domain == 0 else 0.1}], 0
            def compare(a,b):
                return {"delta":b["rate"]-a["rate"]}
            def promote(a,b):
                return a["delta"] > 0 and b["delta"] >= 0
            seed, gate = 1000000, 2000000
            weights, fields, n = evaluate_candidates(
                named, 2, validation, seed, gate, batch=batch, compare=compare, promote=promote)
            self.assertEqual(calls, [([m,i],2,seed,validation,2),
                                     ([p,i],2,gate,size,0),
                                     ([p,i],2,gate+500000,size//2,1)])
            self.assertEqual(weights, i)
            self.assertEqual(fields["method"], "increment")
            self.assertFalse(fields["accepted"])
            self.assertEqual(fields["screen_count"], 2)
            self.assertEqual(n, 2*validation + 3*size)
            self.assertAlmostEqual(fields["stress_delta"], -0.1)

    def test_single_challenger_still_gets_two_paired_trials(self):
        p, m = [1.0], [1.5]
        calls=[]
        def batch(weights, threads, seed, n, domain):
            calls.append((weights,seed,n,domain))
            return [{"rate":.34},{"rate":.36}],0
        weights, fields, n=evaluate_candidates(
            [('parent',p),('mutant',m)],2,128,1000000,2000000,
            batch=batch, compare=lambda a,b:dict(delta=b["rate"]-a["rate"]),
            promote=lambda a,b:min(a["delta"],b["delta"])>0)
        self.assertEqual(calls,[([p,m],2000000,512,0),([p,m],2500000,256,1)])
        self.assertEqual((weights,fields["method"],fields["screen_count"],n),
                         (m,"mutant",0,1536))
        self.assertTrue(fields["accepted"])


if __name__ == "__main__":
    unittest.main()
