"""The orchestrator: plain code that decides what runs, in which order, and what happens when a step fails.

Models propose the plan, work inside one part, and write the reply. They never decide order, permissions or money.
"""
import asyncio
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

PARTS = {"contract", "billing", "repair"}
MAX_JOBS = 4        # jobs in one message
TRIES = 2           # the first try and one more
MAX_STEPS = 12      # tool calls for the agent, per job


class Temporary(Exception):
    """Worth another try: a timeout, a busy system, an empty result."""


class Refused(Exception):
    """A rule said no. Trying again cannot change that."""


class NeedsApproval(Exception):
    """Allowed by the rules, but above the limit. A person decides."""
    def __init__(self, reason, proposal):
        super().__init__(reason)
        self.proposal = proposal


@dataclass
class Job:
    """The record that parts pass to each other: facts, not conversations."""
    id: str
    customer: str
    part: str
    ask: str
    needs: list = field(default_factory=list)
    status: str = "waiting"      # waiting, done, approval, person
    facts: dict = field(default_factory=dict)
    note: str = ""


def make_jobs(message_id, customer, plan):
    """Ids come from code, never from the model, because the job id is also the payment key."""
    return [Job(id=f"{message_id}-{n}", customer=customer, part=p["part"], ask=p["ask"],
                needs=[f"{message_id}-{k}" for k in p["needs"]]) for n, p in enumerate(plan, 1)]


def check_plan(jobs):
    """The model proposes the plan. Code accepts it, or the message goes to a person."""
    if not 1 <= len(jobs) <= MAX_JOBS:
        raise Refused(f"{len(jobs)} jobs in the plan")
    seen = set()
    for j in jobs:               # a job may only wait for jobs before it, so there are no circles
        if j.part not in PARTS:
            raise Refused(f"unknown part {j.part}")
        if not set(j.needs) <= seen:
            raise Refused(f"{j.id} needs a job that is not before it")
        seen.add(j.id)


class Gate:
    """Every tool call of the agent passes through here. The model asks; code decides."""
    def __init__(self, tools, say=lambda text: None):
        self.tools, self.say, self.steps = tools, say, 0

    async def call(self, name, **args):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise Refused("step budget spent")
        if name not in self.tools:
            self.say(f"blocked: {name}")
            return "not allowed in this part"
        return await self.tools[name](**args)


class Orchestrator:
    def __init__(self, parts, folder="state", limit=60.0, wait=1.0):
        self.parts, self.folder = parts, Path(folder)
        self.limit, self.wait = limit, wait          # seconds per try, seconds before the second try
        self.log, self.start = [], time.perf_counter()
        self.folder.mkdir(parents=True, exist_ok=True)

    def say(self, job_id, text):
        self.log.append((round(time.perf_counter() - self.start, 2), job_id, text))
        with open(self.folder / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.time(), "job": job_id, "event": text}) + "\n")

    def path(self, message_id):
        if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", message_id):
            raise ValueError("message id may only contain letters, digits and _")
        return self.folder / f"{message_id}.json"

    def save(self, message_id, jobs):
        tmp = self.path(message_id).with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(j) for j in jobs], indent=1), encoding="utf-8")
        tmp.replace(self.path(message_id))           # a crash never leaves half a file

    def load(self, message_id):
        p = self.path(message_id)
        return [Job(**d) for d in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else None

    async def run_job(self, job, done):
        for n in range(1, TRIES + 1):
            try:
                self.say(job.id, f"{job.part}, try {n}")
                facts = await asyncio.wait_for(self.parts[job.part](job, done), self.limit)
                if not facts:
                    raise Temporary("empty result")
                job.facts, job.status, job.note = facts, "done", ""
                self.say(job.id, f"done {facts}")
                return
            except (Temporary, asyncio.TimeoutError) as e:
                job.note = str(e) or "time limit"
                self.say(job.id, f"failed: {job.note}")
                if n < TRIES:
                    await asyncio.sleep(self.wait)
            except NeedsApproval as e:
                job.facts, job.status, job.note = {"proposal": e.proposal}, "approval", str(e)
                self.say(job.id, f"a person decides: {e} {e.proposal}")
                return
            except Refused as e:
                job.note = str(e)
                self.say(job.id, f"refused: {e}")
                break
            except Exception as e:                   # unknown fault: never guess, never lose the job
                job.note = f"unexpected: {type(e).__name__}"
                self.say(job.id, f"{job.note}: {e}")
                break
        job.status = "person"

    async def run(self, message_id, jobs):
        """Independent jobs run side by side. A job that needs another one waits for it."""
        check_plan(jobs)
        self.save(message_id, jobs)
        by_id, tasks = {j.id: j for j in jobs}, {}

        async def start(job):
            await asyncio.gather(*(tasks[n] for n in job.needs))
            if job.status != "waiting":
                self.say(job.id, f"already {job.status}, skipped")
                return
            if any(by_id[n].status != "done" for n in job.needs):
                job.status, job.note = "person", "the job before it did not finish"
                self.say(job.id, job.note)
            else:
                await self.run_job(job, {n: by_id[n].facts for n in job.needs})
            self.save(message_id, jobs)

        for j in jobs:
            tasks[j.id] = asyncio.create_task(start(j))
        await asyncio.gather(*tasks.values())
        return jobs

    async def decide(self, message_id, job_id, who, approved, pay):
        """A person approves or declines a credit above the limit. The same key keeps it to one payment."""
        jobs = self.load(message_id)
        job = next(j for j in jobs if j.id == job_id)
        if job.status != "approval":
            raise Refused(f"{job_id} is not waiting for approval")
        if approved:
            p = job.facts["proposal"]
            job.facts = {**p, "credit": await pay(job.id, job.customer, p["credit"]), "approved_by": who}
            job.status = "done"
        else:
            job.status, job.note = "person", f"declined by {who}"
        self.say(job_id, f"{'approved' if approved else 'declined'} by {who}")
        self.save(message_id, jobs)
        return jobs


def amounts(text):
    return {round(float(a.replace(",", "")), 2) for a in re.findall(r"\$\s?(\d[\d,]*(?:\.\d+)?)", text)}


def check_reply(text, jobs):
    """Every credit that was paid must be in the reply, and no other amount may be."""
    done = [j.facts for j in jobs if j.status == "done"]
    paid = {round(f["credit"], 2) for f in done if "credit" in f}
    quoted = set().union(*(amounts(f.get("answer", "")) for f in done))
    return bool(text.strip()) and paid <= amounts(text) <= paid | quoted
