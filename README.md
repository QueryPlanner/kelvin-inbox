# Kelvin inbox review

Which emails need a person first, and which replies can an agent start from a verified ticket? This offline replay answers that question for Kelvin Home Appliances’ fictional inbox. It has no mailbox access, model API, credentials or send button.

[Client note](CLIENT_NOTE.md) · [All 24 decisions](output/decisions.json) · [Offline review queue](output/review.html)

## Run

From the project directory with Python 3.10+ and a modern browser, run

```sh
python3 triage.py
```

Open **output/review.html** locally. GitHub displays HTML source, so download the project first. The ready-made files are included. The command computes them again and checks existing copies byte for byte. For a fresh build, run `python3 triage.py client-inbox.json --out new-review`. Run the tests with `python3 -m unittest -v`. Both commands use only the standard library.

## Try three cases

- **Priority → m11.** The microwave report goes to safety even without a service ID. Open m03 to see a repeat leak on a closed ticket. The phone number triggers restricted handling without displacing the escalation.
- **Review → m14 and m21.** One reference is short and the other has no match. Neither gets a guessed visit. The two refunds need order and payment records that Kelvin didn’t supply.
- **Drafts → m22.** Compare the linked m12 before using the proposed 12 December window. Both mention SR-40099. They could be different senders. Try editing the reply in place. Edits stay in the page and do not change the JSON or any ticket.

| Queue | Count | Decision |
| --- | ---: | --- |
| Priority | 7 | 1 safety incident, 2 escalations, 1 document review, 3 dispatch checks |
| Review | 9 | 2 refunds, 2 reference checks, 1 cancellation, 1 installation, 1 supplier, 1 sales pitch, 1 related email |
| Drafts | 8 | 6 scheduled visits, 1 unassigned technician, 1 awaiting a part |

## What the program trusts

The [original fixture](client-inbox.json) says every record is invented. It calls the inbox Thursday, but the timestamps show **Friday, 11 December 2026**. The brief arrived on 14 December. All decisions replay the messages in Indian Standard Time against the 07:00 export on the 11th. These dates are historical. None of the drafts is ready to send today.

1. [triage.py](triage.py) checks subject and body for hazards, complaints, private data and other non-status requests. It carries a separate privacy flag. A short, explicit vocabulary limits which remaining questions can get drafts. New wording can cause unnecessary holds. Rules can also miss hazards, especially in unfamiliar languages.
2. An eligible request needs a single distinct five-digit service reference and exactly one matching record. Case and spacing can vary, as in m24. A different-day or future snapshot blocks drafting. Same-day and past visits go to dispatch. Only a valid future slot, an unassigned ticket or a wait for parts can supply reply text. No ETA is inferred.
3. A second pass links repeated references across this batch. At most the latest eligible message gets a draft. Any conflicting hold blocks the whole group from drafting. This uses the full batch and cannot be treated as a streaming decision. It never merges customers.
4. [queue.html](queue.html) renders the filterable local report. The JSON retains message IDs, timestamps, references, export status, reasons, suggested actions and drafts. Original subjects and bodies stay in the input. Treat the outputs as internal records if adapting this to real data.

[Tests](test_triage.py) pin all 24 routes and all six time windows, exercise conflicting intents, missing and duplicate records, bad times, privacy and repeat handling, and reproduce both files in a temporary directory. These are regression checks on a known fixture. They don’t measure performance on unseen mail.

## A pilot at 1,800 emails a week

The first change I’d make is to verify ticket ownership and current state inside the helpdesk. Use read-only access, deduplicate by mailbox message ID, join on a verified customer ID and refresh the ticket before an agent approves a reply. Keep the existing inbox available if lookup fails. Alert the on-call lead immediately on a possible hazard. No attachments or raw text need to leave Kelvin.

For one week, agents would tag suggestions as accepted, edited or rejected in the helpdesk, with a reason. Have a lead compare original messages with routes daily, including low-priority cases. Track missed hazards, wrong recipients, wrong dates, duplicate replies and median handling time. Pause the affected rule on any safety, identity or schedule error. Use corrected cases as tests, then evaluate on a separate week.

**Planning estimate.** With spare capacity on an existing machine and included helpdesk API access, incremental hosting and model spend could be ₹0. A dedicated worker budgeted at ₹1/hour would cost roughly ₹730/month at 730 hours. This is an assumption, not a vendor quote. At 30 seconds each, review costs 15 staff-hours per week across the team, or ₹4,500 at an illustrative ₹300/hour. That excludes case resolution, integration work and any additional licences. Measure the change against existing handling time before projecting savings.

## Build choices

Codex helped inspect the sample, implement the rules and review page, and test counterexamples. The first rules sent a leak complaint to privacy review because of a phone number. Separating urgency from privacy fixed that failure. For these structured ticket facts, a template is easier to check than a generated answer.
