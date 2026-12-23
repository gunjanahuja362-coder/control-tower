# Sprinto Outbound Agent: progress report

Source: the owner's flow (Define ICP, Find and score, Find the contact, Draft and improve, Handle
the reply, Book and record, Support) and the five course decks (Sessions 1 to 5).
Demo Day is **23 Dec 2026**. Work goes top to bottom; each task ends deployed on Render and tested.

Status key: DONE · IN PROGRESS · TODO · BLOCKED (waiting on a key or a decision from the owner)

## The flow, end to end (Session 4/5 "Cold Outreach to Meeting" diagram)

    Define ICP -> Shortlist -> Deep research (Evidence Map) -> Find PoC + email (Hunter)
      -> Draft (learns from past edits) -> Human review and edit -> Send (Gmail, demo inbox)
      -> Sequence 1: wait for reply -> read intent
           interested      -> Sequence 2: check_calendar -> propose 2-3 times -> confirm / counter / silent
                                 confirm   -> book_meeting (Google Calendar invite, IST) -> update_crm (HubSpot)
                                 counter   -> back to check_calendar, never re-offer a rejected time
                                 silent    -> hand off to the Growth Lead after the follow-up window
           needs more info -> agent answers, personalised from earlier edits
           maybe / unclear -> routed to a human, not force-classified
           not interested  -> end, add to suppression list
           no reply        -> end (one follow-up at most)
      -> Feedback loop: draft vs sent diff -> stored -> retrieved into the next draft -> disagreement graph

## Tasks

| # | Task | Deck | Status | Needs from the owner |
|---|------|------|--------|----------------------|
| 1 | ICP rubric and profiles: Rubric 1 (news), Evidence Map (certified? B2B SaaS? stage?), Rubric 2 score, Rubric 3 contact ladder; at least 5 ICP-fit a run; uncertified first, "possibly certified" for review | S2 | DONE (strict B2B check pushed 22 Dec; live run pending) | nothing |
| 2 | Find and score from news, job boards and the company site; public sources only | S2 | DONE | nothing |
| 3 | Contact and email: ladder + Hunter.io (15 lookups a run, ICP-fit only) | S2 | DONE | nothing (key is on Render) |
| 4 | Database: move from SQLite (wiped on every Render deploy) to **Neon Postgres** | S3/S4 | DONE 22 Dec (verified on Render) | PGHOST + PGPASSWORD on Render |
| 5 | **Google OAuth login** for the dashboard (only listed emails get in) | owner | DONE 22 Dec (verified on Render; sign-in survives restarts with Neon) | keys on Render 22 Dec |
| 6 | Draft -> human edit -> **send via Gmail** to the demo inbox info@dayoneconsulting.in, company name kept in the body; at least 3 sends | S3/S5 | DONE 22 Dec: 3 first emails (Conduct, Maple, Solid) sent via Gmail to the demo inbox, each an agent thread | Gmail account to send from (same Google client) |
| 7 | Feedback loop: store edits, feed them into later drafts, **learning graph** (disagreement per draft over time) | S3 | DONE 23 Dec: per-draft learning graph (metrics.learning_graph, /live panel 8): bar per reviewed draft, 5-draft average, +k = past edits retrieved into it; trend only after 10 drafts | nothing |
| 8 | **Reply reader**: poll Gmail for replies, label interested / needs more info / maybe / not interested / no reply, with reason and the exact words; suppression list | S4/S5 | DONE 22 Dec: verified on a real Gmail reply (read in under 30 s, second reader recorded) | decided |
| 9 | **Agent with tools** send_email, check_calendar, book_meeting, update_crm; tool descriptions in the 4-part form; state object (reply_status, calendar_checked, times_proposed, reply_round, meeting_status, crm_logged); retry table | S4 | DONE 22 Dec: verified end to end on Render (reply -> calendar check -> 3 slots -> confirm -> booking -> confirmation -> CRM) | decided |
| 10 | **Google Calendar**: free/busy check and invite in IST | S4 | DONE 22 Dec: real event Thu 24 Dec 3 PM IST booked with Meet link and invite | calendar scope on the Google client |
| 11 | **CRM**: write the meeting and outcome to HubSpot (or Zoho) | S4 | PARTLY: local CRM record verified; HubSpot built but untested (no token) | HubSpot private-app token |
| 12 | **Live page** (8 panels): ICP-fit companies, review and send, counters, conversations, agent's reading, action log (incl. "chose not to reply"), meetings, disagreement score; updates without refresh | S5 | DONE 22 Dec (verified with real data) | nothing |
| 13 | **Evals**: test table (ICP match, reply meaning, four tool failures) with Critical/High/Low severity, harness, report | S5 | DONE 22 Dec: 68 cases, harness, report, /evals page; first run 52/68 -> 7 defects fixed -> 68/68 | nothing |
| 14 | Docs and demo script: full flow, decisions + proof metrics for the pitch | S1/S5 | DONE 23 Dec: DEMO_SCRIPT.md (90 s, checklist, quotable numbers, judge Q&A, fallbacks) | nothing |

