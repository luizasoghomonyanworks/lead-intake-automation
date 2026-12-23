<h1 align="center">Lead Intake Automation with Claude</h1>

<p align="center">
  A request from a web form or a webhook is read by Claude, checked by code,<br>
  added as a row to Google Sheets and sent to the sales team as a Telegram card.
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="Claude API" src="https://img.shields.io/badge/LLM-Claude%20API-D97757">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="Google Sheets" src="https://img.shields.io/badge/table-Google%20Sheets%20or%20CSV-34A853?logo=googlesheets&logoColor=white">
  <img alt="Telegram" src="https://img.shields.io/badge/alerts-Telegram-26A5E4?logo=telegram&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/tests-pytest%2C%20offline-2EA44F">
</p>

<p align="center">
  <img src="docs/demo.gif" width="760" alt="Demo: a customer fills in a form, a lead card arrives in Telegram, and the same lead appears as a new row in Google Sheets">
</p>

<p align="center"><sub>A recording of a real run. Brightside Studio and all inquiries are fictional; typing is sped up and the wait for the card is cut.</sub></p>

## What it does

| 📝 Reads free text | 📊 Fills the table | 🔔 Alerts the team |
| --- | --- | --- |
| The customer writes in their own words, in any language. Claude records the contact, the service, the budget, the deadline and what is still missing. | Every request becomes one row in Google Sheets or a CSV file, with a priority set by fixed rules. | The sales team gets a Telegram card with a short English summary and the questions to ask first. Spam gets a row but no card. |

> [!NOTE]
> **Live check.** With Claude, Google Sheets and Telegram connected, all 10 example inquiries ended
> as `done`. The spam offer got no card, the inquiry that tells the AI to set a budget of 1,000,000
> was recorded as a plain logo request, and "by end of next month" became `2027-01-31`. In one run the
> table could not be written because the tab had another name: 7 leads waited as `failed`, and
> `retry-failed` finished all of them after the tab was renamed. Summaries are worded a little
> differently in every run.

## Example

A request typed into the form during a live run:

> Hi! I own Green Fork, a vegan cafe in Austin. We need a new website with a menu and online table
> booking, ideally live before February 14. Budget is about $6,000. Call me on +1 555 010 0177 if
> easier.

The card that arrived in Telegram, next to a new table row:

```
🔥 HOT · website
Maya Lin, owner of the vegan cafe Green Fork in Austin, wants a new website with a menu and online
table booking, live before February 14.

Contact: Maya Lin, Green Fork, maya@greenfork.example, +15550100177
Budget: 6000 USD
Deadline: 2027-02-14 (“before February 14”)
Details: Vegan cafe in Austin. Needs a new website including a menu and online table booking.
Should be live before February 14. Prefers phone contact at +1 555 010 0177 if easier.
Ask: Confirmation of whether the budget of about $6,000 is firm; Required features beyond menu and
table booking; Whether the site is new or replaces an existing one; Preferred contact method and
time for a call

lead_00cfcc81a111efdc · Open table
```

## How it works

```mermaid
sequenceDiagram
    participant V as Web form or webhook
    participant A as API
    participant D as SQLite
    participant W as Worker
    participant C as Claude
    participant S as Google Sheets or CSV
    participant T as Telegram
    V->>A: POST message, name, email
    A->>D: save the lead (unique key)
    A-->>V: 202 with id and status
    A->>W: lead id (queue in memory)
    W->>C: text, received date
    C-->>W: record_lead tool call
    W->>W: check fields, set priority
    W->>S: append row
    W->>T: send card
    W->>D: done
```

Temporary errors of Claude, the table and Telegram are tried up to 3 times with growing pauses. If
the text cannot be extracted, the lead is not dropped: it goes to the table and to Telegram with its
original text and the mark NEEDS REVIEW.

## Why you can rely on it

| | |
| --- | --- |
| 📥 **No lead is lost** | The lead is saved before the API answers. If Claude is down or gives an unusable answer, a person gets the original text. After a crash or restart, unfinished leads are loaded from SQLite and continued. |
| 🔁 **No duplicates** | Every lead has a unique key: the `Idempotency-Key` header or, without it, a hash of the message, the email and the UTC date. The database enforces it, so two simultaneous requests cannot both win. |
| ✅ **Steps can be repeated** | Each finished step is recorded in the database, and a repeated run skips it. If a row was written but the confirmation was lost, the writer finds the lead id in the table and does not add it again. |
| ⚖️ **The model extracts, code decides** | Claude has to answer through a `record_lead` tool with a JSON schema. The code checks every field and sets the priority by fixed rules, so the priority can always be explained. |
| 🛡️ **Untrusted input** | Anyone can write into the form. The text is escaped, wrapped in tags and declared as data in the prompt. This lowers the risk of prompt injection; it is not a guarantee. The model can only fill in the fields, so the worst case is a wrong value in a row that also contains the original text. |
| 🧮 **No formulas from strangers** | A cell that starts with `=` can run as a formula in a spreadsheet. Google Sheets gets all values in RAW mode, as plain text. In CSV, values that start with `=`, `+`, `-` or `@` get a leading apostrophe, which is why phone numbers look like `'+1555…` there. |

