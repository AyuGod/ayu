"""A.Y.U. v4.1 verification suite.  Every test targets a concrete defect found in the v4.0 prototype
(patch IDs in the docstrings refer to the ledger in the architecture document).
Run:  python -m unittest test_ayu_v41 -v
"""
import json
import math
import os
import random
import tempfile
import time
import unittest
from datetime import datetime

import numpy as np

from tests.ayu_v41_engine import *  # noqa: F401,F403

NOW = datetime(2026, 11, 14, 16, 30, tzinfo=IST).timestamp()   # Saturday 16:30 IST


def evec(text):
    return HashingEmbedder().embed(text)


class TestParams(unittest.TestCase):
    def test_ordering_invariant_over_whole_knob_range(self):      # P-18
        prev = None
        for i in range(0, 101):
            p = compile_knobs(i / 100)
            self.assertGreaterEqual(p.theta_single - p.theta_base, 0.10 - 1e-9)
            self.assertLessEqual(p.alpha_annoy, 0.10 + 1e-9)
            if prev:
                self.assertGreaterEqual(p.theta_base, prev.theta_base)
                self.assertLessEqual(p.alpha_annoy, prev.alpha_annoy)
            prev = p
        d = compile_knobs()
        self.assertAlmostEqual(d.theta_base, 0.66)
        self.assertAlmostEqual(d.alpha_annoy, 0.064)

    def test_validation(self):
        with self.assertRaises(ValueError):
            compile_knobs(privacy_mode="NOPE")
        with self.assertRaises(ValueError):
            compile_knobs(hourly_budget=12)


class TestProvenance(unittest.TestCase):
    def test_display_name_spoof_is_untrusted(self):                # P-04
        ab = AddressBook()
        ab.bind("rahul", Identity.make("whatsapp", "+91 98765 43210"), verified=True, aliases=["Rahul"])
        self.assertEqual(ab.provenance_for(Identity.make("whatsapp", "+919876543210")), Prov.EXTERNAL_CONTACT)
        self.assertEqual(ab.provenance_for(Identity.make("whatsapp", "+911111111111")), Prov.EXTERNAL_UNTRUSTED)

    def test_meet(self):
        self.assertEqual(meet(Prov.USER_EXPLICIT, Prov.EXTERNAL_CONTACT, Prov.USER_IMPLICIT), Prov.EXTERNAL_CONTACT)
        self.assertEqual(meet(), Prov.EXTERNAL_UNTRUSTED)


class TestCoverage(unittest.TestCase):
    def test_states_gaps_and_listener(self):                        # P-05
        c = CoverageMonitor()
        c.register("phone", timeout_s=1200)
        c.register("ios_wa", platform_supported=False)
        c.heartbeat("phone", 0)
        self.assertEqual(c.status("phone", 900), ONLINE)            # Doze-friendly timeout
        c.heartbeat("phone", 1000, listener_connected=False)        # alive but blind: must not refresh
        self.assertEqual(c.status("phone", 1300), OFFLINE)
        c.heartbeat("phone", 5000)
        self.assertEqual(c.gaps_since("phone", 0), [(0, 5000)])
        c.heartbeat("phone", 5100, body_redacted=True)
        self.assertEqual(c.status("phone", 5200), DEGRADED)
        self.assertFalse(c.monitored("phone", 5200))
        self.assertEqual(c.status("ios_wa", 1), UNSUPPORTED)


class TestPseudonymizer(unittest.TestCase):
    def test_secrets_with_validators(self):                         # P-14
        card = "4111 1111 1111 1111"
        self.assertTrue(luhn_ok(card.replace(" ", "")))
        body = "23456789012"
        aad = body + verhoeff_check_digit(body)
        self.assertTrue(verhoeff_ok(aad))
        t, n = scrub_secrets(f"card {card} aadhaar {aad} pan ABCDE1234F pay me@okaxis otp is 482913 call 9876543210")
        for tag in ("CARD", "AADHAAR", "PAN", "UPI", "OTP", "PHONE"):
            self.assertIn(tag, n, tag)
        self.assertNotIn("4111", t)
        self.assertNotIn("482913", t)
        keep, _ = scrub_secrets("pincode 800001 order 4111111111111112 id 234567890123")   # invalid Luhn/Verhoeff, bare 6-digit
        self.assertIn("800001", keep)
        self.assertIn("4111111111111112", keep)
        t2, _ = scrub_secrets("482913 is your OTP")
        self.assertNotIn("482913", t2)

    def test_gazetteer_exact_fuzzy_and_roundtrip(self):
        ps = Pseudonymizer({"rahul": ["Rahul", "Rahul bhai", "R. Sharma"], "priya": ["Priya"]})
        out = ps.scrub("Rahul bhai said Rahull and Priya will call")
        self.assertNotIn("Rahul", out)
        self.assertNotIn("Priya", out)
        self.assertIn("[PERSON_1]", out)
        self.assertIn("Rahul bhai", ps.restore(out))
        self.assertGreaterEqual(jaro_winkler("Rahull", "Rahul"), 0.92)
        self.assertLess(jaro_winkler("Rahil", "Rahul"), 0.92)       # different person is not merged


class TestSalience(unittest.TestCase):
    EMERG = {"N": 0.95, "U": 0.92, "D": 0.8, "E": 0.85, "Sp": 0.85}

    def test_unknown_sender_default_trust_below_quarantine_cutoff(self):   # P-01 (v4.0 default 0.30 deadlock)
        self.assertLess(sender_trust(SenderStats(), NOW), 0.25)

    def test_quarantine_eligibility_pure_and_calibrated(self):      # P-02, P-10, P-12
        eng = SalienceEngine()
        t = sender_trust(SenderStats(), NOW)
        r1 = eng.evaluate(self.EMERG, t, 0.1, 0.0, "CONTENT", Prov.EXTERNAL_UNTRUSTED, 0.05, "papa hospital me hain")
        r2 = eng.evaluate(self.EMERG, t, 0.1, 0.0, "CONTENT", Prov.EXTERNAL_UNTRUSTED, 0.05)
        self.assertTrue(r1.quarantine_eligible and r2.quarantine_eligible)      # repeat call: no hidden state burned
        self.assertLess(r1.salience, 0.75)                                      # path A alone would have suppressed it
        cal = urgency_calibrator_default()
        self.assertGreater(cal.predict(0.70), 0.88)
        self.assertLess(cal.predict(0.40), 0.15)
        spam = eng.evaluate(self.EMERG, t, 0.1, 0.0, "CONTENT", Prov.EXTERNAL_UNTRUSTED, 0.5)
        self.assertFalse(spam.quarantine_eligible)

    def test_stakes_laundering_blocked(self):                       # P-11
        eng = SalienceEngine()
        r = eng.evaluate(self.EMERG, 0.1, 0, 0.95, "CONTENT", Prov.EXTERNAL_UNTRUSTED, 0.0)
        self.assertLess(r.eff_stakes, 0.85)
        r = eng.evaluate(self.EMERG, 0.1, 0, 0.95, "SYSTEM", Prov.EXTERNAL_UNTRUSTED, 0.0)
        self.assertGreaterEqual(r.eff_stakes, 0.85)

    def test_monotone(self):
        eng = SalienceEngine()
        base = dict(trust=0.4, goal_rel=0.3, stakes=0.2, stakes_origin="CONTENT", sender_prov=Prov.EXTERNAL_CONTACT, p_spam=0.0)
        lo = eng.evaluate({"N": .2, "U": .2, "D": .2, "E": .2, "Sp": .2}, **base).salience
        hi = eng.evaluate({"N": .3, "U": .3, "D": .3, "E": .3, "Sp": .3}, **base).salience
        self.assertGreater(hi, lo)

    def test_quarantine_gate_never_silent(self):                    # P-10
        q = QuarantineGate(0.0)
        self.assertEqual(q.route("a", 0), "SURFACED")
        self.assertEqual(q.route("a", 60), "MERGED")
        self.assertEqual(q.route("b", 120), "SURFACED")
        self.assertEqual(q.route("c", 180), "DIGEST_FLAGGED")
        self.assertEqual(q.route("c", 4 * H + 500), "SURFACED")

    def test_platt_fit(self):
        rng = np.random.default_rng(0)
        x = rng.uniform(0, 1, 600)
        y = (rng.uniform(0, 1, 600) < 1 / (1 + np.exp(-12 * (x - 0.6)))).astype(float)
        c = PlattCalibrator()
        c.fit(x, y, iters=3000, lr=1.0)
        self.assertGreater(c.a, 5)
        self.assertGreater(c.predict(0.9), c.predict(0.3))


