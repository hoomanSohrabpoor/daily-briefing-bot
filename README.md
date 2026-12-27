# Daily Briefing Bot

[![CI](https://github.com/hoomanSohrabpoor/daily-briefing-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/hoomanSohrabpoor/daily-briefing-bot/actions/workflows/ci.yml)

A Telegram bot that plans my day, and my friends' days too. Every morning it sends the Persian (Jalali) date,
the weather in Rasht and each person's tasks for the day as tappable buttons. In the evening it reminds them
what is still open, and every Sunday it sends a weekly report with streaks. It runs 24/7 on free hosting
(Render + Neon).

**Stack:** Python 3.13 · FastAPI · SQLAlchemy · Alembic · PostgreSQL / SQLite · APScheduler · httpx ·
pytest · Docker · GitHub Actions

## Features

- **Morning briefing (08:00):** Persian and Gregorian date, current weather, high/low and rain chance
  ([Open-Meteo](https://open-meteo.com/)), then today's tasks.
- **Tasks with inline buttons:** tap a task to mark it done; the same message updates in place.
- **Flexible schedules:** every day, chosen weekdays, or one time. Write a task once; it repeats by itself.
- **Evening check (21:00):** open tasks, with *Skip the rest today* and *Remind me in 1 hour* buttons.
- **Streaks 🔥 and a weekly report** with a text bar chart per task.
- **Multi-user, invite only:** friends join with `/join CODE`. Each person has their own tasks, streaks
  and messages; nobody can see or change anyone else's. Everyone else is ignored. The code check ignores
  letter case, Persian/Arabic digits, invisible direction marks and dash styles, so codes typed on phones work.
- **Owner tools:** `/users` lists who uses the bot, `/kick ID` removes someone and tells them (their history
  is kept). The owner can never be locked out, even after blocking the bot. The owner also gets a note when
  a stranger starts the bot (once per person) and when someone joins.
- **Survives restarts:** a briefing missed while the server was down is sent when it comes back, and never twice.
- **AI chat (owner only):** a 🤖 AI chat button opens a chat with a free AI (Gemini, with Groq as a fallback).
  It remembers the last 20 messages, knows today's date, can search the web for recent information (Groq's
  built-in search, with a plain retry if it isn't available), answers in the background with "typing…", and
  turns Markdown into safe Telegram formatting. Commands keep working inside AI chat.
- **Alerts for the owner:** if handling a message or a scheduled job fails, the owner gets a short note with the
  error type (secrets removed, at most once per 10 minutes per problem), plus a note on every restart.
  `/status` checks the database live and still answers when the database is down.
- **Careful snoozes:** a reminder snoozed past midnight still shows the evening it came from, and removed users
  don't get pending reminders.

| Command | What it does |
|---|---|
| `/add Gym daily` | A task for every day |
| `/add French mon,wed,fri` | A task for some weekdays |
| `/add Call bank` | A one-time task for today |
| `/tasks` | Today's tasks with buttons |
| `/done 2` or `done gym` | Mark a task done |
| `/remove Gym` | Remove a task (its history is kept) |
| `/stats` | The last 7 days, with streaks |
| `/briefing` | Send the morning briefing now |
| `/join CODE` | Join the bot with the invite code |
| `/users`, `/kick ID` | Owner only: list or remove users |

## How it works

```mermaid
flowchart LR
    TG[Telegram] -- "POST /webhook<br/>(secret header)" --> API[FastAPI<br/>main.py]
    API --> H[handlers.py<br/>commands + buttons]
    H --> T[tasks.py<br/>task logic]
    T --> DB[(PostgreSQL / SQLite<br/>SQLAlchemy + Alembic)]
    H --> B[briefing.py<br/>messages]
    S[scheduler.py<br/>APScheduler] --> B
    B --> T
    B --> W[weather.py<br/>Open-Meteo]
    B --> C[telegram.py<br/>Bot API client]
    C --> TG
```

- **Webhook:** Telegram sends each update to `POST /webhook`. The `X-Telegram-Bot-Api-Secret-Token`
  header is checked with `hmac.compare_digest`; anything else gets `403`.
- **Task logic has no Telegram code,** so it is tested with a temporary database and a fake Telegram client.
- **Database:** task definitions (`tasks`) and daily results (`completions`, primary key `(task_id, day)`)
  are separate tables, which keeps the history and makes stats and streaks simple queries.
  The same SQLAlchemy Core code runs on SQLite locally and PostgreSQL in production;
  Alembic migrations run automatically on startup.
- **Users:** a `users` table and a `user_id` on every task. Every query filters by the user, and button taps
  check that the task belongs to whoever tapped. Telegram IDs can exceed 32 bits, so the ID columns are `BIGINT`.
  Migration `0003` moved the existing single-user data to the owner without losing history.
- **Scheduler:** APScheduler runs inside the FastAPI process on Asia/Tehran time. Each scheduled message
  records the day it was sent, so a restart can catch up without sending anything twice.
- **Graceful degradation:** if the weather service is down, the briefing is still sent without it.

## Project structure

```
app/
  main.py        FastAPI app: /webhook, /health, startup and shutdown
  config.py      all settings, read from environment variables (.env)
  telegram.py    small async client for the Telegram Bot API
  handlers.py    commands and button taps
  tasks.py       schedules, done/skipped, streaks, stats
  briefing.py    message building, Persian date, weekly report
  weather.py     Open-Meteo client
  scheduler.py   morning / evening / weekly jobs, snooze, catch-up
  db.py          tables (SQLAlchemy Core), connections, migrations
migrations/      Alembic migrations
scripts/         polling mode, webhook setup, bot profile setup
tests/           pytest tests
```

## Run it locally

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
copy .env.example .env        # then fill in BOT_TOKEN, OWNER_ID and WEBHOOK_SECRET
```

> **Use a separate test bot locally.** A bot has only one webhook, so running the production bot's token
> on your computer would take its messages away from the server. Create a second bot with
> [@BotFather](https://t.me/BotFather) and put its token in your local `.env`.

The simplest way is **polling** (no public address needed):

```bash
.venv\Scripts\python.exe -m scripts.polling
```

Or the **webhook** version, with [ngrok](https://ngrok.com/) for a public HTTPS address:

```bash
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
ngrok http 8000
.venv\Scripts\python.exe -m scripts.set_webhook https://YOUR-ADDRESS.ngrok-free.dev
```

With Docker: `docker compose up --build`.

## Tests

```bash
.venv\Scripts\python.exe -m pytest
```

90 tests cover the task rules, streaks, every command and button, users kept apart, invite codes, migrations
(including upgrading an old database), the webhook secret, the scheduled jobs, the owner alerts and the AI chat
(against a fake AI server, including fallback and web-search retries). They use a temporary database
and a fake Telegram client, so they never send real messages. The CI runs every test on both **SQLite** and
**PostgreSQL**, then builds the Docker image.

## Deploy (free)

The bot runs on [Render](https://render.com/)'s free plan with a free [Neon](https://neon.tech/) PostgreSQL database:

1. Create a Neon project in the same region as Render (Oregon) and copy its connection string.
   Use the **direct** connection (remove `-pooler` from the host name): Alembic changes tables on startup.
2. On Render, create a **Blueprint** from this repo (it reads `render.yaml`). Fill in `BOT_TOKEN`, `OWNER_ID`
   and `DATABASE_URL` (the Neon connection string), and optionally `INVITE_CODE` for friends.
   `WEBHOOK_SECRET` is generated for you.
3. On startup the bot runs the migrations and registers its webhook, using Render's public URL.
   Check it with `python -m scripts.set_webhook info`. A single `403` right after a deploy is normal:
   Telegram's first call can still reach the old version.
4. Free Render services sleep after 15 minutes without traffic. The bot calls its own public `/health` every
   10 minutes (which counts as traffic), and a free monitor (for example [cron-job.org](https://cron-job.org/))
   does the same from outside as a backup.
5. A briefing missed while the service was restarting is sent when it comes back (catch-up), never twice.

## Security

- Secrets live only in environment variables (`.env` locally, the host's dashboard in production), never in git.
- Request logging that would print URLs containing the bot token is turned off.
- All user text is HTML-escaped; all SQL uses bound parameters.
- The webhook fails closed: without a configured secret, every call is refused.
- The configured secret is hashed (SHA-256) before it is sent to Telegram, because Telegram only accepts
  letters, digits, `_` and `-`. Any value works, including the base64 secret Render generates.
- Dependencies are pinned to exact versions, so a new library release can't break a deploy by surprise.

## License

[MIT](LICENSE)
