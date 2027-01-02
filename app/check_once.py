"""Watch Drop Notifier: tracks upcoming sales (list updates, 24h, 30m, live) + Telegram commands."""
import asyncio
import logging
import os
import time
from datetime import datetime, timedelta

from app.config import settings
from app.notifier import format_watch_line, get_updates, send_telegram_message
from app.scraper import IST, BlockedError, DwcWatch, fetch_dwc_watches, fetch_upcoming_roadmaps
from app.state import BotState

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("watch_drop")

HELP = (
    "Watch Drop Bot - monitors DWC, Kala & configured watch stores for upcoming drops & live sales.\n"
    "Replies arrive within ~10s while a job is active.\n\n"
    "Commands:\n"
    "- status : show live watches & dated upcoming sales\n"
    "- upcoming : show launch roadmap (DWC about-us, etc.) & dated sales\n"
    "- check : fetch stores right now\n"
    "- find <name> : search all tracked watches (e.g. 'find vayu')\n"
    "- help : show this message\n\n"
    "Automatic alerts: list updates, 24h before sale, 30m before sale, and when sale goes live."
)
OWNER_HELP = (
    "\n\nOwner-only commands:\n"
    "- approve <chat id> : give someone view access\n"
    "- remove <chat id> : revoke access\n"
    "- users : list who has access"
)


def parse_commands(state: BotState) -> list[tuple[str, str, str]]:
    """Read new Telegram messages. Returns [(kind, arg, chat_id)]."""
    pending: list[tuple[str, str, str]] = []
    settings.approved_viewers = list(state.viewers)
    allowed = settings.allowed_chat_ids()
    for upd in get_updates(state.last_update_id + 1):
        state.last_update_id = max(state.last_update_id, upd["update_id"])
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat_id = str(msg.get("chat", {}).get("id", ""))
        contact = msg.get("contact") or {}
        if not chat_id or not (text or contact):
            continue
        if chat_id not in settings.allowed_chat_ids():
            sender = msg.get("from", {})
            name = " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or "unknown"
            username = f"@{sender['username']}" if sender.get("username") else "no username"
            phone = contact.get("phone_number")
            if phone:
                send_telegram_message(
                    f"Access request update: {name} ({username}), chat ID {chat_id}, shared phone: +{phone.lstrip('+')}",
                    settings.owner_id(),
                )
                send_telegram_message("Thanks, your number was sent to the owner.", chat_id)
                continue
            send_telegram_message(
                "Sorry, you're not authorised to use this bot. "
                "Your request has been sent to the owner. If approved, you'll be able to use the bot.",
                chat_id,
                share_contact=True,
            )
            if chat_id not in state.requested and allowed:
                state.requested.add(chat_id)
                send_telegram_message(
                    f"Access request: {name} ({username}) wants to use the Watch Drop bot.\n"
                    f"Chat ID: {chat_id}\n"
                    "Phone: not shared\n\n"
                    f"To approve, reply:  approve {chat_id}",
                    settings.owner_id(),
                )
            continue

        is_owner = chat_id == settings.owner_id()
        cmd = text.lstrip("/").split("@")[0].strip().lower() if text.startswith("/") else text.lower()
        if cmd in ("help", "start", "hi", "hello"):
            pending.append(("reply", HELP + (OWNER_HELP if is_owner else ""), chat_id))
        elif cmd in ("status", "upcoming", "check"):
            pending.append((cmd, "", chat_id))
        elif cmd.startswith(("find ", "search ")):
            term = cmd.split(" ", 1)[1].strip()
            if term:
                pending.append(("find", term, chat_id))
        elif cmd.startswith(("approve ", "remove ", "users")) and not is_owner:
            pending.append(("reply", "Only the owner can manage users.", chat_id))
        elif cmd.startswith("approve "):
            uid = cmd.split(" ", 1)[1].strip()
            if not uid.lstrip("-").isdigit():
                pending.append(("reply", "Usage: approve <chat id> (numbers only)", chat_id))
            elif uid in settings.allowed_chat_ids():
                pending.append(("reply", f"{uid} already has access.", chat_id))
            else:
                state.viewers.append(uid)
                settings.approved_viewers = list(state.viewers)
                send_telegram_message("You've been approved for Watch Drop alerts. Send 'help' for commands.", uid)
                pending.append(("reply", f"Approved {uid} as a viewer.", chat_id))
        elif cmd.startswith("remove "):
            uid = cmd.split(" ", 1)[1].strip()
            if uid in state.viewers:
                state.viewers.remove(uid)
                settings.approved_viewers = list(state.viewers)
                pending.append(("reply", f"Removed {uid}.", chat_id))
            else:
                pending.append(("reply", f"{uid} is not a viewer.", chat_id))
        elif cmd == "users":
            viewers = [v for v in settings.allowed_chat_ids() if v != settings.owner_id()]
            pending.append(("reply", f"Owner: {settings.owner_id()}\nViewers: {', '.join(viewers) or 'none'}", chat_id))
        else:
            pending.append(("reply", "Unknown command. Send 'help'.", chat_id))
    return pending