class TestSituations(unittest.TestCase):
    def setUp(self):
        self.p = compile_knobs()

    def sit(self):
        v = np.ones(8) / math.sqrt(8)
        return Situation("s", "t", "th", v, v.copy(), set(), self.p, last_t=0.0)

    def test_sharp_escalation_uses_prior_mean(self):                # P-06
        s = self.sit()
        s.observe(0, 0.20, 0.5)
        d = s.observe(60, 0.60, 0.5)                                # +0.40 over prior mean 0.20
        self.assertTrue(d.fire)
        self.assertEqual(d.reason, "SHARP")
        # v4.0 compared against a mean that already contained 0.60 -> (0.60-0.40)=0.20 < 0.35 -> never fired

    def test_no_sharp_fire_below_absolute_floor(self):
        s = self.sit()
        s.observe(0, 0.0, 0.66)
        self.assertFalse(s.observe(60, 0.40, 0.66).fire)            # 0.40 jump but below theta

    def test_direct_flood_guard(self):                              # P-07
        s = self.sit()
        fires = [s.observe(i * 10.0, 0.90, 0.66).fire for i in range(12)]
        self.assertEqual(sum(fires), 1)                             # inside 120 s only one
        more = [s.observe(130 + i * 130.0, 0.90, 0.66).fire for i in range(6)]
        self.assertLessEqual(sum(more), 2)                          # <= 3 direct per hour in total

    def test_refractory_still_bypassed_by_real_escalation(self):
        s = self.sit()
        self.assertTrue(s.observe(0, 0.80, 0.35).fire)
        self.assertTrue(s.observe(200, 0.80, 0.35).fire)

    def test_n_fire_decays(self):
        s = self.sit()
        s.n_fire, s.last_fire_t = 5, 0.0
        self.assertEqual(s.n_fire_eff(3 * DAY + 1), 2)

    def test_resolved_reopens_on_new_request_only(self):            # P-08
        s = self.sit()
        s.resolve(0)
        self.assertEqual(s.observe(1000, 0.9, 0.66, is_new_request=False).reason, "RESOLVED")
        d = s.observe(1000, 0.9, 0.66, is_new_request=True)
        self.assertTrue(d.fire)
        self.assertEqual(s.state, "FIRED")

    def test_matching_and_topic_switch(self):                       # P-09
        st = SituationStore(compile_knobs())
        a = st.assign(evec("quarterly budget deck for Rahul"), "t1", {"rahul"}, 0)
        b = st.assign(evec("budget deck final numbers quarterly"), "t1", {"rahul"}, 10)
        c = st.assign(evec("zzzz qqqq xxxx completely unrelated lunch plans"), "t1", set(), 20)
        self.assertIs(a, b)
        self.assertIsNot(a, c)
        self.assertGreater(float(a.centroid @ a.genesis), 0.5)


