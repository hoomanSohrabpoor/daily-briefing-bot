"""Run the bot locally with polling, without ngrok or a webhook.

Run from the project folder:  .venv\\Scripts\\python.exe -m scripts.polling
"""
import asyncio
import logging

import httpx

from app import db
from app.handlers import handle_update
from app.scheduler import catch_up, create_scheduler
from app.telegram import Telegram, TelegramError

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def main():
    db.migrate()
    telegram = Telegram()
    scheduler = create_scheduler(telegram)
    scheduler.start()
    catch_up_task = asyncio.create_task(catch_up(telegram))  # send anything missed while the bot was off
    offset = None
    print("Bot is running with polling. Press Ctrl+C to stop.")
    try:
        while True:
            try:
                updates = await telegram.call("getUpdates", timeout=30, offset=offset)
            except TelegramError as error:
                if error.code == 409:
                    raise SystemExit(
                        "A webhook is set, so polling is not allowed. "
                        "Remove it first: .venv\\Scripts\\python.exe -m scripts.set_webhook delete"
                    )
                raise
            except httpx.HTTPError as error:
                # Print only the error type: the full error contains the URL, which contains the token.
                print(f"Connection problem ({type(error).__name__}), retrying in 5 seconds")
                await asyncio.sleep(5)
                continue

            for update in updates:
                offset = update["update_id"] + 1
                try:
                    await handle_update(update, telegram)
                except Exception:
                    logger.exception("Failed to handle update %s", update["update_id"])
    finally:
        catch_up_task.cancel()
        scheduler.shutdown(wait=False)
        await telegram.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.")
