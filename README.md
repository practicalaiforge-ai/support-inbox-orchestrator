# Support inbox orchestrator

One support inbox, three parts (RAG, workflow, agent), and an orchestrator in plain Python that connects them.

This is the code from part 5 of the **AI Architect Workshop** by Practical AI Forge ([part 1](https://youtu.be/3j0RO8FyNOM)). The company, its customers and its rules are invented.

> "I had no internet for three days, please fix it, and I want a credit."

One message, two jobs, and the second depends on the first. The code shows how to split it, run the jobs in order, survive failures, and pay a credit without giving a model access to money.

## Run it

You need Python 3.11 or newer. The demo uses scripted model replies, so there is nothing to install and nothing to pay.

```bash
python demo.py
python -m unittest
```

To use a real model:

```bash
pip install -r requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python demo.py --live
```

Live runs are billed to your API account. `SMALL_MODEL` and `REPAIR_MODEL` choose the models.

## The design

```mermaid
flowchart LR
  M[Customer message] --> S[Split into jobs<br/>small model]
  S --> C{Plan valid?<br/>code}
  C -- no --> H[Person]
  C -- yes --> O[Orchestrator<br/>code, saved state]
  O --> P[Contract search<br/>RAG]
  O --> B[Billing workflow<br/>fixed steps]
  O --> F[Repair agent<br/>agent with tool calling]
  B -- above the limit --> H
  P & B & F --> R[One reply<br/>model]
  R --> K{Amounts match?<br/>code}
  K --> A[Customer]
```

## The principles

1. **Money moves on its own only within a limit. Above it, a person decides.** One credit up to $20 is paid automatically, and all automatic credits for one customer stay within $40 in 30 days, so many small credits cannot add up unnoticed. Everything else waits for a named person.
2. **A model never decides an amount.** The billing part has no model. Code looks up the outage or the invoice, applies the rule, and calculates the credit.
3. **Each part can reach only its own tools.** The agent that repairs faults has no payment tool. If it asks for one, the gate says no.
4. **Pass facts, not conversations.** Parts exchange a short record. The receiver looks the facts up again instead of trusting the sender.
5. **Make every retry safe to run twice.** The job id is the payment key, so a repeated request is paid once.
6. **Retry only what can change.** A timeout or an empty result gets one more try. A rule that says no is never retried.
7. **Nothing disappears.** What is still open goes to a person, with the record. State is saved after every job.
8. **Check the result, not the claim.** Code tests the line after the agent says it is fixed, and compares every amount in the reply with what was really paid.

## The files

| File | What it holds |
|---|---|
| `orchestrator.py` | Plan check, order, retries, saved state, approvals, the agent's gate, reply check |
| `company.py` | The invented systems, **the credit limits**, and the three parts |
| `models.py` | The four places where a model is used, scripted and live |
| `inbox.py` | One message from start to finish |
| `demo.py`, `test_inbox.py` | The demo and the tests |

## What is passed between parts

```json
{"id": "M5-1", "customer": "C-2041", "part": "repair",
 "status": "done", "facts": {"fixed": true, "outage": "OUT-771"}}
```

| Status | Meaning |
|---|---|
| `waiting` | Not started, or interrupted |
| `done` | Finished, facts are in the record |
| `approval` | Allowed by the rules but above the limit. Nothing has been paid |
| `person` | Refused, failed twice, or depends on a job that did not finish |

## Adapt it

1. Set the limits in `company.py` together with the people who own the money.
2. Replace the `Company` class with your own systems. Your payment system must accept a key that prevents double payments.
3. Change the parts and their tools, and the part list in the `SPLIT` prompt.
4. Collect real messages with the expected plan for each, and test the splitter on them before you go live.

## Before production

This is a teaching project. It leaves out:

- **A database.** Payments live in memory and job state in local files. The 30-day total here simply counts everything paid since the program started.
- **Several servers.** The lock that protects the limit works inside one process only.
- **Real retrieval.** The contract search finds a page by shared words.
- **A wider reply check.** Code checks the amounts in a reply, but not its other claims. A model can still write that something was arranged when it was only explained. Test the reply writer on real messages.
- **Sign-in for approvers.** `decide` takes a name and trusts it. Check who the person is, and what they may approve.
- **Privacy.** The log contains customer and credit details.

## License

MIT