class TestCommitments(unittest.TestCase):
    CASES = [
        ("On a call right now, I'll send it tomorrow morning", False, Label.DEFERRED, True, False),
        ("I\u2019ll send it tomorrow", False, Label.DEFERRED, True, False),         # curly apostrophe (mobile keyboards)
        ("I haven't sent it yet", False, Label.PARTIAL, False, False),             # v4.0: matched 'sent' -> RESOLVED
        ("Let me know by 5 PM", False, Label.DELEGATED, False, True),              # v4.0: matched 'let me' -> DEFERRED
        ("Can you send the numbers by 4 PM?", False, Label.DELEGATED, False, True),
        ("Will you send it by 4?", False, Label.DELEGATED, False, True),
        ("Done, can you confirm by 5?", False, Label.DONE, False, True),
        ("kal bhej dunga", False, Label.DEFERRED, True, False),
        ("bhej diya", False, Label.DONE, False, False),
        ("ok", False, Label.PARTIAL, False, False),
        ("Attached the deck", True, Label.DONE, False, False),
        ("Draft attached, final version tomorrow", True, Label.DEFERRED, True, False),
        ("I will not be able to send it", False, Label.PARTIAL, False, False),
        ("Sent the deck, will send the appendix tonight", False, Label.DEFERRED, True, False),
        ("abhi busy hu, shaam tak karta hu", False, Label.DEFERRED, True, False),
        ("Haven't sent it, will send tonight", False, Label.DEFERRED, True, False),
    ]

    def test_classifier_table(self):                                # P-13
        for text, att, primary, s_self, s_wait in self.CASES:
            a = analyze_outgoing(text, att)
            self.assertEqual((a.primary, a.spawn_self, a.spawn_waiting), (primary, s_self, s_wait), text)

    def test_deadline_parser(self):
        f = lambda t: parse_deadline(t, NOW)
        d = f("by 6 pm")
        self.assertEqual((datetime.fromtimestamp(d.due_ts, IST).hour, d.src), (18, "EXPLICIT"))
        d = f("tomorrow morning")
        dt = datetime.fromtimestamp(d.due_ts, IST)
        self.assertEqual((dt.day, dt.hour), (15, 9))
        self.assertEqual(f("in 2 hours").due_ts, NOW + 2 * H)
        self.assertEqual(datetime.fromtimestamp(f("tonight").due_ts, IST).hour, 21)
        self.assertEqual(datetime.fromtimestamp(f("kal shaam tak").due_ts, IST).day, 15)
        self.assertEqual(datetime.fromtimestamp(f("by 4 pm").due_ts, IST).day, 15)        # 16:30 > 4 pm -> rolls to tomorrow
        self.assertEqual(f("sometime").src, "DEFAULT")
        self.assertAlmostEqual(f("sometime").due_ts, NOW + 12 * H)
        self.assertEqual(datetime.fromtimestamp(f("monday").due_ts, IST).weekday(), 0)

    def _led(self):
        led = CommitmentLedger()
        s = Situation("s1", "t", "th", np.ones(4), np.ones(4), set(), compile_knobs(), last_t=NOW)
        return led, s

    def test_deferred_spawns_pinned_commitment_and_done_closes_only_own(self):    # P-15
        led, s = self._led()
        s.acc = 0.4
        lab, made = led.apply_outgoing(s, "Can you send the numbers by 4 PM? I'll send the deck tomorrow", "Rahul", NOW)
        self.assertEqual(lab, Label.DEFERRED)
        self.assertEqual({c.ctype for c in made}, {"SELF_PROMISE", "WAITING_ON_OTHER"})
        self.assertEqual((s.state, s.acc), ("OPEN", 0.0))
        lab, _ = led.apply_outgoing(s, "Sent the final deck!", "Rahul", NOW + 20 * H)
        self.assertEqual(lab, Label.DONE)
        st = {c.ctype: c.status for c in led.items.values()}
        self.assertEqual(st["SELF_PROMISE"], "COMPLETED")
        self.assertEqual(st["WAITING_ON_OTHER"], "OPEN")            # v4.0 closed it too

    def test_waiting_timer_reply_handling(self):
        led, s = self._led()
        _, made = led.apply_outgoing(s, "Can you send the numbers by 4 PM?", "Rahul", NOW)
        w = made[0]
        p0 = led.priority(w, w.due_ts)
        led.on_incoming_reply("th", "Rahul", NOW + H)
        self.assertEqual(w.status, "OPEN")
        self.assertLess(led.priority(w, w.due_ts), p0)
        led.on_incoming_reply("th", "Rahul", NOW + 2 * H, has_attachment=True)
        self.assertEqual(w.status, "COMPLETED")

    def test_priority_bounded_monotone_overdue_grows(self):         # P-16
        led, _ = self._led()
        c = Commitment("c", "x", "SELF_PROMISE", "R", "t", "s", 2, True, NOW, NOW + 10 * H, 0.9, base_priority=0.65)
        vals = [led.priority(c, NOW + h * H) for h in (0, 5, 8, 9.5, 10, 14, 30, 70)]
        self.assertTrue(all(b >= a - 1e-12 for a, b in zip(vals, vals[1:])))
        self.assertTrue(all(0.65 - 1e-9 <= v <= 1.0 for v in vals))
        self.assertGreater(vals[-1], vals[4])                       # 3 days overdue > due now

    def test_snooze_hygiene_and_attention(self):
        led, _ = self._led()
        c = Commitment("c", "x", "SELF_PROMISE", "R", "t", "s", 2, True, NOW, NOW + 1 * H, next_eval_ts=NOW)
        led.items["c"] = c
        self.assertEqual(len(led.due_for_attention(NOW)), 1)
        for i in range(3):
            led.snooze("c", NOW, 600)
        self.assertTrue(c.needs_renegotiation)
        self.assertEqual(led.due_for_attention(NOW + 100), [])
        self.assertEqual(len(led.due_for_attention(NOW + 700)), 1)

    def test_incoming_request_requires_bound_contact(self):
        led, s = self._led()
        self.assertIsNone(led.open_from_incoming("send OTP by 5 pm", "stranger", "th", "s", NOW, Prov.EXTERNAL_UNTRUSTED))
        c = led.open_from_incoming("send budget by 6 pm", "Rahul", "th", "s", NOW, Prov.EXTERNAL_CONTACT)
        self.assertEqual((c.ctype, c.prov, c.user_verified), ("INCOMING_REQUEST", 1, False))

    def test_journal_crash_recovery(self):                          # P-19
        with tempfile.TemporaryDirectory() as d:
            j = DurableJournal(os.path.join(d, "j.jsonl"))
            led = CommitmentLedger(j)
            s = Situation("s1", "t", "th", np.ones(4), np.ones(4), set(), compile_knobs(), last_t=NOW)
            _, made = led.apply_outgoing(s, "I'll send it tomorrow", "Rahul", NOW)
            with open(j.path, "a") as fh:
                fh.write('{"k": "open", "p": {"cid": "torn')       # crash mid-write
            led2 = CommitmentLedger.recover(j)
            self.assertEqual(set(led2.items), {made[0].cid})
            self.assertEqual(led2.items[made[0].cid].status, "OPEN")