def process_watches(state: BotState, watches: list[DwcWatch], now: datetime | None = None) -> int:
    """Compare fetched watches against state and send list-update, 24h, 30m, and live alerts."""
    now = now or datetime.now(IST)
    first_run = len(state.catalog) == 0
    new_catalog: dict[str, dict] = {}
    updates: list[str] = []
    live_now: list[DwcWatch] = []
    live_ids = {w.id for w in watches if w.available}

    for w in watches:
        sale_iso = w.sale_at.isoformat() if w.sale_at else None
        new_catalog[w.id] = {
            "title": w.title,
            "sale_at": sale_iso,
            "available": w.available,
            "url": w.url,
        }
        prev = state.catalog.get(w.id)
        if not first_run:
            if prev is None:
                when = w.sale_at.strftime("%d %b %Y, %I:%M %p IST") if w.sale_at else "TBA"
                updates.append(f"🆕 [{w.source}] Added: {w.title} ({w.price})\n   Sale: {when}\n   {w.url}")
            elif prev.get("sale_at") != sale_iso and sale_iso is not None:
                updates.append(
                    f"🗓️ [{w.source}] Sale date updated: {w.title}\n"
                    f"   New time: {w.sale_at.strftime('%d %b %Y, %I:%M %p IST')}\n   {w.url}"
                )

        # Upcoming reminders (24h and 30m before)
        if w.sale_at and not w.available:
            delta = w.sale_at - now
            key = f"{w.id}:{sale_iso}"
            if timedelta(minutes=30) < delta <= timedelta(hours=24) and key not in state.notified_24h:
                msg = (
                    f"⏰ 24h Reminder [{w.source}]: {w.title}\n"
                    f"Sale goes live at {w.sale_at.strftime('%d %b %Y, %I:%M %p IST')} ({w.price})\n{w.url}"
                )
                if send_telegram_message(msg):
                    state.notified_24h.add(key)
            if timedelta(seconds=0) < delta <= timedelta(minutes=30) and key not in state.notified_30m:
                msg = (
                    f"🚨 30-Minute Warning [{w.source}]: {w.title}\n"
                    f"Sale goes live at {w.sale_at.strftime('%I:%M %p IST')} ({w.price})!\n{w.url}"
                )
                if send_telegram_message(msg):
                    state.notified_30m.add(key)

        if w.available and w.id not in state.notified_live:
            live_now.append(w)

    if updates:
        send_telegram_message("📋 Watch List Updated:\n\n" + "\n\n".join(updates))

    # Reset live set for items that went out of stock so future restocks alert again
    state.notified_live &= live_ids
    if live_now:
        body = "🟢 SALE LIVE NOW!\n\n" + "\n\n".join(format_watch_line(w) for w in live_now)
        if send_telegram_message(body):
            state.notified_live.update(w.id for w in live_now)

    state.catalog = new_catalog
    return len(live_now)


