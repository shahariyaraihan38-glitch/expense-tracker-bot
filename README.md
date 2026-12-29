# Expense Tracker Telegram Bot (MVP)

Multi-user, multi-currency personal finance Telegram bot in Bangla + English.
Built for Bangladeshi expatriates first (SAR/BDT), ready for everyone.

## Features (MVP)
- Onboarding: language, base currency, timezone, first wallet + opening balance
- Add income/expense via guided flow or natural language
  (`খাবার 25 SAR`, `আজ বাজারে ৫০০ টাকা খরচ`, `Salary 3000 SAR`) — always with confirmation
- Wallets, atomic transfers, balance adjustment
- Dashboard: total balance, today/week/month totals, recent transactions
- Monthly budget with 50/80/100% warnings; configurable month-start day
- History with pagination, edit amount, soft delete + undo
- Settings: language, currency, timezone, month-start, manual exchange rates,
  custom categories, CSV export, delete all data
- Strict per-user isolation, idempotent update handling, basic rate limiting
- Decimal money everywhere; historical converted amounts are frozen at entry

Later phases (per Phase 0 plan): debt, savings goals, recurring/reminders,
Excel/PDF reports, admin dashboard, Telegram Mini App.

## Architecture
- Python 3.11+, aiogram 3 (webhook in production, polling locally)
- FastAPI for `/webhook` + `/health`
- SQLAlchemy 2; SQLite locally, PostgreSQL in production (`DATABASE_URL`)
- Tables are created on startup (`create_all`); Alembic migrations come later

## Environment variables
| Name | Meaning |
|---|---|
| `BOT_TOKEN` | Token from BotFather. Secret — hosting env only, never in git/chat |
| `DATABASE_URL` | `postgresql://...` in production, `sqlite:///./expense_tracker.db` locally |
| `BOT_MODE` | `webhook` (production) or `polling` (local) |
| `WEBHOOK_URL` | Full public URL ending in `/webhook` |
| `WEBHOOK_SECRET` | Long random text; Telegram sends it back for verification |
| `PORT` | Port to listen on (hosting usually sets this) |

## Run locally
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
BOT_TOKEN=your-token BOT_MODE=polling python -m app.main
```

## Tests
```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

## Deploy
See `Deploy-Guide-Bangla.md` (phone-only, step by step, in Bengali).
Docker: `docker build -t expense-tracker-bot .` then run with the env vars above.
