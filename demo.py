"""python demo.py           free, scripted model replies, nothing to install
python demo.py --live    real model calls, needs an API sign-in or key"""
import asyncio
import sys
import tempfile

from inbox import Inbox
from models import Claude, Scripted


async def main(live):
    model = Claude() if live else Scripted()
    settings = {"limit": 60, "wait": 1} if live else {"limit": 0.5, "wait": 0.1}
    box = Inbox(model, folder=tempfile.mkdtemp(prefix="inbox-"), **settings)
    o, company = box.orchestrator, box.company

    async def show(title, *message):
        print(f"\n{title}\n  \"{message[2]}\"")
        o.log.clear()
        o.start = __import__("time").perf_counter()
        jobs, reply = await box.handle(*message)
        for t, job, text in o.log:
            print(f"  {t:5.2f}s  {job}  {text}")
        print(f"  REPLY  {reply}")
        return jobs

    company.lose_next_answer = not live
    await show("1. A credit that waits for the fault" + ("" if live else ", and a bank answer that gets lost"),
               "M5", "C-2041", "I had no internet for three days, please fix it, and I want a credit.")
    print(f"  bank called {company.bank_calls} times, credits paid: {len(company.paid)}")

    jobs = await show("2. A credit above the limit", "M4", "C-3300", "It drops every evening, and you charged me twice.")
    for j in jobs:
        if j.status == "approval":
            jobs = await o.decide("M4", j.id, who="Dana", approved=True, pay=company.pay)
            print(f"  after approval by Dana: {next(x for x in jobs if x.id == j.id).facts}")

    await show("3. A question with a written answer", "M1", "C-2041", "Can I move my contract to a new address?")


if __name__ == "__main__":
    asyncio.run(main("--live" in sys.argv))