async def run_once(
    state: BotState,
    cache: dict,
    scrape_every: int,
    allow_periodic_scrape: bool = True,
    scrape_on_start: bool = True,
) -> None:
    pending = parse_commands(state)
    state.save()

    for _, reply, chat_id in (p for p in pending if p[0] == "reply"):
        send_telegram_message(reply, chat_id)

    deferred = [p for p in pending if p[0] != "reply"]
    needs_fresh = any(p[0] in ("check", "find") for p in deferred)
    needs_watches = any(p[0] in ("status", "upcoming", "check", "find") for p in deferred)
    backoff = min(900, scrape_every * (2 ** int(cache.get("block_streak", 0))))
    due = allow_periodic_scrape and (time.monotonic() - cache["last_scrape"]) >= backoff

    if due or needs_fresh or ((scrape_on_start or needs_watches) and not cache["watches"]):
        try:
            watches = await fetch_dwc_watches()
            cache["watches"] = watches
            cache["checked_at"] = datetime.now(IST).strftime("%d %b %Y, %I:%M:%S %p IST")
            cache["last_scrape"] = time.monotonic()
            cache["block_streak"] = 0
            cache["scraped_ok"] = True
            new_live = process_watches(state, watches)
            state.save()
            logger.info("%d watches, %d live, %d new live alerts, %d commands",
                        len(watches), sum(w.available for w in watches), new_live, len(pending))
        except BlockedError as exc:
            cache["block_streak"] = int(cache.get("block_streak", 0)) + 1
            cache["last_scrape"] = time.monotonic()
            cache["scraped_ok"] = False
            if not cache["watches"]:
                cache["watches"] = watches_from_state(state)
                cache["checked_at"] = "cached catalog (store blocked)"
            logger.error("Scrape blocked; keeping job alive and retrying later: %s", exc)
            if settings.owner_id() and not cache.get("block_notified"):
                send_telegram_message(
                    f"⚠️ Watch Drop scrape blocked: {exc}\n\n"
                    "The job is still running and will retry with public Shopify fallbacks. "
                    "Telegram commands still use the last saved catalog.",
                    settings.owner_id(),
                )
                cache["block_notified"] = True
            if needs_fresh:
                for kind, _, chat_id in deferred:
                    if kind in ("check", "find"):
                        send_telegram_message(
                            "Store scrape is temporarily blocked; showing the last saved catalog.",
                            chat_id,
                        )

    watches: list[DwcWatch] = cache["watches"]
    checked_at: str = cache["checked_at"]
    for kind, arg, chat_id in deferred:
        if kind in ("status", "check"):
            live = [w for w in watches if w.available]
            upcoming = sorted([w for w in watches if w.sale_at], key=lambda w: w.sale_at)  # type: ignore[arg-type]
            sections = [f"Watch Drop Status (checked {checked_at}):"]
            if live:
                sections.append("🟢 LIVE / IN STOCK:\n" + "\n\n".join(format_watch_line(w) for w in live))
            if upcoming:
                sections.append("🗓️ UPCOMING SALES:\n" + "\n\n".join(format_watch_line(w) for w in upcoming))
            if not live and not upcoming:
                sections.append("No watches are live or have a scheduled upcoming date right now.")
            send_telegram_message("\n\n".join(sections), chat_id)
        elif kind == "upcoming":
            upcoming = sorted([w for w in watches if w.sale_at], key=lambda w: w.sale_at)  # type: ignore[arg-type]
            roadmaps = await fetch_upcoming_roadmaps()
            sections = [f"Upcoming Watch Drops (checked {checked_at}):"]
            if upcoming:
                sections.append("🗓️ DATED SALES:\n" + "\n\n".join(format_watch_line(w) for w in upcoming))
            for source, url, lines in roadmaps:
                sections.append(f"📅 [{source}] LAUNCH SCHEDULE:\n" + "\n".join(lines) + f"\n\nSource: {url}")
            if not upcoming and not roadmaps:
                sections.append("No upcoming sales or launch roadmaps found right now.")
            send_telegram_message("\n\n".join(sections), chat_id)
        elif kind == "find":
            hits = [w for w in watches if arg in w.title.lower() or arg in w.url.lower()]
            reply = (
                f"Results for '{arg}' ({len(hits)} found):\n\n" + "\n\n".join(format_watch_line(w) for w in hits[:15])
                if hits else f"No watches found for '{arg}'."
            )
            send_telegram_message(reply, chat_id)


