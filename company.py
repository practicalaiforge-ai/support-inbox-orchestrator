"""The invented company: its systems, its rules, and the three parts that use them. Replace this file with your own."""
import asyncio
import re

from orchestrator import Gate, NeedsApproval, Refused, Temporary

# --- the rules for money: the part to agree with your finance team ---
AUTO_LIMIT = 20.00       # one credit up to this amount is paid without a person
MONTH_LIMIT = 40.00      # and all automatic credits for one customer in 30 days stay under this

POLICIES = {
    "Terms 6.2": "Moving home: you can move your contract to a new address with 14 days notice. Moving is free once a year.",
    "Terms 8.1": "Cancelling: you can cancel with 30 days notice after the first 12 months.",
    "Terms 9.4": "Router: the router stays our property and must be returned within 21 days after the contract ends.",
}


class Company:
    """Stands in for the network, billing and payment systems."""
    def __init__(self):
        self.line_up = {"C-2041": False, "C-3300": False}
        self.outages = {"OUT-771": {"customer": "C-2041", "hours_down": 51, "our_side": True}}
        self.plan = {"C-2041": 45.00, "C-3300": 45.00}
        self.charges = {"C-3300": [("2026-12", 45.00), ("2026-12", 45.00)]}
        self.paid = {}               # key -> (customer, amount)
        self.bank_calls = 0
        self.lose_next_answer = False
        self.lock = asyncio.Lock()

    # tools for the repair agent
    async def line_test(self, customer):
        return "line is up" if self.line_up[customer] else "no signal at the street cabinet"

    async def reset_port(self, customer):
        self.line_up[customer] = True
        return "port was reset, line is up"

    async def find_outage(self, customer):
        return next((k for k, v in self.outages.items() if v["customer"] == customer), "no outage found")

    # payments
    async def pay(self, key, customer, amount):
        """The key is the job id. The same key is never paid twice."""
        self.bank_calls += 1
        self.paid.setdefault(key, (customer, amount))
        if self.lose_next_answer:    # the bank has paid, but its answer never arrives
            self.lose_next_answer = False
            await asyncio.sleep(3600)
        return self.paid[key][1]

    async def credit(self, key, customer, amount, rule):
        """Within the limits, code pays. Above them, a person decides."""
        async with self.lock:        # two credits at the same moment cannot both slip under the limit
            if key not in self.paid:
                month = sum(a for c, a in self.paid.values() if c == customer)
                if amount > AUTO_LIMIT:
                    raise NeedsApproval(f"above the ${AUTO_LIMIT:.0f} limit", {"credit": amount, "rule": rule})
                if month + amount > MONTH_LIMIT:
                    raise NeedsApproval(f"above ${MONTH_LIMIT:.0f} in 30 days", {"credit": amount, "rule": rule})
            return {"credit": await self.pay(key, customer, amount), "rule": rule}


def make_parts(company, model, say=lambda job_id, text: None):
    async def contract(job, done):
        """Retrieval: find the page, then answer from it. Word overlap stands in for a real search index."""
        words = lambda s: set(re.findall(r"[a-z]{4,}", s.lower()))
        page, text = max(POLICIES.items(), key=lambda p: len(words(p[1]) & words(job.ask)))
        if not words(text) & words(job.ask):
            raise Refused("no policy page found")
        return {"answer": await model.answer(job.ask, page, text), "page": page}

    async def billing(job, done):
        """A workflow: fixed steps, no model. It looks everything up again and trusts nobody's word."""
        ref = next((f["outage"] for f in done.values() if f.get("outage")), None)
        if ref:
            o = company.outages.get(ref)
            if not o or o["customer"] != job.customer or not o["our_side"]:
                raise Refused("no outage on our side for this customer")
            days = o["hours_down"] // 24
            if days < 1:
                raise Refused("less than one full day")
            amount = round(days * company.plan[job.customer] / 30, 2)
            return await company.credit(job.id, job.customer, amount, f"C4: {days} full days down")
        if job.needs:
            raise Refused("the repair job found no outage")
        charges = company.charges.get(job.customer, [])
        twice = next((c for c in charges if charges.count(c) > 1), None)
        if not twice:
            raise Refused("no double charge found")
        return await company.credit(job.id, job.customer, twice[1], f"B2: charged twice for {twice[0]}")

    async def repair(job, done):
        """An agent: the model chooses the steps, the gate controls them, and code checks the result."""
        gate = Gate({"line_test": lambda: company.line_test(job.customer),
                     "reset_port": lambda: company.reset_port(job.customer),
                     "find_outage": lambda: company.find_outage(job.customer)}, lambda text: say(job.id, text))
        found = await model.fix_fault(job.ask, gate.call)
        if not found:
            raise Temporary("empty result")
        if not company.line_up[job.customer]:        # the agent may not decide by itself that it is fixed
            raise Refused("the line is still down")
        ref = found.get("outage", "")                # keep only a number that the outage system knows
        return {"fixed": True, "outage": ref if ref in company.outages else ""}

    return {"contract": contract, "billing": billing, "repair": repair}
