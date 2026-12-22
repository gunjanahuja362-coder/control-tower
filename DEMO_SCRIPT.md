# Demo Day script: Sprinto Outbound Control Tower (90 seconds)

Live app: https://control-tower-6m77.onrender.com, signed in with Google.
Every number below was measured on the live app on 22 Dec 2026. Do not quote anything that isn't here.

---

## Before you go on stage (30 minutes before)

1. **Wake the app.** It sleeps after 15 idle minutes on the free plan, and the first load takes about 50 seconds. Open `/live` and leave it open: the page keeps the app awake.
2. **Check the header badges on `/live`.** You should see Gmail connected, Calendar, and **Neon DB**. If Gmail is red, click "Sign in with Google".
3. **Confirm the demo inbox.** The app sends to `info@dayoneconsulting.in`. The class notes heard "day1consulting" and weren't sure whether it ends in .in or .com. If the instructor's address is different, change `TEST_INBOX` on Render (Environment tab) **before** sending anything.
4. **Register your sending Gmail in the instructor's Google form.** Their reply bot only answers registered senders.
5. **Have 3 ICP-fit companies with drafts waiting in Review.** Conduct, Maple and Solid were already emailed on 22 Dec. Run discovery in the morning so new companies come in, or say openly that you're re-running the outreach.
6. **Open these tabs in order:** `/live` (main screen), `/leads` (to start the live run), `/evals` (backup proof).

---

## The 90 seconds

### 0:00–0:10 · The hook (say it, don't show anything yet)

> "Sprinto's Growth Lead has to find SaaS companies that are about to fail a security review, before those companies know it. Doing that by hand means hours of research for every email. We built an agent that does the research, writes the email, answers the replies and books the meeting. A human approves every first email."

### 0:10–0:20 · Start the live run (show, don't explain)

- On `/live`, click **Run discovery now** in panel 0. The shortlist fills to 10 and each company gets its result as it is researched. Say:
  > "This is running live right now: funding news from 30 public feeds, then each company's own website."
- Don't wait for the run to finish; panel 0 keeps updating while you talk.

### 0:20–0:45 · Human review, then send (3 companies)

- In panel 1 (**ICP-fit companies**), point at one line of evidence. Say:
  > "Every score shows its proof. Here it's the funding round and a sentence from their own site that names a business buyer."
- In panel 2 (**Review and send**), **edit one sentence** of the first draft, then click **Send**. Do the same for the next two drafts.
  > "Nothing goes out without a human click. My edit is saved and fed into the next draft."
- Panel 8, the **learning graph**, gets a new bar for each draft you edit.

### 0:45–1:10 · The agent takes over (point, don't narrate)

- When the reply bot answers, panel 4 (**Conversations**) shows the reply and panel 5 (**Agent's reading**) shows the label and the exact words that decided it.
  > "It read the reply, checked my calendar, and offered times, in about 30 seconds."
- In panel 6 (**Action log**), point at a line that says **"deliberately did not reply"** if one appears.
  > "When a reply is a maybe, the agent stops and hands it to a human instead of guessing."
- In panel 7 (**Meetings**), point at the booked call with its Meet link.

### 1:10–1:30 · Three decisions, and the proof behind each

1. **"A soft no isn't a no."**
   > "Our evals caught the agent treating 'not interested right now' as a final no and blacklisting the company. That's a lost deal of about 5 lakh rupees. It now goes to a human as a maybe."
2. **"The agent can't email a real prospect, even by mistake."**
   > "In lab mode it can only send to the demo inbox. Existing customers and anyone who asked to be removed are checked again at the moment of sending. The 15 Critical eval cases cover exactly these rules, and all 15 pass."
3. **"We'd rather miss a lead than chase a certified one."**
   > "A company that already has SOC 2 is dropped, and one with a trust-centre link is held for a human. From 121 funding stories, 3 companies passed every check."

Close with:
> "68 eval cases, run against the real code with the live Claude reader: all 68 pass. The first run passed 52, and we fixed 7 real defects it found."

---

## Numbers you can quote (all measured, 22–23 Dec 2026)

| Claim | Number | Where to show it |
|---|---|---|
| Funding stories read in one run | 121 | `/leads` run summary |
| Rejected, each with a written reason | 95 of 121 | `/leads` |
| Companies researched on their own sites | 29 | `/leads` |
| ICP-fit after every check | 3 (Conduct, Maple, Solid) | `/live` panel 1 |
| Time from a reply arriving to the agent's answer | 31 s (first test), 22 s average | `/live` panel 3 |
| Meeting booked end to end | 1 real Calendar event with a Meet link | `/live` panel 7 |
| Eval cases | 68: Critical 15/15, High 35/35, Low 18/18 | `/evals` |
| First eval run | 52/68, which led to 7 fixes | `/evals` and `evals/FINDINGS.md` |
| Unit tests | 47 pass | — |

---

## Likely judge questions, with short answers

- **"Why only 3 companies?"**
  > "We'd rather drop a company than email one that's already certified or isn't really SaaS. Of 121 funding stories, 95 were rejected, each with a written reason you can open on the Leads page. More sources would mean more companies. The filter stays as strict as it is."
- **"Where are the Hunter emails?"**
  > "Hunter is wired in, with a cap of 15 lookups per run, and only for companies that pass. For these 3 it found nobody on our decision-maker ladder, so we show the person named on their own site and never guess an address. In lab mode every email goes to the demo inbox anyway."
  (Be honest. Don't claim Hunter found these addresses.)
- **"How does it learn?"**
  > "Every human edit is saved together with the draft and the situation. The next draft for a similar company gets the closest past edits fed into it. Panel 8 shows how much I changed each draft. We only claim a trend after 10 reviewed drafts."
- **"What if Gmail or Calendar fails?"**
  > "Every tool has a retry rule. Calendar: retry, then hand to a human. Booking with a permanent error: stop immediately, no retry. If the CRM fails after a booking, it escalates the same cycle. Those are evals TOOL-01 to TOOL-06."
- **"What does it cost per run?"**
  > "Panel 9: every Claude call is metered from the API's own token count. Here is the total, the cost per run and the cost of each call."
  (Read the number off the panel. Don't quote one from memory.)
- **"Why a separate reader?"**
  > "A second, cheaper model labels every reply on its own. When the two disagree, that shows up as a point on the 'Reply readers disagree' line."

---

## If something breaks on stage

- **The app is slow to load:** it's waking up. Keep talking through the hook; it's ready in under a minute.
- **The reply bot doesn't answer:** open the Maple thread in panel 4. It's a real exchange from 22 Dec: reply, calendar check, three times offered, confirmation, booking.
- **Gmail shows as disconnected:** click "Sign in with Google" (Google shows the unverified-app screen; choose Continue). It takes 20 seconds.