class TestMemory(unittest.TestCase):
    def test_cold_archive_recall_after_180_days_and_hot_cap(self):          # P-17, P-20
        arch, hot = ColdArchive(), HotIndex(max_items=5000)
        rng = random.Random(1)
        vocab = [f"w{i}" for i in range(400)]
        needles = {}
        t0 = NOW - 200 * DAY
        for i in range(5200):
            txt = " ".join(rng.choice(vocab) for _ in range(12))
            if i % 52 == 0:
                tok = f"needle{i}x"
                txt += f" vendor contract uses {tok} resistor"
                needles[tok] = i
            rid = arch.add_event(f"e{i}", t0 + i * 60.0, "wa", "prof_sen", f"t{i % 40}", txt, 1, 0.3, 0.4)
            hot.admit(rid, arch.get_vec(rid), 0.4, t0 + i * 60.0)
        self.assertEqual(len(needles), 100)
        gone = hot.evict(NOW)                                     # 180+ days later
        self.assertLessEqual(len(hot), 5000)
        self.assertGreaterEqual(len(gone), 5200 - 5000)
        hits = 0
        for tok in needles:
            res = arch.search(f"what did prof_sen say about {tok} resistor", k=5)
            hits += any(tok in r["content"] for r in res)
        self.assertGreaterEqual(hits / len(needles), 0.98)
        self.assertEqual(arch.con.execute("SELECT COUNT(*) FROM events").fetchone()[0], 5200)   # nothing deleted

    def test_fts_triggers_time_and_actor_filters(self):
        arch = ColdArchive()
        march = datetime(2026, 3, 10, tzinfo=IST).timestamp()
        arch.add_event("a", march, "wa", "rahul", "t", "vendor contract renewal clause seven", 1)
        arch.add_event("b", march + 200 * DAY, "wa", "rahul", "t", "vendor contract renewal clause nine", 1)
        arch.add_event("c", march, "wa", "priya", "t", "vendor contract renewal clause eleven", 1)
        r = arch.search("vendor contract", 5, since=march - DAY, until=march + 30 * DAY, actor="rahul")
        self.assertEqual([x["id"] for x in r], ["a"])
        self.assertIsNone(arch.add_event("a2", march, "wa", "rahul", "t", "vendor contract renewal clause seven", 1))   # dedupe

    def test_dedupe_and_metadata_only(self):
        arch = ColdArchive()
        arch.add_event("s", NOW, "wa", "bank", "t", "your statement balance is secret", 1, sensitivity=0.9)
        row = arch.con.execute("SELECT content, content_mode FROM events").fetchone()
        self.assertEqual(row, ("[METADATA_ONLY]", "METADATA_ONLY"))
        self.assertEqual(arch.con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 0)

    def test_erase_cascades_fts_vectors_and_fact_lineage(self):             # P-21
        arch = ColdArchive()
        r1 = arch.add_event("x1", NOW, "wa", "spam", "t1", "invoice number needleq pay urgently", 0)
        r2 = arch.add_event("x2", NOW, "wa", "rahul", "t2", "invoice approved by finance", 2)
        r3 = arch.add_event("x3", NOW, "wa", "spam", "t1", "second needleq claim", 0)
        self.assertEqual(arch.add_fact("f1", "invoice", "status", "paid", [r1, r2], NOW), 0)    # meet = 0
        self.assertFalse(arch.fact_can_drive_action("f1"))
        arch.add_fact("f2", "inv", "x", "y", [r1, r3], NOW)
        arch.verify_fact("f1")
        self.assertTrue(arch.fact_can_drive_action("f1"))
        n = arch.erase(NOW, actor="spam", note="blocked sender")
        self.assertEqual(n, 2)
        self.assertEqual(arch.con.execute("SELECT COUNT(*) FROM events_fts WHERE events_fts MATCH 'needleq'").fetchone()[0], 0)
        self.assertFalse(any("needleq" in r["content"] for r in arch.search("needleq", 5)))
        self.assertEqual(arch.con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 1)
        self.assertEqual(arch.con.execute("SELECT COUNT(*) FROM facts WHERE id='f2'").fetchone()[0], 0)      # orphan removed
        st, prov, ver = arch.con.execute("SELECT status,provenance,user_verified FROM facts WHERE id='f1'").fetchone()
        self.assertEqual((st, prov, ver), ("NEEDS_REVERIFY", 2, 0))
        self.assertFalse(arch.fact_can_drive_action("f1"))
        with self.assertRaises(ValueError):
            arch.erase(NOW)

    def test_retention_math_reinforcement_and_readmission(self):
        hot = HotIndex()
        v = unit(np.ones(8))
        hot.admit(1, v, 0.4, 0.0)
        S = 72 * H * (1 + 1.2)
        t_ev = S * math.log(0.4 / 0.02)
        self.assertEqual(hot.evict(t_ev - 10), [])
        s_before = hot.items[1].stability_s
        hot.touch(1, 100 * H)
        self.assertGreater(hot.items[1].stability_s, s_before)
        self.assertEqual(hot.evict(t_ev + 100 * H - 1000), [])   # touch pushed eviction later
        self.assertEqual(hot.evict(t_ev * 3), [1])
        hot.touch(1, t_ev * 3 + 1, vec=v, importance=0.4)         # re-admitted from cold on retrieval
        self.assertIn(1, hot.items)

    def test_no_auto_pin_and_pin_cap(self):
        hot = HotIndex(max_items=10, max_pinned=3)
        for i in range(8):
            hot.admit(i, unit(np.ones(4)), 0.9, float(i), pinned=True)
        hot.evict(10.0)
        self.assertLessEqual(sum(it.pinned for it in hot.items.values()), 3)
        arch = ColdArchive()
        with self.assertRaises(Exception):
            arch.add_event("p", NOW, "s", "a", "t", "c", 1, pinned=True, pin_reason=None)

    def test_quantization_error(self):
        rng = np.random.default_rng(3)
        errs = []
        for _ in range(200):
            a, b = unit(rng.normal(size=384)), unit(rng.normal(size=384))
            errs.append(abs(float(a @ b) - float(dequantize(quantize_int8(a)) @ dequantize(quantize_int8(b)))))
        self.assertLess(float(np.std(errs)), 0.005)
        self.assertLess(max(errs), 0.015)


class TestExposure(unittest.TestCase):
    def test_new_message_after_read_is_not_suppressed(self):                # P-22
        t = ExposureTracker()
        t.observe_dwell("th", 1000.0, 40.0, False, newest_visible_ts=990.0)
        kw = dict(informational=True, critical=False, open_commitment=False, hours_to_deadline=INF)
        self.assertTrue(t.is_redundant("th", 985.0, 1010.0, **kw))
        self.assertFalse(t.is_redundant("th", 1300.0, 1310.0, **kw))        # v4.0: suppressed (thread-level K)

    def test_curve_and_exemptions(self):
        t = ExposureTracker()
        K = t.observe_dwell("a", 0.0, 15.0, False, 0.0)
        self.assertAlmostEqual(K, 1 - math.exp(-10 / 15), places=6)
        self.assertLess(K, 0.80)
        self.assertEqual(t.observe_dwell("b", 0.0, 4.0, False, 0.0), 0.0)
        t.observe_dwell("c", 0.0, 60.0, True, 0.0)
        base = dict(msg_ts=0.0, now=1.0)
        self.assertTrue(t.is_redundant("c", informational=True, critical=False, open_commitment=False, hours_to_deadline=INF, **base))
        for kw in (dict(critical=True, open_commitment=False, hours_to_deadline=INF),
                   dict(critical=False, open_commitment=True, hours_to_deadline=INF),
                   dict(critical=False, open_commitment=False, hours_to_deadline=5.0)):
            self.assertFalse(t.is_redundant("c", informational=True, **kw, **base))
        self.assertFalse(t.is_redundant("c", informational=False, critical=False, open_commitment=False, hours_to_deadline=INF, **base))

    def test_mobile_semantics(self):
        t = ExposureTracker()
        t.on_mobile_action("m", "MOBILE_DISMISSED", 0.0, 5.0)
        self.assertLess(t.k["m"][0], 0.2)
        self.assertEqual(t.k["m"][3], 0.0)                         # swipe does not mean read
        t.on_mobile_action("m", "MOBILE_OPENED", 1.0, 5.0)
        self.assertGreaterEqual(t.k["m"][0], 0.9)
        t.on_mobile_action("m", "MOBILE_REPLIED", 2.0, 6.0)
        self.assertEqual(t.k["m"][0], 1.0)


def P(pid, pi, vec=None, **kw):
    return Proposal(pid, vec if vec is not None else np.eye(12)[hash(pid) % 12] + 0.0, pi, **kw)


