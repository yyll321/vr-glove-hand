"""Opt-in regressions for the local December development set, never for holdout data."""
import unittest

from assess_sampled import ROOT, GloveOnly, model_for, perturb, read_cases, score
from audit_guarded_session import windows
from audit_packet_timing import scan
from audit_sampled_arrivals import parity
from diagnose_transition_offset import shifted
from wa100_sampled import SampledPinch


class DecemberRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = GloveOnly.load(ROOT/"glove-only.json")
        cls.model = model_for("free")
        h = ROOT.parent/"ObjectBridge/GlovePrecision"
        folders = [h/"Live/20261214-212539", h/"Live/20261215-195827",
                   h/"UnityPlay/20261216-182849-751"]
        cls.cases = {s.name: s for s in read_cases(folders, cls.p.role)}
        cls.case = cls.cases["20261214-212539#31"]

    def test_early_h_and_offset(self):
        lead = windows(self.case, self.p)["leads"][250]
        self.assertEqual(lead, 600)
        self.assertTrue(score(self.case, self.p, self.model, "l")["hit"])
        early = score(self.case, self.p, self.model, "l", lead=lead)
        self.assertFalse(early["hit"])
        self.assertEqual(early["waiting_ms"], 400)
        for delta, limit in ((0, False), (5, False), (5, True), (-5, True)):
            rec = shifted(self.case, delta, delta, limit)
            row = score(rec, self.p, self.model, "m", lead=lead)
            self.assertTrue(row["hit"])
            self.assertEqual((row["fp_ms"], row["bouts"]), (0, 1))
            self.assertLess(row["waiting_ms"], 400)
        parity(shifted(self.case, 5, 5, True), self.p, self.model, lead)

    def test_too_early_hint_leaves_load(self):
        rec = self.cases["20261215-195827#1"]
        leads = windows(rec, self.p)["leads"]
        self.assertIsNone(leads[250])
        row = score(rec, self.p, self.model, "l", lead=leads[200])
        self.assertFalse(row["hit"])
        self.assertEqual(row["release_load_ms"], 858)

    def test_repeat_and_withdrawal(self):
        rec = self.cases["20261216-182849-751#7"]
        k, l, m = [score(rec, self.p, self.model, name) for name in ("k", "l", "m")]
        self.assertEqual((k["bouts"], l["bouts"], m["bouts"]), (2, 1, 1))
        self.assertFalse(any(r["hit"] for r in (k, l, m)))
        self.assertLess(m["load_ms"], l["load_ms"])
        self.assertEqual(m["withdrawals"], 1)

    def test_no_double_counting_a_long_packet_interval(self):
        rec = self.cases["20261215-195827#4"]
        self.assertTrue(score(rec, self.p, self.model, "m")["hit"])
        folder = ROOT.parent/"ObjectBridge/GloveAnchorsLive/20261209-131856-paired-fixed-wrist"
        pairs = read_cases([folder], self.p.role)
        for s in pairs:
            row = score(perturb(s, "drop"), self.p, self.model, "m")
            self.assertIsNone(row["lost_ms"])
            self.assertEqual(row["fp_ms"], 0)
            if s.name.endswith("#1"):
                self.assertTrue(row["hit"])

    def test_batched_approach_can_still_lose_h(self):
        rec = self.cases["20261214-212539#14"]
        row = scan(perturb(rec, "batch"), SampledPinch(self.p.axis))
        self.assertIn("lost", row)
        self.assertNotIn("close", row)


if __name__ == "__main__":
    unittest.main()