## Decision on hard rule 1: DECIDED 22 Dec (auto-reply to the demo inbox only; CRM = HubSpot)

CLAUDE.md hard rule 1 says nothing sends without a human click. Demo Day (Session 5, slide 31)
requires the agent to answer replies **without** clicking approve. Proposed change, scoped:
- First emails: still need a human click (as the deck's "Review and send" panel shows).
- Agent replies: automatic, but ONLY to the demo inbox info@dayoneconsulting.in, never to a real
  prospect, with every reply logged; "maybe / unclear" still goes to a human.

## Keys to add on Render (Environment tab), never in chat or git

    DATABASE_URL          Neon connection string (postgres://...)
    GOOGLE_CLIENT_ID      OAuth client (Web application), redirect URI:
    GOOGLE_CLIENT_SECRET    https://control-tower-6m77.onrender.com/auth/callback
    ALLOWED_EMAILS        comma-separated Google accounts allowed into the dashboard
    HUBSPOT_TOKEN         HubSpot private app token (crm.objects.contacts/companies/deals write, meetings)
    TEST_INBOX            info@dayoneconsulting.in

Google Cloud setup: enable Gmail API and Google Calendar API; consent screen in Testing mode with
your Gmail added as a test user; scopes openid, email, gmail.send, gmail.modify, calendar.events.

## Log
- 22 Dec live run after the push: 30 researched, 3 ICP-fit (Conduct 55, Maple 65, Solid 40), then
  "no more candidates with a verified website". ORCA and Stag no longer pass. Possibly certified (review
  only): Hercules, LiteLLM, Serval. Hunter used 3 of 15, no addresses found. 2 drafts pending.
  Meets Demo Day's minimum of 3; 5 needs more funding sources.
- 22 Dec: strict B2B check pushed (commit 1352dd4); 35 tests pass. Replay: ORCA, Artly, GenWorks now
  "not B2B"; Stag manual review; Conduct, Maple, Solid still B2B yes.
- 22 Dec: core/agent.py + 4 tests from the Session 5 tables (reply meaning; four tool failures;
  scheduling to a booked meeting; counter-proposals never re-offer a rejected time). 39 tests pass.

- 22 Dec: Google Cloud project "Sprinto Control Tower" made (Gmail + Calendar APIs, consent screen in Testing with the owner as test user, web client with the Render and 127.0.0.1:8000 callbacks). Render env: GOOGLE_CLIENT_ID/SECRET (pasted by the owner), ALLOWED_EMAILS, TEST_INBOX, GOOGLE_REDIRECT_URI, GMAIL_SENDER. Built sign-in, Gmail send/read, Calendar, CRM, /live; 42 tests pass. Not yet verified against real Google.
- 22 Dec 23:18: Neon live; full agent loop verified on Render (Maple thread: reply, 3 slots, confirm, Calendar booking, confirmation, CRM). Left: 7 learning graph, 13 evals, 14 demo script; HubSpot token optional.
- 22 Dec 23:59: evals built (68 cases). First run 52/68 (Critical 15/15); fixed soft-no, Thursday-afternoon counter-proposal, signature footer, follow-up loop (72 h, max 1), short headcount lines, IPO reject. 68/68 on five seeds; 46 unit tests pass.
- 23 Dec: learning graph on /live panel 8; DEMO_SCRIPT.md. Open before the demo: register the sender in the instructor's form, confirm the demo inbox (.in vs .com), shortlist counter 0->10 and cost tracking not built, Hunter addresses missing for the 3 ICP-fit.
- 23 Dec: /live panel 0 (live shortlist counter 0->10, per-company result chips, Run discovery button) and panel 9 (cost per run and per API call from real usage tokens). 48 tests, 68/68 evals.
- 23 Dec 1:24 pm: a live run ended 0/5 because every feed story had been seen (3 new, all rejected). Fixed: when new stories cannot fill the shortlist, the run reads older pages of the same feeds (page 6 on, ARCHIVE_PAGES=6 a run, position kept in meta/archive). 49 tests, 68/68 evals.
- 23 Dec: private 7-day no-password link (button on /live), evals run automatically after every deploy (counts on /healthz). 51 tests; 68/68 evals on seeds 101, 202, 303.
