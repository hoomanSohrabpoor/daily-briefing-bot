import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request

from app import alerts, config, db
from app.handlers import handle_update
from app.scheduler import catch_up, create_scheduler
from app.telegram import Telegram

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.migrate()
    logger.info("Joining is %s", "open (INVITE_CODE is set)" if config.INVITE_CODE else "closed (no INVITE_CODE)")
    # One shared Telegram client for the whole app, closed cleanly on shutdown.
    app.state.telegram = Telegram()
    if config.PUBLIC_URL and config.WEBHOOK_SECRET:
        # On a server the address is known, so register the webhook ourselves.
        try:
            logger.info("Webhook set to %s", await app.state.telegram.set_webhook(config.PUBLIC_URL))
        except Exception:
            logger.exception("Could not set the webhook")
    # The scheduler runs inside this same process, on the same event loop as FastAPI.
    scheduler = create_scheduler(app.state.telegram)
    scheduler.start()
    # Send anything missed while the bot was off. In the background, so startup stays fast.
    app.state.catch_up = asyncio.create_task(catch_up(app.state.telegram))
    # Tell the owner the bot (re)started: frequent restarts are a sign of trouble on the host.
    try:
        version = config.VERSION or "local"
        await app.state.telegram.send_message(config.OWNER_ID, f"🔄 Bot started (version <code>{version}</code>).")
    except Exception:
        logger.exception("Could not send the start-up note")
    yield
    scheduler.shutdown(wait=False)
    await app.state.telegram.close()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    # Anyone on the internet can call this URL. Only Telegram knows the secret.
    received = (x_telegram_bot_api_secret_token or "").encode()
    if not config.WEBHOOK_SECRET or not hmac.compare_digest(received, config.WEBHOOK_SECRET.encode()):
        raise HTTPException(status_code=403)

    update = await request.json()
    try:
        await handle_update(update, request.app.state.telegram)
    except Exception as error:
        # Still answer 200: otherwise Telegram keeps re-sending the same update.
        # But tell the owner, so a hidden failure doesn't look like "the bot just stopped".
        logger.exception("Failed to handle update %s", update.get("update_id"))
        await alerts.alert(request.app.state.telegram, "handling a message", error)
    return {"ok": True}