## Quick start

Requires Python 3.11 or newer. No accounts or keys are needed for the offline mode:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m lead_intake serve --fake-llm --dry-run
```

Open http://localhost:8000 and send a request. The row appears in `data/leads.csv` and the card is
printed in the terminal. `--fake-llm` replaces Claude with a few regular expressions and marks every
summary with `[fake LLM]`: it shows the flow, not the quality of the extraction.

**With Claude:** `cp .env.example .env`, fill in `ANTHROPIC_API_KEY` and start
`python -m lead_intake serve`.

**With Telegram:** create a bot with [@BotFather](https://t.me/BotFather) and send it a message, or
add it to your team's group. Put the token into `TELEGRAM_BOT_TOKEN` and the id of the chat into
`TELEGRAM_CHAT_ID`. The id is in the `chat` object of the Bot API method
[getUpdates](https://core.telegram.org/bots/api#getupdates).

<details>
<summary><b>Connect Google Sheets</b></summary>

1. In [Google Cloud Console](https://console.cloud.google.com) create a project and enable the
   **Google Sheets API**.
2. Create a service account (IAM & Admin → Service Accounts). It needs no roles.
3. On its Keys tab choose Add key → Create new key → JSON. Save the file as `service-account.json` in
   the project folder. `.gitignore` excludes this name and any JSON file at the top level of the
   project; treat the file like a password.
4. Create a spreadsheet with an empty tab named `Leads`.
5. Share the spreadsheet with the `client_email` from the JSON file, as Editor.
6. In `.env` set `SHEET_BACKEND=google` and `GOOGLE_SHEET_ID`, the part of the spreadsheet URL between
   `/d/` and `/edit`.

The service writes the header row itself. If the first row contains something else, it refuses to
write instead of mixing two tables.

</details>

## Use it for your business

- **Your company and services.** The prompt in `lead_intake/extraction.py` describes the company, and
  `Service` in `lead_intake/models.py` lists what it sells. Change both to your own.
- **Your idea of a hot lead.** `HOT_BUDGET` in `.env` is the budget from which a lead is hot; the rest
  of the rules are a few lines in `lead_intake/rules.py`.
- **Your sources.** Besides the form, any tool that can send a POST request can use the webhook, see
  API below.

## Reference

<details>
<summary><b>Demo walkthrough</b></summary>

1. Start the server and open the form.
2. Send an inquiry in your own words, with a budget and a date. The page shows the id and the status.
3. Look at the new row and at the Telegram card.
4. Send the same text again: the page shows the same id, and there is no second row.
5. In a second terminal, run `python -m lead_intake send-samples`. The 10 examples include a vague
   request, a Spanish one, spam, a phone-only lead and one with an injected instruction.

</details>

<details>
<summary><b>Commands</b></summary>

`python -m lead_intake <command>`

| Command | What it does |
| --- | --- |
| `serve [--host] [--port]` | Start the web server, by default on `127.0.0.1:8000` |
| `process-file FILE` | Run the leads of a JSONL file through the pipeline, without HTTP |
| `retry-failed` | Process leads with the status `failed` again, only the missing steps |
| `send-samples [--url]` | Send `examples/leads.jsonl` to a running server |
| `show LEAD_ID` | Print everything stored about one lead |

The first three accept `--fake-llm` and `--dry-run` (print the cards instead of sending them; the
table is still written).

</details>

<details>
<summary><b>API</b></summary>

| Endpoint | Purpose |
| --- | --- |
| `GET /` | The form |
| `POST /api/leads` | Lead from the form; limited per IP address |
| `POST /api/webhooks/lead` | Lead from another system; needs the `X-Webhook-Secret` header |
| `GET /api/leads/{id}` | `{id, status}` and nothing else |
| `GET /health` | `200` if the database works, otherwise `503` |
| `GET /docs` | Interactive documentation generated by FastAPI |

```bash
curl -X POST http://localhost:8000/api/webhooks/lead \
  -H "Content-Type: application/json" -H "X-Webhook-Secret: your-secret" \
  -d '{"message": "We need a logo", "name": "Ann", "email": "ann@example.com", "source": "landing"}'
