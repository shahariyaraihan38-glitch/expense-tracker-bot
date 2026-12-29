import asyncio
import logging
from contextlib import asynccontextmanager

from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Request

from .bot import build_bot, build_dispatcher
from .config import Settings
from .db import Database, database_from_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, db: Database | None = None,
               bot=None, dp=None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.bot_mode == "webhook" and app.state.bot is not None and settings.webhook_url:
            await app.state.bot.set_webhook(
                url=settings.webhook_url,
                secret_token=settings.webhook_secret or None,
                drop_pending_updates=False,
            )
            logger.info("Webhook set to %s", settings.webhook_url)
        yield

    app = FastAPI(title="Expense Tracker Bot", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.bot = bot
    app.state.dp = dp

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/")
    async def root():
        return {"status": "ok", "service": "expense-tracker-bot"}

    @app.post("/webhook")
    async def webhook(request: Request,
                      x_telegram_bot_api_secret_token: str | None = Header(default=None)):
        if settings.webhook_secret and x_telegram_bot_api_secret_token != settings.webhook_secret:
            raise HTTPException(status_code=403, detail="bad secret")
        if app.state.bot is None or app.state.dp is None:
            raise HTTPException(status_code=503, detail="bot not configured")
        data = await request.json()
        update = Update.model_validate(data, context={"bot": app.state.bot})
        await app.state.dp.feed_update(app.state.bot, update)
        return {"ok": True}

    return app


async def run_polling(settings: Settings) -> None:
    db = database_from_settings(settings)
    bot = build_bot(settings.bot_token)
    dp = build_dispatcher(db)
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot)


def main() -> None:
    settings = Settings.from_env()
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN environment variable is not set")
    if settings.bot_mode == "polling":
        asyncio.run(run_polling(settings))
    else:
        import uvicorn

        db = database_from_settings(settings)
        bot = build_bot(settings.bot_token)
        dp = build_dispatcher(db)
        app = create_app(settings, db=db, bot=bot, dp=dp)
        uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