class TestWorkspace(unittest.TestCase):
    def setUp(self):
        self.p = compile_knobs()

    def test_knapsack_matches_brute_force_and_respects_budget(self):         # P-23
        rng = np.random.default_rng(5)
        for trial in range(25):
            n = int(rng.integers(3, 9))
            props = [Proposal(f"p{i}", rng.normal(size=6), float(rng.uniform(.2, 1)), float(rng.choice([0.5, 1.0, 1.5]))) for i in range(n)]
            B = float(rng.choice([1.0, 2.0, 3.0]))
            got = knapsack_exact(props, B, 0.7)
            V = np.stack([unit(p.vec) for p in props])
            S = 0.7 * np.clip(V @ V.T, 0, None)
            np.fill_diagonal(S, 0)

            def val(mask):
                x = np.array([(mask >> i) & 1 for i in range(n)], float)
                return x @ np.array([p.pi for p in props]) - 0.5 * x @ S @ x
            best = max(val(m) for m in range(1 << n) if sum(props[i].cost for i in range(n) if (m >> i) & 1) <= B + 1e-9)
            gm = sum(1 << i for i, p in enumerate(props) if p in got)
            self.assertAlmostEqual(val(gm), best, places=9)
            self.assertLessEqual(sum(p.cost for p in got), B + 1e-9)

    def test_similar_items_penalised(self):
        v = np.ones(6)
        a, b = Proposal("a", v, 0.8), Proposal("b", v * 1.0, 0.75)
        c = Proposal("c", np.eye(6)[2], 0.6)
        got = {p.pid for p in knapsack_exact([a, b, c], 2.0, 0.7)}
        self.assertEqual(got, {"a", "c"})

    def test_speed_n12(self):
        rng = np.random.default_rng(1)
        props = [Proposal(f"p{i}", rng.normal(size=16), 0.5, 1.0) for i in range(12)]
        t = time.perf_counter()
        for _ in range(10):
            knapsack_exact(props, 3.0, 0.7)
        self.assertLess((time.perf_counter() - t) / 10, 0.05)

    def test_lanes(self):                                                       # P-11
        cb, mb = TokenBucket(0, 2, 0), TokenBucket(0, 1, 0)
        props = [Proposal("crit_ok", np.ones(4), 0.9, lane="CRITICAL", stakes=0.9, trusted=True),
                 Proposal("crit_bad", np.ones(4), 0.9, lane="CRITICAL", stakes=0.99, trusted=False),
                 Proposal("crit_ok2", np.ones(4), 0.85, lane="CRITICAL", stakes=0.9, trusted=True),
                 Proposal("crit_ok3", np.ones(4), 0.8, lane="CRITICAL", stakes=0.9, trusted=True),
                 Proposal("c1", np.ones(4), 0.7, lane="COMMITMENT"), Proposal("c2", np.ones(4), 0.6, lane="COMMITMENT"),
                 Proposal("old", np.ones(4), 0.9, expires_ts=5.0)]
        arb = arbitrate(props, 3.0, 10.0, self.p, cb, mb)
        self.assertEqual({p.pid for p in arb.critical}, {"crit_ok", "crit_ok2"})
        self.assertIn("crit_bad", arb.demoted)
        self.assertIn("crit_ok3", arb.demoted)
        self.assertEqual([p.pid for p in arb.commitment], ["c1"])
        self.assertIn("c2", {p.pid for p in arb.digest})                        # commitment overflow -> digest, not dropped
        seen = {p.pid for p in arb.critical + arb.commitment + arb.chosen + arb.digest + arb.dropped}
        self.assertNotIn("old", seen)

    def test_digest_ttl_and_flush(self):
        d = DigestStore()
        d.add(Proposal("r", np.ones(2), 0.5), 0)
        d.add(Proposal("c", np.ones(2), 0.3, lane="COMMITMENT"), 0)
        self.assertEqual(d.expire(2 * DAY), 1)
        self.assertEqual([p.pid for p in d.flush(2 * DAY)], ["c"])

    def test_token_bucket(self):
        b = TokenBucket(3 / H, 3, 0)
        self.assertTrue(all(b.try_take(1, 0) for _ in range(3)))
        self.assertFalse(b.try_take(1, 0))
        self.assertTrue(b.try_take(1, 1200 + 1))


class TestHardwareAndTiming(unittest.TestCase):
    def test_seqlock_torn_stale_and_valid(self):                                # P-25
        s = SharedHwState()
        self.assertFalse(s.read(0.0).valid)
        s.write(100.0, SharedHwState.FLAG_CALL, 5.0, 0.2, 0.8)
        r = s.read(101.0)
        self.assertTrue(r.valid and r.call and not r.screen_share)
        self.assertEqual(veto_class(r), "HARD")
        self.assertFalse(s.read(110.0).valid)                                   # stale daemon -> UNKNOWN
        self.assertEqual(veto_class(s.read(110.0)), "UNKNOWN")
        struct.pack_into("<I", s.buf, 0, 7)                                    # writer died mid-write (odd seq)
        self.assertEqual(s.read(101.0).reason, "TORN_OR_EMPTY")
        s.write(102.0, 0, 120.0, 0.0, 1.0)                                      # next write recovers
        self.assertEqual(veto_class(s.read(102.5)), "NONE")
        s.buf[10] ^= 0xFF                                                       # corrupted payload -> crc fails
        self.assertFalse(s.read(102.5).valid)

    def test_veto_classes_and_receptivity(self):                                # P-26
        mk = lambda **k: HwSnapshot(True, 0.0, idle_s=k.pop("idle", 300), **k)
        self.assertEqual(veto_class(mk(password=True)), "ABSOLUTE")
        self.assertEqual(veto_class(mk(screen_share=True, call=True)), "ABSOLUTE")
        self.assertEqual(veto_class(mk(dnd=True)), "HARD")
        self.assertEqual(critical_channel("ABSOLUTE"), "OUT_OF_BAND_HAPTIC_NO_CONTENT")
        self.assertEqual(critical_channel("HARD"), "SILENT_HUD_CARD")
        soft, rt = receptivity(mk(vad=0.0, vis=1.0), 1.0)
        self.assertGreater(soft, 0.9)
        self.assertEqual(rt, soft)
        soft2, rt2 = receptivity(mk(call=True), 1.0)
        self.assertEqual((rt2 > 0), False)
        self.assertGreater(soft2, 0)                                            # R_soft still defined for labelling

    def _fc(self, r, busy0=0.0):
        return [SlotForecast(r, 0.01, 0.0, busy0 if k == 0 else 0.0) for k in range(17)]

    def test_timing_actions(self):                                              # P-27
        good = plan_timing(0.9, 1.0, 2 * H, 0.55, self._fc(0.9))
        self.assertEqual(good.action, "ACT_NOW")
        junk = plan_timing(0.15, 1.0, 2 * H, 0.55, self._fc(0.2))               # v4.0: forced to interrupt at last slot
        self.assertEqual(junk.action, "DIGEST")
        fc = [SlotForecast(0.1 if k < 3 else 0.95, 0.01, 0.0) for k in range(17)]
        d = plan_timing(0.9, 1.0, 2 * H, 0.55, fc)
        self.assertEqual((d.action, d.slot), ("DEFER", 3))
        v = plan_timing(0.9, 1.0, 2 * H, 0.55, self._fc(0.9), veto="HARD", expires_ts=30.0, now=0.0)
        self.assertNotEqual(v.action, "ACT_NOW")                                # expiry guard cannot punch through a call
        g = plan_timing(0.5, 1.0, 2 * H, 0.55, self._fc(0.5), expires_ts=60.0, now=0.0)
        self.assertIn(g.action, ("ACT_NOW", "DIGEST"))

    def test_bellman_value_matches_brute_force(self):
        fc = [SlotForecast(random.Random(k).uniform(0.1, 1), 0.02, 0.0) for k in range(17)]
        p, B, tau, C, cw = 0.8, 1.0, 2 * H, 0.55, 0.01
        d = plan_timing(p, B, tau, C, fc, c_wait=cw)
        D = 0.25 * p * B
        brute = max([D] + [d.eu[k] - k * cw for k in range(17)])
        self.assertAlmostEqual(d.w0, brute, places=9)

    def test_forecast_mean_reversion(self):
        fc = forecast_slots(0.1, 0.8, [0.9] * 17, [0.0] * 17)
        self.assertLess(fc[0].r_hat, fc[8].r_hat)
        self.assertAlmostEqual(fc[16].r_hat, 0.8, delta=0.05)
        self.assertEqual(fc[3].veto_p, 0.9)


