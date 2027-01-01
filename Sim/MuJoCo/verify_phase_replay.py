"""Local regressions for development records only. No data are bundled."""
from unittest.mock import patch
import unittest

from assess_phase import ROOT, GloveOnly, PhasePinch, model_for, read_cases, score
from assess_sampled import perturb
from audit_hold_failures import classify, timeline
from audit_transition_timing import preview_lead
from diagnose_transition_offset import shifted
import audit_sampled_arrivals as arrivals
from phase_lab import PhaseSession
from audit_phase_limit import admission, verify_case
from audit_phase_edges import patterns


def december():
    h = ROOT.parent/"ObjectBridge/GlovePrecision"
    arc = ROOT.parent/"ObjectBridge/GloveAnchorsLive"
    return [arc/"20261209-131856-paired-fixed-wrist", arc/"20261208-212835-paired-7s",
            ROOT/"20261217-164500-416797-B", ROOT/"20261217-170908-930589-B",
            *[h/"UnityPlay"/name for name in ("20261216-180238", "20261216-182117-928",
                                              "20261216-182555-498", "20261216-182849-751")],
            *[h/"Live"/name for name in ("20261214-212539", "20261214-213437",
                                          "20261214-213924", "20261215-195827")]]


class December(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = GloveOnly.load(ROOT/"glove-only.json")
        cls.model = model_for("free")
        cls.cases = {r.name: r for r in read_cases(december(), cls.p.role)}

    def run_pair(self, s, lead=0):
        return [score(s, self.p, self.model, name, lead=lead) for name in ("m", "n")]

    def test_three_rescues(self):
        for name, load, gap in (("20261208-212835-paired-7s#4", 2375, 9.99),
                                ("20261214-212539#14", 0, 2.453),
                                ("20261214-212539#22", 0, 6.084)):
            s = self.cases[name]
            a, b = self.run_pair(s)
            self.assertEqual((a["hit"], a["load_ms"], a["mm"]), (False, load, gap))
            self.assertIn("separated" if load else "never_loaded", classify(a, s))
            self.assertEqual((b["hit"], b["hold_load"], b["bouts"], b["fp_ms"]), (True, 1., 1, 0))
            self.assertEqual(b["recontact_ms"], 0)
            self.assertEqual(len(b["entries"]), 1)
            if load:
                self.assertEqual(a["first_load_ms"], -5114)
                self.assertEqual(b["first_load_ms"], a["first_load_ms"])
                self.assertIn("before_terminal", classify(a, s))
            self.assertTrue(score(s, self.p, self.model, "n", lead=preview_lead(s, self.p))["hit"])

    def test_withdrawal_and_late_contact(self):
        for name, load in (("20261216-182849-751#1", 880), ("20261216-182849-751#7", 685),
                           ("20261216-180238#4", 115)):
            s = self.cases[name]
            a, b = self.run_pair(s)
            self.assertEqual((a["load_ms"], b["load_ms"]), (load, load))
            # 115 ms cumulative force includes an interruption. Neither
            # side of it contains 20 consecutive loaded 5 ms observations.
            self.assertEqual((b["entries"], b["bouts"], b["hit"]),
                             ([], 0 if load == 115 else 1, False))
            flags = classify(b, s)
            self.assertIn("lost_h", flags)
            self.assertIn("separated", flags)
            self.assertEqual("too_late" in flags, load == 115)
            if load == 685:
                unsafe = score(s, self.p, self.model, "n-single")
                self.assertEqual(unsafe["load_ms"]-load, 1110)

    def test_clipping_burst_and_deletion(self):
        s = self.cases["20261214-212539#14"]
        burst = score(perturb(s, "batch"), self.p, self.model, "n")
        self.assertFalse(burst["hit"])
        self.assertIsNotNone(burst["lost_ms"])
        self.assertFalse(score(shifted(s, 5, 5, True), self.p, self.model, "n")["hit"])
        s = self.cases["20261208-212835-paired-7s#4"]
        self.assertFalse(score(perturb(s, "drop"), self.p, self.model, "n")["hit"])

    def test_boundary_and_force_trace(self):
        s = shifted(self.cases["20261214-212539#31"], 5, 5, True)
        for lead in (0, 600):
            a, b = self.run_pair(s, lead)
            self.assertEqual((b["hit"], b["waiting_ms"], b["entries"]), (True, 375, []))
            self.assertEqual(b["clearance_ms"], a["clearance_ms"])
        trace = timeline(s, self.p, self.model, guard=PhasePinch(self.p.axis), lead=600)
        self.assertEqual(trace["load_ms"], b["load_ms"])

    def test_early_limit_and_late_load(self):
        s = self.cases["20261216-182555-498#7"]
        self.assertIsNone(preview_lead(s, self.p))
        for lead in (600, 700, 800, 900):
            self.assertEqual(admission(s, self.p, lead), (True, False, "LIMIT"))
            n = score(s, self.p, self.model, "n", lead=lead)
            self.assertGreater(n["fp_ms"], 1000)
            self.assertEqual(n["bouts"], 2)
            _, nl = verify_case(("probe", s, self.p, lead, False))
            self.assertEqual((nl["fp_ms"], nl["load_ms"], nl["bouts"]), (0, 0, 0))
        s = self.cases["20261208-212835-paired-7s#5"]
        dropped = next(r for name, i, r, _ in patterns(s) if name == "drop" and i == 2)
        a, b = self.run_pair(dropped)
        for r in (a, b):
            self.assertEqual((r["load_ms"], r["release_load_ms"], r["hit"]), (437, 773, False))

    def check_stream(self, condition):
        # Swap only the two test factories, leaving both frozen implementations intact.
        with (patch.object(arrivals, "SampledSession", PhaseSession),
              patch.object(arrivals, "SampledPinch", PhasePinch)):
            name, ticks = arrivals.parity_group((list(self.cases.values()), self.p, condition))
        self.assertEqual((name, ticks), (condition, 241406))

    def test_fixed_stream(self):
        self.check_stream("fixed")

    def test_batch_stream(self):
        self.check_stream("batch")

    def test_drop_stream(self):
        self.check_stream("drop")


if __name__ == "__main__":
    unittest.main()
