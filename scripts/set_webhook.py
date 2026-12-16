"""Tell Telegram where to send updates.

Run from the project folder:
  .venv\\Scripts\\python.exe -m scripts.set_webhook https://YOUR-URL   set the webhook to https://YOUR-URL/webhook
  .venv\\Scripts\\python.exe -m scripts.set_webhook info               show the current webhook and its last error
  .venv\\Scripts\\python.exe -m scripts.set_webhook delete             remove it (needed before polling again)
"""
import asyncio
import sys

from app import config
from app.telegram import Telegram


async def main(arg: str):
    telegram = Telegram()
    try:
        if arg == "delete":
            await telegram.call("deleteWebhook")
            print("Webhook removed. You can use polling again.")
        elif arg == "info":
            info = await telegram.call("getWebhookInfo")
            print(f"URL: {info.get('url') or '(none)'}")
            print(f"Waiting updates: {info.get('pending_update_count', 0)}")
            if info.get("last_error_message"):
                print(f"Last error: {info['last_error_message']}")
        elif arg.startswith("https://"):
            if not config.WEBHOOK_SECRET:
                raise SystemExit("WEBHOOK_SECRET is empty in .env.")
            print(f"Webhook set to {await telegram.set_webhook(arg)}")
        else:
            raise SystemExit(__doc__)
    finally:
        await telegram.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    asyncio.run(main(sys.argv[1]))
