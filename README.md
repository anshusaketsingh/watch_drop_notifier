# Watch Drop Telegram Alert Bot

Monitors upcoming watch drops, restocks, and live sales across Indian microbrand / Shopify watch stores (currently **Delhi Watch Company** and **Kalā Watch Co.**) and sends **Telegram** alerts for:
- **List updates** (new watches added or sale date/time changed)
- **24-hour reminder** before a scheduled sale (IST)
- **30-minute warning** before a scheduled sale (IST)
- **Sale live** as soon as any variant becomes available (straps/merch filtered out)

## Adding more websites
In `app/scraper.py`, append `("Name", "https://store-domain.com")` to `SITES` (works out of the box for any Shopify store).

## Commands
`status` / `upcoming`, `check`, `find <name>`, `help` (plus owner-only `approve <chat id>`, `remove <chat id>`, `users`).

## Setup (GitHub Actions + optional cron-job.org)
1. Create a second Telegram bot via `@BotFather` (so commands don't clash with the HMT bot).
2. Push this repo to GitHub (public for unlimited Actions minutes).
3. Settings → Secrets and variables → Actions → Secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. Settings → Actions → General → Workflow permissions → **Read and write**.
5. The workflow runs every 30 minutes (`*/30 * * * *`) for 29 minutes (`1740`s), polling Telegram every `10`s for fast command replies while only scraping stores **once a day** (after 9:00 AM IST), **during the 60-minute window before a scheduled sale** (through `sale_at + 5m`), or when you send `check` / `find` / `status`. Optionally add a 30-minute `POST` job on cron-job.org hitting `/actions/workflows/check.yml/dispatches` for exact cron timing.
