"""Set the bot's public profile texts and command menu on Telegram.

Run from the project folder:  .venv\\Scripts\\python.exe -m scripts.set_profile
(The profile picture can only be changed with @BotFather: /setuserpic.)
"""
import asyncio

from app.telegram import Telegram

GITHUB_URL = "https://github.com/hoomanSohrabpoor"

# Shown on the bot's profile page (the "bio"). Max 120 characters.
SHORT_DESCRIPTION = (
    "Personal daily briefing bot: Persian date, Rasht weather and daily tasks. "
    f"Code: {GITHUB_URL}"
)

# Shown in an empty chat, under "What can this bot do?". Max 512 characters.
DESCRIPTION = (
    "Every morning: the Persian (Jalali) date, the weather in Rasht and my tasks for the day.\n"
    "Tap a task to mark it done. In the evening it reminds me what is left.\n\n"
    "This is a private bot: only its owner and invited friends can use it.\n\n"
    "Built with Python, FastAPI and PostgreSQL.\n"
    f"Code: {GITHUB_URL}"
)


# Shown in the "/" menu next to the message box.
COMMANDS = [
    ("tasks", "Today's tasks with buttons"),
    ("add", "Add a task: /add Gym daily"),
    ("done", "Mark a task done: /done 2"),
    ("remove", "Delete a task: /remove Gym"),
    ("stats", "The last 7 days, with streaks"),
    ("briefing", "Send the morning briefing now"),
    ("help", "What I can do"),
]


async def main():
    assert len(SHORT_DESCRIPTION) <= 120, f"Short description is {len(SHORT_DESCRIPTION)} characters"
    assert len(DESCRIPTION) <= 512, f"Description is {len(DESCRIPTION)} characters"
    telegram = Telegram()
    try:
        await telegram.call("setMyShortDescription", short_description=SHORT_DESCRIPTION)
        await telegram.call("setMyDescription", description=DESCRIPTION)
        await telegram.call(
            "setMyCommands",
            commands=[{"command": name, "description": text} for name, text in COMMANDS],
        )
        print("Profile texts and command menu updated.")
    finally:
        await telegram.close()


if __name__ == "__main__":
    asyncio.run(main())