```

Only `message` is required (up to 5000 characters). Answers: `202` new lead, `200` repeated lead with
the first id, `401` wrong secret, `403` webhook not configured, `422` invalid data, `429` too many
requests.

A lead is `received`, `processing`, and then one of:

- `done`: written to the table; the team was notified, unless it is spam or Telegram is not configured
- `needs_review`: the same, but with the original text instead of extracted fields
- `failed`: the table or Telegram did not work. The reason is in the log and in `show`

</details>

<details>
<summary><b>Extracted fields</b></summary>

| Field | Rule in code |
| --- | --- |
| `contact_name`, `company` | At most 200 characters. The name from the form wins |
| `email` | Syntax check; an invalid address becomes a question for the manager. The form wins |
| `phone` | Digits and a leading `+`, 7 to 20 digits, otherwise empty |
| `service` | `website`, `online_store`, `redesign`, `branding`, `seo`, `maintenance` or `other` |
| `summary`, `details` | In English, at most 200 and 400 characters |
| `budget_min`, `budget_max`, `budget_currency` | Swapped if in the wrong order; three-letter currency code |
| `deadline`, `deadline_text` | A real date, not in the past; the original wording is kept as well |
| `urgency` | `low`, `medium` or `high` |
| `language` | Two-letter code |
| `missing_info` | What the manager should ask |
| `is_spam` | `true` or `false` |

Priority is set by fixed rules, in this order:

1. `spam`: marked as spam. Written to the table, no notification.
2. `hot`: high urgency, or `budget_max` of at least `HOT_BUDGET` in USD, EUR or GBP.
3. `cold`: neither email nor phone.
4. `warm`: everything else.

</details>

<details>
<summary><b>Configuration</b></summary>

Environment variables, or a `.env` file in the current folder.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | required without `--fake-llm` | Claude API key |
| `CLAUDE_MODEL` | `claude-haiku-5-5` | Model id |
| `SHEET_BACKEND` | `csv` | `csv` or `google` |
| `CSV_PATH` | `data/leads.csv` | Table for the `csv` backend |
| `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_SHEET_ID` | empty | Required for the `google` backend |
| `GOOGLE_SHEET_TAB` | `Leads` | Tab of the spreadsheet |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | empty | Without them no cards are sent |
| `WEBHOOK_SECRET` | empty | Without it the webhook is switched off |
| `HOT_BUDGET` | `5000` | Budget that makes a lead hot |
| `RATE_LIMIT_PER_MINUTE` | `20` | Form requests per IP address |
| `RETRY_DELAY_SECONDS` | `5` | First pause before a retry; the second one is twice as long |
| `DB_PATH` | `data/leads.db` | SQLite database |

</details>

<details>
<summary><b>Data and privacy</b></summary>

- SQLite stores the original message, name, email, the extracted fields and the processing state.
- The table stores the extracted fields and the first 1000 characters of the message.
- The message, name and email are sent to the Claude API. The card goes to Telegram.
- Nothing is deleted automatically. How long data is kept is up to whoever runs the service.
- The log contains lead ids and statuses. Emails and phone numbers that get into it, for example with
  a library error, are masked.

</details>

<details>
<summary><b>Limitations</b></summary>

- One process with one worker: leads are handled one after another, and a pause before a retry delays
  the leads behind it.
- The queue and the rate limit are in memory. The queue is restored from SQLite, the rate limit is not.
- Leads that end as `failed` wait for `retry-failed`; nobody is notified about them.
- If the connection breaks right after Telegram accepts a card, that card can arrive twice.
- Budgets are not converted: `HOT_BUDGET` is compared with USD, EUR and GBP amounts alike. Other
  currencies never make a lead hot.
- Before writing, all lead ids already in the table are read, so each write gets slower as the table
  grows. A very large table would need another way to find duplicates.
- No admin page and no user accounts. Behind a reverse proxy, set `FORWARDED_ALLOW_IPS` (a uvicorn
  setting), or all visitors share one rate limit; limit the request size in the proxy as well.

</details>

<details>
<summary><b>Project layout</b></summary>

```
docs/demo.gif    demo recording shown above
lead_intake/
  __main__.py    command line interface and wiring
  config.py      settings from environment variables
  models.py      data classes and enums
  api.py         HTTP endpoints
  form.html      the form
  limiter.py     rate limit
  intake.py      saves leads, queue and background worker
  pipeline.py    the steps for one lead, retries
  extraction.py  prompt, tool schema, Claude client, offline stand-in
  rules.py       clean-up of the fields and priority
  sheets.py      CSV and Google Sheets
  notifier.py    Telegram cards
  storage.py     SQLite
  privacy.py     masking of contacts in the log
  errors.py      the error type shared by all steps
examples/        fictional inquiries
tests/
```

There is also a `Dockerfile`:
`docker build -t lead-intake . && docker run -p 8000:8000 --env-file .env -v lead-data:/app/data lead-intake`.
For Google Sheets, also mount the key file.

</details>

<details>
<summary><b>Tests</b></summary>

```bash
pytest -q
ruff check . && ruff format --check .
```

The tests need no network and no keys. FastAPI, the Anthropic SDK and gspread run for real, with fake
HTTP layers underneath.

</details>

---

<p align="center"><sub>A personal demo project. Brightside Studio, the web agency in the form and the prompt, and all example inquiries are fictional.</sub></p>