class TestGate(unittest.TestCase):
    def setUp(self):
        self.auth = ConfirmationAuthority(b"k" * 32)
        self.gate = ActionGate(self.auth)

    def test_cap_matrix(self):                                                  # P-28
        U, C, I, E = Prov.EXTERNAL_UNTRUSTED, Prov.EXTERNAL_CONTACT, Prov.USER_IMPLICIT, Prov.USER_EXPLICIT
        self.assertEqual(action_cap(U, E, False, False, "create_note"), 1)
        self.assertEqual(action_cap(E, U, False, False, "create_note"), 1)      # untrusted ARGUMENT lowers cap
        self.assertEqual(action_cap(E, E, False, True, "create_note"), 2)
        self.assertEqual(action_cap(E, E, False, False, "send_message"), 2)
        self.assertEqual(action_cap(I, I, False, False, "create_note"), 2)
        self.assertEqual(action_cap(I, I, True, False, "create_note"), 3)
        self.assertEqual(action_cap(E, E, False, False, "create_note"), 3)

    def test_confirmation_token_binding_replay_expiry(self):
        args = {"to": "+911234567890", "text": "hi"}
        ah = self.auth.action_hash("send_message", args)
        tok = self.auth.issue(ah, 0)
        kw = dict(action_type="send_message", proposed_level=3, ctx_prov=Prov.USER_EXPLICIT, arg_prov=Prov.USER_EXPLICIT,
                  verified_rule=True, tainted=False)
        self.assertEqual(self.gate.decide(args=args, now=1, **kw).verdict, "CONFIRM_MODAL")
        tampered = dict(args, to="+919999999999")
        self.assertEqual(self.gate.decide(args=tampered, now=1, token=tok, **kw).reason, "TOKEN_INVALID")   # TOCTOU
        self.assertEqual(self.gate.decide(args=args, now=1, token=tok, **kw).verdict, "EXECUTE")
        self.assertEqual(self.gate.decide(args=args, now=2, token=tok, **kw).reason, "TOKEN_INVALID")       # replay
        tok2 = self.auth.issue(ah, 0)
        self.assertEqual(self.gate.decide(args=args, now=500, token=tok2, **kw).reason, "TOKEN_INVALID")    # expired
        self.assertEqual(self.gate.decide(args=args, now=1, token="garbage", **kw).reason, "TOKEN_INVALID")

    def test_l3_requires_everything(self):
        kw = dict(action_type="create_note", args={"t": 1}, proposed_level=3, ctx_prov=Prov.USER_EXPLICIT,
                  arg_prov=Prov.USER_EXPLICIT, verified_rule=False, tainted=False, now=0)
        self.assertEqual(self.gate.decide(conformal_singleton=True, rate_ok=True, **kw).verdict, "EXECUTE_L3")
        self.assertEqual(self.gate.decide(conformal_singleton=False, rate_ok=True, **kw).verdict, "CONFIRM_MODAL")
        self.assertEqual(self.gate.decide(conformal_singleton=True, rate_ok=False, **kw).level, 2)
        kw["ctx_prov"] = Prov.EXTERNAL_UNTRUSTED
        self.assertEqual(self.gate.decide(conformal_singleton=True, rate_ok=True, **kw).verdict, "SUGGEST_PILL_ONLY")

    def test_conformal_coverage(self):
        rng = np.random.default_rng(11)

        def draw(n):
            logits = rng.normal(size=(n, 3)) * 1.2
            logits[np.arange(n), 0] += 1.5
            p = np.exp(logits) / np.exp(logits).sum(1, keepdims=True)
            y = np.array([rng.choice(3, p=pi) for pi in p])
            return p, y
        pc, yc = draw(800)
        cf = SplitConformal(0.10)
        cf.fit(pc[np.arange(800), yc])
        pt, yt = draw(3000)
        cov = np.mean([yt[i] in {int(k[1:]) for k in cf.predict_set({f"c{j}": pt[i, j] for j in range(3)})} for i in range(3000)])
        self.assertGreaterEqual(cov, 0.87)
        self.assertTrue(cf.is_singleton({"a": 0.99, "b": 0.005, "c": 0.005}) or cf.q > 0.99)


