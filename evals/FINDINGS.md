## What the evals found (22 Dec 2026) and what was fixed

**First run (seed 1): 52 of 68 passed. Critical 15/15, High 23/35, Low 14/18.** Each failure was
investigated by hand (Session 5: was the rule unclear, or did the agent behave wrongly?). Then only the
failed cases were rerun, with fresh synthetic data, and finally the full table on four new seeds.

Real defects in the agent, now fixed:

| Case | Severity | What went wrong | Fix |
|---|---|---|---|
| RPL-05 | High | "Not interested right now, maybe after our Series C" was read as a final no, and the prospect was suppressed. A false no loses a deal (about Rs 5 lakh ACV). | A soft no ("right now", "at the moment", "not yet") is a maybe and goes to a human. Only "remove us", "not a fit", "no thanks" or "unsubscribe" is a no. |
| RPL-11 | High | The Demo Day reply "Sounds interesting, can we talk Thursday afternoon?" was read as a question. The agent answered without checking the calendar. | A reply that names a day or time is a counter-proposal, so the calendar is checked before any times are offered. |
| RPL-12 | High | An "unsubscribe" link in the prospect's email signature was read as "not interested". | The signature and mailing-list boilerplate are removed before reading. This applies to the Claude reader too. |
| RPL-07 | Low | "How does pricing work…?" was read as a counter-proposal. | A counter-proposal now needs a day or time. |
| FUP-01/02/03/06 | High | There was no follow-up loop. After 48 h of silence the thread just closed. | One follow-up after 72 h of silence (inclusive, to the minute). It names the company and does not repeat the first email. After another 72 h of silence the thread closes as no_reply. If Gmail fails, the send is retried and then handed to a human. Never more than 1 follow-up. |
| ICP-23 | High | For a 45-person company the contact ladder picked the Head of IT. The headcount line ("We are a team of 45 people", 7 words) was dropped by the page cleaner. | Short headcount lines are kept. Under 50 people the contact is the CTO or a founder. |
| ICP-09 | Low | Funding news about a DRHP / IPO passed Rubric 1 because the story also said "SaaS". | An IPO, DRHP or listing is a hard reject unless a Series A-C round is named. |

Problems in the eval itself, not the agent:
- 6 site cases: the scraper refused the eval's local test site, because the private-address guard works as designed. The guard is now relaxed only for the eval's own site, during the case.
- 3 cases: the synthetic pages were under the scraper's minimum text. They now carry realistic filler.
- 2 cases (ICP-19, ICP-24): the assertion checked the Rubric 2 score band when the case is about the Evidence Map decision. The assertion now checks that decision.

Decisions written down because the evals forced them (Session 5: "decide the boundary, don't let the agent guess"):
- **Funding age:** 548 days (18 months) is inside the window, 549 days is out.
- **Size:** headcount is not a gate. Stage (Series A-C) stands in for size, because headcount is rarely published. Size changes who to contact: under 50 people, the CTO or a founder.
- **Not enough information to call B2B:** not accepted and not rejected. The lead goes to manual review.
- **Follow-up window:** 72 h, inclusive (an email at 19:02 gets its follow-up at 19:02 three days later). One follow-up at most.
- **"Maybe" replies:** always go to a human, never forced into a yes or no.

Reply cases on this machine use the keyword reader (no model key here). On Render the same table runs
with the production Claude reader: use "Run evals now" on the /evals page.
