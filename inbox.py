"""One message from start to finish: split, check the plan, run the parts, write one reply, check the reply."""
import asyncio
from dataclasses import asdict

from company import Company, make_parts
from models import plain_reply
from orchestrator import Orchestrator, Refused, Temporary, check_plan, check_reply, make_jobs


class Inbox:
    def __init__(self, model, company=None, **settings):
        self.model, self.company = model, company or Company()
        self.orchestrator = Orchestrator({}, **settings)
        self.orchestrator.parts = make_parts(self.company, model, self.orchestrator.say)

    async def handle(self, message_id, customer, text):
        """customer comes from the signed-in account, never from the text of the message."""
        o = self.orchestrator
        jobs = o.load(message_id)            # after a restart, continue from the saved state
        if jobs is None:
            try:
                plan = await self.twice(lambda: self.model.split(text), message_id)
                jobs = make_jobs(message_id, customer, plan)
                check_plan(jobs)
            except (Refused, Temporary) as e:
                o.say(message_id, f"to a person: {e}")
                return [], "Thank you for your message. A colleague will answer you."
        await o.run(message_id, jobs)
        return jobs, await self.reply(message_id, jobs)

    async def reply(self, message_id, jobs):
        records = [{k: v for k, v in asdict(j).items() if k in ("ask", "status", "facts")} for j in jobs]
        for r in records:
            if r["status"] == "approval":
                r["facts"] = {}              # the writer cannot promise an amount it never sees
            if "answer" in r["facts"]:
                r["status"] = "answered"     # a question was answered; nothing was changed for the customer
        try:
            text = await self.twice(lambda: self.model.reply(records), message_id)
        except Temporary:
            text = ""
        if check_reply(text, jobs):
            return text
        self.orchestrator.say(message_id, "written reply failed the check, plain reply used")
        return plain_reply(records)

    async def twice(self, call, message_id):
        o = self.orchestrator
        for n in (1, 2):
            try:
                return await asyncio.wait_for(call(), o.limit)
            except (Temporary, asyncio.TimeoutError) as e:
                o.say(message_id, f"model call failed: {e or 'time limit'}")
                if n < 2:
                    await asyncio.sleep(o.wait)
        raise Temporary("the model did not answer")