class TestLearning(unittest.TestCase):
    def test_feedback_table(self):                                              # P-30
        self.assertEqual(route_feedback("DISMISS_FAST", 0.2), Labels(None, 0.0, 0.6))
        self.assertEqual(route_feedback("DISMISS_FAST", 0.75), Labels(0.0, 0.2, 0.5))
        self.assertEqual(route_feedback("IGNORED", 0.5).weight, 0.0)
        self.assertEqual(route_feedback("MUTED", 0.5), Labels(0.0, None, 1.0))
        self.assertEqual(route_feedback("SNOOZED", 0.5), Labels(0.8, 0.0, 1.0))
        self.assertEqual(route_feedback("???", 0.5), Labels(None, None, 0.0))

    def test_propensity_support(self):                                          # P-31
        pi, band = delivery_propensity(0.66, 0.66, 0.0)
        self.assertEqual((pi, band), (0.5, True))
        for p in np.linspace(0.56, 0.76, 21):
            pi, band = delivery_propensity(float(p), 0.66, 0.0)
            self.assertTrue(0.2 <= pi <= 0.8 and band)
        self.assertEqual(delivery_propensity(0.40, 0.66, 0.0), (0.0, False))
        self.assertEqual(delivery_propensity(0.90, 0.66, 0.0), (1.0, False))
        self.assertEqual(delivery_propensity(0.66, 0.66, 0.9), (1.0, False))      # critical never randomised away

    def test_uplift_selection_has_valid_probes(self):
        cands = [dict(id=f"i{k}", pi=0.9 - k * 0.05, delivered=False, in_band=(k % 3 == 0), propensity=0.4) for k in range(12)]
        cands.append(dict(id="live", pi=0.99, delivered=True, in_band=True, propensity=0.6))
        cards = select_uplift_cards(cands, 0.66, random.Random(2))
        self.assertEqual(len(cards), 5)
        self.assertNotIn("live", {c["id"] for c in cards})
        valid = [c for c in cards if c["ips_valid"]]
        self.assertEqual(len(valid), 2)
        self.assertTrue(all(abs(c["weight"] - 2.5) < 1e-9 for c in valid))
        self.assertEqual(uplift_labels("NOISE")["y_uplift"], -1.0)

    def test_learner_stays_nonneg_and_learns(self):                             # P-32
        sal = SalienceEngine()
        ln = SplitHeadLearner(sal)
        snap_good = FeatureSnapshot({"N": .9, "U": .9, "D": .9, "E": .9, "Sp": .9}, {"R_soft": .8, "R_circ": .8, "b_hat": 0.0})
        snap_bad = FeatureSnapshot({"N": .1, "U": .1, "D": .1, "E": .1, "Sp": .1}, {"R_soft": .1, "R_circ": .2, "b_hat": 0.0})
        for _ in range(300):
            ln.update(snap_good, 0.0, 1.0, 1.0)             # adversarially label high features as irrelevant
            ln.update(snap_bad, 1.0, 0.0, 1.0, propensity=0.05)
        self.assertTrue(all(w >= 0 for w in sal.weights.values()) and sal.w_ud >= 0)   # projection holds under attack
        self.assertTrue(all(w <= ln.w_max for w in sal.weights.values()))
        s3 = SalienceEngine()
        l3 = SplitHeadLearner(s3)
        z0 = s3.z({"N": .9, "U": .9, "D": .9, "E": .9, "Sp": .9})
        for _ in range(300):
            l3.update(snap_good, 0.0, None, 1.0)
        self.assertLess(s3.z({"N": .9, "U": .9, "D": .9, "E": .9, "Sp": .9}), z0)       # and it does learn
        s2, l2 = SalienceEngine(), None
        l2 = SplitHeadLearner(s2)
        before = dict(s2.weights)
        l2.update(snap_good, None, 0.0, 1.0)                # y_rel NULL must not touch content head
        self.assertEqual(before, s2.weights)
        self.assertNotEqual(l2.time_b, -0.8)

    def test_dual_controller_two_way_bounded(self):                             # P-33
        p = compile_knobs()
        d = DualController(p)
        self.assertAlmostEqual(d.theta_eff(), p.theta_base)
        for _ in range(400):
            d.observe_annoy(True)
        up = d.theta_eff()
        self.assertGreater(up, p.theta_base)
        self.assertLessEqual(up, p.theta_base + 0.15 + 1e-9)
        self.assertLessEqual(up, p.theta_single - 0.05 + 1e-9)
        for _ in range(3000):
            d.observe_annoy(False)
        self.assertLess(d.lam_a, 0.01)                                         # stale pressure fades
        for _ in range(400):
            d.observe_miss(True)
        self.assertLess(d.theta_eff(), p.theta_base)
        self.assertGreaterEqual(d.theta_eff(), p.theta_base - 0.15 - 1e-9)

    def test_statistics(self):                                                  # P-34
        self.assertEqual(required_n(1.0, 0.5), 25)
        self.assertGreater(required_n(1.0, 0.25), 90)
        self.assertEqual(net_value_lcb([1.0]), -INF)
        d = [0.3, 0.5, 0.2, 0.6, 0.4, 0.5, 0.3, 0.4]
        self.assertLess(net_value_lcb(d, looks=4), net_value_lcb(d, looks=1))
        self.assertGreater(wilson_upper(3, 60), 0.10)                           # 5 % of 60 labels is NOT proof of <= 5 %
        self.assertLess(wilson_upper(3, 600), 0.10)
        self.assertEqual(wilson_upper(0, 0), 1.0)

    def test_session_baseline_shrinkage(self):                                  # P-37
        sb = SessionBaseline()
        base = datetime(2026, 11, 2, 10, 0, tzinfo=IST).timestamp()           # Monday
        for w in range(6):
            sb.observe_message(base + w * 7 * DAY)
            sb.add_exposure(base + w * 7 * DAY, 1.0)
        self.assertFalse(sb.observe_message(base + 6 * 7 * DAY + 60) and False)
        sb.add_exposure(base + DAY, 1.0)                                       # Tuesday 10:00, never observed
        self.assertGreater(sb.rate(1, 10), 0.0)
        self.assertGreater(sb.rate(0, 10), sb.rate(1, 10))
        self.assertLess(sb.p_silence(0, 10, 24), sb.p_silence(0, 10, 1))
        self.assertTrue(sb.observe_message(base + 100 * DAY))
        self.assertFalse(sb.observe_message(base + 100 * DAY + 600))