def watches_from_state(state: BotState) -> list[DwcWatch]:
    """Rebuild a command-friendly watch list from the last saved catalog."""
    items: list[DwcWatch] = []
    for pid, raw in state.catalog.items():
        source = "Kala" if pid.startswith("kala:") else "DWC"
        sale_at = None
        sale_iso = raw.get("sale_at")
        if sale_iso:
            try:
                sale_at = datetime.fromisoformat(sale_iso)
            except ValueError:
                sale_at = None
        items.append(
            DwcWatch(
                id=pid,
                title=str(raw.get("title") or pid),
                price="N/A",
                url=str(raw.get("url") or ""),
                available=bool(raw.get("available")),
                sale_at=sale_at,
                source=source,
            )
        )
    return items


def sale_window_seconds(state: BotState, now: datetime) -> int | None:
    """Return loop duration (seconds) if any tracked watch has a sale_at within [-10m, +60m] of now."""
    window_end: datetime | None = None
    for item in state.catalog.values():
        sale_iso = item.get("sale_at")
        if not sale_iso or item.get("available"):
            continue
        try:
            sale_at = datetime.fromisoformat(sale_iso)
        except ValueError:
            continue
        if timedelta(minutes=-10) <= (sale_at - now) <= timedelta(minutes=60):
            target = min(sale_at + timedelta(minutes=5), now + timedelta(minutes=65))
            if window_end is None or target > window_end:
                window_end = target
    if window_end is None:
        return None
    return max(0, int((window_end - now).total_seconds()))


async def main() -> None:
    loop_seconds = int(os.getenv("LOOP_SECONDS", "0"))
    every = int(os.getenv("CHECK_EVERY", "10"))
    scrape_every = int(os.getenv("SCRAPE_EVERY", "120"))
    gatekeeper = os.getenv("GATEKEEPER", "0") == "1"
    state = BotState(settings.state_file)
    now = datetime.now(IST)
    today_ist = now.date().isoformat()

    allow_periodic_scrape = True
    scrape_on_start = True

    if gatekeeper:
        win_secs = sale_window_seconds(state, now)
        needs_daily = (not state.catalog) or (now.hour >= 9 and state.last_daily_date != today_ist)
        allow_periodic_scrape = win_secs is not None
        scrape_on_start = needs_daily or (win_secs is not None)
        if win_secs is not None:
            loop_seconds = max(loop_seconds, win_secs)
            logger.info("Sale window active; polling stores & Telegram for %ds.", loop_seconds)
        else:
            logger.info(
                "Telegram polling mode for %ds (daily_scrape=%s).",
                loop_seconds,
                scrape_on_start,
            )

    cache: dict = {
        "watches": [],
        "checked_at": "pending",
        "last_scrape": -1e9,
        "block_streak": 0,
        "scraped_ok": False,
    }
    end = time.monotonic() + loop_seconds
    while True:
        started = time.monotonic()
        try:
            await run_once(
                state,
                cache,
                scrape_every,
                allow_periodic_scrape=allow_periodic_scrape,
                scrape_on_start=scrape_on_start,
            )
            scrape_on_start = False
            now_ist = datetime.now(IST)
            if cache.get("scraped_ok") and now_ist.hour >= 9 and state.last_daily_date != now_ist.date().isoformat():
                state.last_daily_date = now_ist.date().isoformat()
                state.save()
        except BlockedError as exc:
            # Safety net: never kill the Telegram loop on a transient store block.
            logger.error("Scrape blocked outside run_once: %s", exc)
            cache["last_scrape"] = time.monotonic()
            state.save()
        except Exception:
            logger.exception("Check failed")
        if started + every >= end:
            break
        await asyncio.sleep(max(0.0, every - (time.monotonic() - started)))


if __name__ == "__main__":
    asyncio.run(main())
