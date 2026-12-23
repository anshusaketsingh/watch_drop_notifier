from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    approved_viewers: list[str] = []
    state_file: str = "state.json"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def owner_id(self) -> str:
        return self.telegram_chat_id.split(",")[0].strip()

    def allowed_chat_ids(self) -> list[str]:
        """Owner first, then chat-approved viewers (deduplicated)."""
        ids = [self.owner_id()] if self.owner_id() else []
        return ids + [v for v in self.approved_viewers if v not in ids]


settings = Settings()
