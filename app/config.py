import os
from dataclasses import dataclass


@dataclass
class Settings:
    bot_token: str = ""
    database_url: str = "sqlite:///./expense_tracker.db"
    bot_mode: str = "polling"  # polling | webhook
    webhook_url: str = ""  # full public URL, e.g. https://mybot.onrender.com/webhook
    webhook_secret: str = ""
    port: int = 8000
    host: str = "0.0.0.0"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            bot_token=os.getenv("BOT_TOKEN", ""),
            database_url=normalize_database_url(
                os.getenv("DATABASE_URL", "sqlite:///./expense_tracker.db")
            ),
            bot_mode=os.getenv("BOT_MODE", "polling").lower(),
            webhook_url=os.getenv("WEBHOOK_URL", "")
            or (
                os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/") + "/webhook"
                if os.getenv("RENDER_EXTERNAL_URL")
                else ""
            ),
            webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
            port=int(os.getenv("PORT", "8000")),
            host=os.getenv("HOST", "0.0.0.0"),
        )


def normalize_database_url(url: str) -> str:
    """Render/Heroku/Neon sometimes give postgres:// — SQLAlchemy needs postgresql://."""
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url
