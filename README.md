# Sprinto Outbound Control Tower

## Run it
Needs Python 3.9 or newer. Nothing to install.

    cd control-tower
    python3 app.py          # Windows: py app.py

Open http://127.0.0.1:8000. It starts with invented demo data (`.example` domains).

## Live scraping
On **Leads**, type a real domain and press *Research live*. Or in bulk: put domains in
`domains.txt` (`domain,segment,headcount`) and run `python3 ingest.py`.

Daily on macOS/Linux (`crontab -e`):

    0 8 * * * cd /path/to/control-tower && python3 ingest.py >> ingest.log 2>&1

## Keys (optional)
Copy `.env.example` to `.env`.
- **AI drafts:** `ANTHROPIC_API_KEY`. Without it drafts come from a fixed template, which does not learn.
- **Real email to your test inbox:** create a Google Cloud OAuth client of type *Desktop app*, enable the
  Gmail API, fill the client ID, secret and `TEST_INBOX`, run `python3 gmail_auth.py`, paste the token.
  The app never addresses mail to a prospect.
- **macOS SSL errors:** run the "Install Certificates" command that ships with Python.

## Supabase (optional)

    create table records (collection text, id text, data jsonb, primary key (collection, id));
    alter table records enable row level security;

Use the service-role key in `.env`, and keep it off any shared machine. Neon: write a class in
`core/store.py` with `put`, `get`, `all`, `delete`.

## Test
    python3 -m unittest discover -s tests

## Limits
- You supply the domains. It does not discover newly funded companies by itself.
- No headless browser: JavaScript-only sites show `empty_shell_needs_browser`.
- Signals are pattern matches. Read the quoted evidence before trusting a score.
- Contact detection only finds "Name, Title" text on the company site. Emails are never guessed.
- "Fuzzy" retrieval is not embeddings.
- Single user, localhost only. There is no login, so do not expose it to a network.
- `/outcomes` is a placeholder for Session 4.
- Personal data (names, emails) falls under DPDP/GDPR: keep only what you need.