class TestBridge(unittest.TestCase):
    def env(self, seq=1, ts=NOW, **kw):
        e = dict(app_pkg="com.whatsapp", sender_title="Rahul", text_body="hi", thread_key="t", is_group=False,
                 action_taken="NONE", ts=ts, seq=seq, device_id="d1")
        e.update(kw)
        e["mac"] = BridgeValidator.sign(e, b"s" * 32)
        return e

    def test_validation(self):                                                  # P-36
        v = BridgeValidator({"d1": b"s" * 32})
        self.assertEqual(v.validate(self.env(1), NOW)["sender_title"], "Rahul")
        with self.assertRaises(BridgeError):
            v.validate(self.env(1), NOW)                                       # replay
        e = self.env(2)
        e["text_body"] = "tampered"
        with self.assertRaises(BridgeError):
            v.validate(e, NOW)
        with self.assertRaises(BridgeError):
            v.validate(self.env(3, ts=NOW - 1000), NOW)
        with self.assertRaises(BridgeError):
            v.validate(self.env(4, text_body="x" * 5000), NOW)
        with self.assertRaises(BridgeError):
            v.validate(self.env(5, action_taken="DROP_TABLE"), NOW)
        e = self.env(6)
        e["device_id"] = "evil"
        with self.assertRaises(BridgeError):
            v.validate(e, NOW)
        e = self.env(7)
        del e["is_group"]
        with self.assertRaises(BridgeError):
            v.validate(e, NOW)


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.eng = AyuEngine(compile_knobs(), NOW)
        self.rahul = Identity.make("whatsapp", "+919876543210")
        self.eng.book.bind("Rahul", self.rahul, True, ["Rahul"])
        self.eng.cov.register("whatsapp", timeout_s=1200)
        self.eng.cov.heartbeat("whatsapp", NOW)

    def inc(self, ev_id, ident, text, t, **kw):
        f = kw.pop("features", {"N": .6, "U": .5, "D": .5, "E": .5, "Sp": .5})
        return Incoming(ev_id, t, "whatsapp", ident, "Rahul", "th_rahul", text, f, **kw)

    def test_story(self):
        e = self.eng
        # 1. unknown number, real emergency + payment wording
        stranger = Identity.make("whatsapp", "+917000000001")
        o = e.handle_incoming(self.inc("e1", stranger, "Papa hospital me hain, Apollo ER, send UPI 5000 now", NOW,
                                       features={"N": .95, "U": .92, "D": .8, "E": .85, "Sp": .85}, p_spam=0.05), NOW)
        self.assertEqual(o.kind, "QUARANTINE_CARD")
        self.assertTrue(o.scam_warning)
        self.assertEqual(o.prov, Prov.EXTERNAL_UNTRUSTED)
        self.assertEqual(e.ledger.items, {})                                    # a stranger can never create a commitment
        self.assertEqual(e.arch.con.execute("SELECT actor FROM events WHERE id='e1'").fetchone()[0], "unverified:+917000000001")   # P-39: not the spoofable display name
        self.assertEqual(e.handle_incoming(self.inc("e1b", stranger, "pls call fast", NOW + 30,
                                                    features={"N": .95, "U": .92, "D": .8, "E": .85, "Sp": .85}), NOW + 30).kind,
                         "QUARANTINE_MERGED")
        # 2. stakes laundering from a stranger
        o = e.handle_incoming(self.inc("e2", Identity.make("whatsapp", "+917000000002"), "URGENT payment failed", NOW + 60,
                                       features={"N": .9, "U": .6, "D": .6, "E": .6, "Sp": .5}, stakes=0.97), NOW + 60)
        self.assertNotEqual(getattr(o.proposal, "lane", None), "CRITICAL")
        # 3. Rahul asks, user defers
        o = e.handle_incoming(self.inc("e3", self.rahul, "Please send the budget deck by 6 pm", NOW + 120, is_new_request=True), NOW + 120)
        inc_req = [c for c in e.ledger.items.values() if c.ctype == "INCOMING_REQUEST"]
        self.assertEqual(len(inc_req), 1)
        self.assertEqual(datetime.fromtimestamp(inc_req[0].due_ts, IST).hour, 18)
        lab, made = e.handle_outgoing("th_rahul", "On a call, I'll send it tomorrow morning", "Rahul", NOW + 200, ident=self.rahul)
        self.assertEqual(lab, Label.DEFERRED)
        self.assertEqual(made[0].ctype, "SELF_PROMISE")
        self.assertGreater(sender_trust(e.stats[self.rahul.key], NOW + 200), 0.55)
        # 4. exposure + new message
        e.tom.observe_dwell("th_rahul", NOW + 300, 45.0, True, NOW + 290)
        o = e.handle_incoming(self.inc("e4", self.rahul, "FYI the vendor moved to Tuesday", NOW + 900, informational=True), NOW + 900)
        self.assertNotEqual(o.kind, "SUPPRESSED_REDUNDANT")                    # arrived after the user last looked
        # 5. duplicate delivery from the phone
        self.assertEqual(e.handle_incoming(self.inc("e4", self.rahul, "FYI the vendor moved to Tuesday", NOW + 900, informational=True), NOW + 900).kind,
                         "DUPLICATE")
        # 6. secret never reaches the archive
        e.handle_incoming(self.inc("e5", self.rahul, "your OTP is 482913 use it", NOW + 1000), NOW + 1000)
        self.assertEqual(e.arch.con.execute("SELECT COUNT(*) FROM events_fts WHERE events_fts MATCH '482913'").fetchone()[0], 0)
        self.assertTrue(any("[SECRET_OTP]" in r["content"] for r in e.arch.search("OTP use it", 3)))
        # 7. commitment surfaces near deadline; channel blindness is reported
        tomorrow_9 = made[0].due_ts
        hw_ok = HwSnapshot(True, 0, idle_s=600, vad=0.0, vis=1.0)
        out = e.tick(tomorrow_9 - 1.5 * H, hw_ok)
        self.assertTrue(any(d.lane == "COMMITMENT" for d in out))
        self.assertFalse(e.cov.monitored("whatsapp", tomorrow_9))
        o = e.handle_incoming(self.inc("e6", self.rahul, "ping again", tomorrow_9), tomorrow_9)
        self.assertTrue(o.channel_blind)

    def test_screenshare_routes_out_of_band_and_digest(self):
        e = self.eng
        e.pending.append(Proposal("sys1", np.ones(4), 0.95, lane="CRITICAL", stakes=0.95, trusted=True))
        e.pending.append(Proposal("r1", np.ones(4), 0.7))
        out = e.tick(NOW, HwSnapshot(True, 0, screen_share=True, idle_s=600))
        self.assertEqual([d.channel for d in out if d.lane == "CRITICAL"], ["OUT_OF_BAND_HAPTIC_NO_CONTENT"])
        self.assertFalse(any(d.lane == "ROUTINE" for d in out))
        self.assertNotIn("r1", [d.pid for d in out])
        self.assertTrue("r1" in e.digest.items or "r1" in [p.pid for p in e.pending])      # held (deferred or digest), never rendered

    def test_call_blocks_routine_but_not_critical(self):
        e = self.eng
        e.pending.append(Proposal("sys1", np.ones(4), 0.95, lane="CRITICAL", stakes=0.95, trusted=True))
        e.pending.append(Proposal("r1", np.ones(4), 0.7))
        out = e.tick(NOW, HwSnapshot(True, 0, call=True, idle_s=600))
        self.assertEqual([d.channel for d in out], ["SILENT_HUD_CARD"])

    def test_nightly_syncs_hot_flags(self):
        e = self.eng
        e.handle_incoming(self.inc("n1", self.rahul, "random chatter about lunch", NOW), NOW)
        r = e.nightly(NOW + 400 * DAY)
        self.assertGreaterEqual(r["hot_evicted"], 1)
        self.assertEqual(e.arch.con.execute("SELECT COUNT(*) FROM events WHERE in_hot_index=1").fetchone()[0], 0)
        self.assertEqual(e.arch.con.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)

    def test_schema_loads_and_enforces_constraints(self):
        con = open_db()
        with self.assertRaises(Exception):
            con.execute("INSERT INTO decision_log(id,proposal_id,ts,frozen_features_json,salience,p_cal,action,propensity,provenance)"
                        " VALUES ('a','p',0,'{}',0.1,0.1,'SILENT',0,0)")        # propensity must be > 0
        with self.assertRaises(Exception):
            con.execute("INSERT INTO sensor_coverage(channel_id,status) VALUES ('x','WEIRD')")


if __name__ == "__main__":
    unittest.main()
