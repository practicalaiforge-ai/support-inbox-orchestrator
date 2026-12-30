"""python -m unittest      free, no network"""
import tempfile
import unittest
from types import SimpleNamespace as NS

import orchestrator as orc
from company import Company
from inbox import Inbox
from models import Claude, Scripted
from orchestrator import Gate, Job, Refused, check_plan, check_reply

M5 = ("M5", "C-2041", "I had no internet for three days, please fix it, and I want a credit.")
M4 = ("M4", "C-3300", "It drops every evening, and you charged me twice.")


def box(model=None, company=None, folder=None):
    return Inbox(model or Scripted(), company, folder=folder or tempfile.mkdtemp(), limit=0.2, wait=0.01)


def events(b, job, word):
    return [t for t in b.orchestrator.log if t[1] == job and word in t[2]]


class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_facts(self):
        b = box(); jobs, reply = await b.handle(*M5)
        self.assertEqual([j.status for j in jobs], ["done", "done"])
        self.assertEqual(jobs[1].facts["credit"], 3.0)       # 51 hours, not the three days in the message
        self.assertIn("$3.00", reply)
        self.assertTrue(events(b, "M5-1", "blocked: pay_credit"))
        self.assertGreaterEqual(events(b, "M5-2", "try 1")[0][0], events(b, "M5-1", "done")[0][0])

    async def test_retry_pays_once(self):
        b = box(); b.company.lose_next_answer = True; jobs, _ = await b.handle(*M5)
        self.assertEqual((b.company.bank_calls, b.company.paid), (2, {"M5-2": ("C-2041", 3.0)}))
        self.assertEqual(jobs[1].status, "done")

    async def test_restart_skips_finished_jobs(self):
        folder, c = tempfile.mkdtemp(), Company()
        await box(company=c, folder=folder).handle(*M5)
        b = box(company=c, folder=folder); await b.handle(*M5)
        self.assertEqual(c.bank_calls, 1); self.assertEqual(len(events(b, "M5-2", "skipped")), 1)

    async def test_above_limit_needs_a_person(self):
        b = box(); jobs, reply = await b.handle(*M4)
        self.assertEqual([j.status for j in jobs], ["done", "approval"])
        self.assertEqual(b.company.paid, {}); self.assertNotIn("$", reply)
        o = b.orchestrator
        jobs = await o.decide("M4", "M4-2", "Dana", True, b.company.pay)
        self.assertEqual((jobs[1].facts["credit"], jobs[1].facts["approved_by"]), (45.0, "Dana"))
        with self.assertRaises(Refused):
            await o.decide("M4", "M4-2", "Dana", True, b.company.pay)
        self.assertEqual(len(b.company.paid), 1)

    async def test_declined_credit_is_not_paid(self):
        b = box(); await b.handle(*M4)
        jobs = await b.orchestrator.decide("M4", "M4-2", "Dana", False, b.company.pay)
        self.assertEqual((jobs[1].status, b.company.paid), ("person", {}))

    async def test_small_credits_add_up(self):
        c = Company()
        for n in range(2): await c.credit(f"K{n}", "C-2041", 18.0, "x")
        with self.assertRaises(orc.NeedsApproval): await c.credit("K9", "C-2041", 18.0, "x")
        await c.credit("K0", "C-2041", 18.0, "x")            # a repeat of a paid credit is fine
        self.assertEqual(len(c.paid), 2)

    async def test_refusal_is_not_retried(self):
        c = Company(); c.outages["OUT-771"]["our_side"] = False
        b = box(company=c); jobs, _ = await b.handle(*M5)
        self.assertEqual((jobs[1].status, len(events(b, "M5-2", "try"))), ("person", 1))

    async def test_empty_result_retried_then_person(self):
        class Empty(Scripted):
            async def fix_fault(self, ask, call): return {}
        b = box(Empty()); jobs, _ = await b.handle(*M5)
        self.assertEqual([j.status for j in jobs], ["person", "person"])
        self.assertEqual(len(events(b, "M5-1", "try")), 2); self.assertFalse(events(b, "M5-2", "try"))

    async def test_agent_cannot_claim_a_repair(self):
        class Claims(Scripted):
            async def fix_fault(self, ask, call): return {"outage": "OUT-771"}
        b = box(Claims()); jobs, _ = await b.handle(*M5)
        self.assertEqual((jobs[0].status, b.company.paid), ("person", {}))

    async def test_unknown_outage_number_is_dropped(self):
        class Quotes(Scripted):
            async def fix_fault(self, ask, call): await call("reset_port"); return {"outage": '""'}
        b = box(Quotes()); jobs, _ = await b.handle(*M5)
        self.assertEqual((jobs[0].facts["outage"], jobs[1].status, b.company.paid), ("", "person", {}))

    async def test_writer_sees_a_question_as_answered(self):
        seen = []
        class Spy(Scripted):
            async def reply(self, records): seen.extend(records); return await super().reply(records)
        _, reply = await box(Spy()).handle("M1", "C-2041", "Can I move my contract to a new address?")
        self.assertEqual(seen[0]["status"], "answered"); self.assertIn("14 days", reply)

    async def test_step_budget(self):
        g = Gate({})
        for _ in range(orc.MAX_STEPS): await g.call("x")
        with self.assertRaises(Refused): await g.call("x")

    async def test_unclear_message_goes_to_a_person(self):
        jobs, reply = await box().handle("M9", "C-2041", "???")
        self.assertEqual(jobs, []); self.assertIn("colleague", reply)

    async def test_wrong_reply_is_replaced(self):
        class Generous(Scripted):
            async def reply(self, records): return "You get $50.00!"
        _, reply = await box(Generous()).handle(*M5)
        self.assertIn("$3.00", reply); self.assertNotIn("$50", reply)

    def test_bad_plans(self):
        for bad in ([], [Job("A-1", "c", "refunds", "")], [Job("A-1", "c", "repair", "", ["A-1"])]):
            with self.assertRaises(Refused): check_plan(bad)

    def test_reply_amounts(self):
        paid = [Job("A-1", "c", "billing", "", status="done", facts={"credit": 3.0})]
        self.assertTrue(check_reply("You get $3.", paid)); self.assertFalse(check_reply("Fixed.", paid))
        self.assertFalse(check_reply("You get $3.00 and $5.", paid))

    async def test_claude_requests_with_a_fake_client(self):
        """Checks our side of the API calls without a network."""
        use = lambda n, **i: NS(type="tool_use", id=n, name=n, input=i)
        script = [("end_turn", [NS(type="thinking", thinking=""), NS(type="text", text='{"jobs":[{"part":"repair","ask":"down","needs":[]},{"part":"billing","ask":"credit","needs":[1]}]}')]),
                  ("tool_use", [use("line_test")]), ("tool_use", [use("reset_port"), use("find_outage")]),
                  ("tool_use", [use("finish", outage="OUT-771")]), ("end_turn", [NS(type="text", text="Fixed. You get $3.00.")])]
        sent = []
        class Fake:
            async def create(self, **kw): sent.append(kw); s, c = script[len(sent) - 1]; return NS(stop_reason=s, content=c)
        try: import anthropic  # noqa: F401
        except ImportError: self.skipTest("anthropic is not installed")
        jobs, reply = await box(Claude(NS(messages=Fake()))).handle(*M5)
        self.assertEqual(([j.status for j in jobs], reply), (["done", "done"], "Fixed. You get $3.00."))
        self.assertEqual(len(sent[3]["messages"]), 5)


if __name__ == "__main__":
    unittest.main()
