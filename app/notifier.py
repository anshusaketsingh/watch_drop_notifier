import logging
import httpx
from app.config import settings
from app.scraper import DwcWatch

logger = logging.getLogger(__name__)
MAX_CHARS = 4000


def _send_one(chat_id: str, body: str, share_contact: bool = False) -> bool:
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    for i in range(0, len(body), MAX_CHARS):
        payload: dict = {"chat_id": chat_id, "text": body[i : i + MAX_CHARS]}
        if share_contact:
            payload["reply_markup"] = {
                "keyboard": [[{"text": "Share my phone number (optional)", "request_contact": True}]],
                "one_time_keyboard": True,
                "resize_keyboard": True,
            }
        r = httpx.post(url, json=payload, timeout=20)
        if r.status_code != 200:
            logger.error("Telegram send to %s failed: %s", chat_id, r.text)
            return False
    return True


def send_telegram_message(body: str, chat_id: str | None = None, share_contact: bool = False) -> bool:
    """Send to one chat, or broadcast to all allowed chats."""
    targets = [chat_id] if chat_id else settings.allowed_chat_ids()
    if not (settings.telegram_bot_token and targets):
        logger.warning("Telegram not configured; skipping send. Message:\n%s", body)
        return False
    return any([_send_one(t, body, share_contact) for t in targets])


def get_updates(offset: int) -> list[dict]:
    """Fetch unread Telegram messages (non-blocking)."""
    if not settings.telegram_bot_token:
        return []
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getUpdates"
    r = httpx.get(url, params={"offset": offset, "timeout": 0}, timeout=20)
    return r.json().get("result", []) if r.status_code == 200 else []


def format_watch_line(w: DwcWatch) -> str:
    status = "LIVE / IN STOCK" if w.available else (
        f"Sale: {w.sale_at.strftime('%d %b %Y, %I:%M %p IST')}" if w.sale_at else "Out of stock"
    )
    icon = "✅" if w.available else ("🗓️" if w.sale_at else "❌")
    return f"{icon} [{w.source}] {w.title} - {w.price}\n   {status}\n   {w.url}"
