import json
from pathlib import Path


class BotState:
    """Persists known DWC catalog, sale reminders, live alerts, viewers, and Telegram offset."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.catalog: dict[str, dict] = {}  # product_id -> {title, sale_at, available, url}
        self.notified_24h: set[str] = set()  # "<pid>:<sale_at_iso>"
        self.notified_30m: set[str] = set()  # "<pid>:<sale_at_iso>"
        self.notified_live: set[str] = set()  # product_ids currently in stock
        self.viewers: list[str] = []
        self.requested: set[str] = set()
        self.last_update_id: int = 0
        self.last_daily_date: str = ""  # YYYY-MM-DD (IST) of last daily check
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if isinstance(data.get("catalog"), dict):
            self.catalog = data["catalog"]
        self.notified_24h = {str(x) for x in data.get("notified_24h", [])}
        self.notified_30m = {str(x) for x in data.get("notified_30m", [])}
        self.notified_live = {str(x) for x in data.get("notified_live", [])}
        self.viewers = [str(x) for x in data.get("viewers", [])]
        self.requested = {str(x) for x in data.get("requested", [])}
        self.last_update_id = int(data.get("last_update_id", 0))
        self.last_daily_date = str(data.get("last_daily_date", ""))

    def save(self) -> None:
        payload = {
            "catalog": self.catalog,
            "notified_24h": sorted(self.notified_24h),
            "notified_30m": sorted(self.notified_30m),
            "notified_live": sorted(self.notified_live),
            "viewers": self.viewers,
            "requested": sorted(self.requested),
            "last_update_id": self.last_update_id,
            "last_daily_date": self.last_daily_date,
        }
        text = json.dumps(payload, indent=2) + "\n"
        if not self.path.exists() or self.path.read_text(encoding="utf-8") != text:
            self.path.write_text(text, encoding="utf-8")
