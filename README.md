# Daily Briefing Bot

[![CI](https://github.com/hoomanSohrabpoor/daily-briefing-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/hoomanSohrabpoor/daily-briefing-bot/actions/workflows/ci.yml)

A personal Telegram bot that plans my day. Every morning it sends the Persian (Jalali) date, the weather
in Rasht and my tasks for the day as tappable buttons. In the evening it reminds me what is still open,
and every Sunday it sends a weekly report with streaks.

**Stack:** Python 3.13 · FastAPI · SQLAlchemy · Alembic · PostgreSQL / SQLite · APScheduler · httpx ·
pytest · Docker · GitHub Actions

## Features

- **Morning briefing (08:00):** Persian and Gregorian date, current weather, high/low and rain chance
  ([Open-Meteo](https://open-meteo.com/)), then today's tasks.
- **Tasks with inline buttons:** tap a task to mark it done; the same message updates in place.
- **Flexible schedules:** every day, chosen weekdays, or one time.
- **Evening check (21:00):** open tasks, with *Skip the rest today* and *Remind me in 1 hour* buttons.
- **Streaks 🔥 and a weekly report** with a text bar chart per task.
- **Owner only:** messages and button taps from anyone else are ignored.
- **Survives restarts:** a briefing missed while the server was down is sent when it comes back, and never twice.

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

The CI runs every test on both **SQLite** and **PostgreSQL**, then builds the Docker image.

## Deploy (free)

The bot runs on [Render](https://render.com/)'s free plan with a free [Neon](https://neon.tech/) PostgreSQL database:

1. Create a Neon project and copy its connection string.
2. On Render, create a **Blueprint** from this repo (it reads `render.yaml`). Fill in `BOT_TOKEN`, `OWNER_ID`
   and `DATABASE_URL` (the Neon connection string). `WEBHOOK_SECRET` is generated for you.
3. The webhook is registered automatically on startup, using Render's public URL.
4. Free Render services sleep after 15 minutes without traffic, so a free monitor
   (for example [cron-job.org](https://cron-job.org/)) calls `/health` every 10 minutes to keep it awake.

## Security

- Secrets live only in environment variables (`.env` locally, the host's dashboard in production), never in git.
- Request logging that would print URLs containing the bot token is turned off.
- All user text is HTML-escaped; all SQL uses bound parameters.
- The webhook fails closed: without a configured secret, every call is refused.
