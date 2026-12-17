"""Who may use the bot: the owner, plus friends who joined with the invite code."""
import hmac
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, select, update

from app import config, db

u = db.users


@dataclass
class User:
    id: int
    chat_id: int
    name: str


def _user(row) -> User:
    return User(row.id, row.chat_id, row.name)


def get(conn: Connection, user_id: int) -> User | None:
    """The user, if they are an active member."""
    row = conn.execute(select(u).where(u.c.id == user_id, u.c.active == 1)).first()
    return _user(row) if row else None


def all_active(conn: Connection) -> list[User]:
    return [_user(row) for row in conn.execute(select(u).where(u.c.active == 1).order_by(u.c.joined_at))]


# Phones change what people type: Persian/Arabic keyboards give different digits and add invisible
# direction marks, and "smart punctuation" turns "-" into long dashes. Map all of those to plain ASCII.
_PLAIN = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩‐‑‒–—―−",
    "01234567890123456789-------",
    "​‌‍‎‏⁦⁧⁨⁩‪‫‬‭‮﻿",
)


def _normalize_code(code: str) -> str:
    return code.translate(_PLAIN).strip().lower()


def invite_code_is_valid(code: str) -> bool:
    """Joining is closed when no INVITE_CODE is set. compare_digest: no timing leaks.

    Case, Persian digits, invisible marks and dash styles don't matter: people type codes on phones.
    """
    if not config.INVITE_CODE:
        return False
    return hmac.compare_digest(_normalize_code(code).encode(), _normalize_code(config.INVITE_CODE).encode())


def join(conn: Connection, user_id: int, chat_id: int, name: str) -> User:
    """Add a user, or bring back one who was removed. Their old tasks are still there."""
    now = datetime.now(config.TIMEZONE).isoformat(timespec="seconds")
    statement = db.insert_for(conn, u).values(id=user_id, chat_id=chat_id, name=name, active=1, joined_at=now)
    conn.execute(statement.on_conflict_do_update(
        index_elements=[u.c.id], set_={"chat_id": chat_id, "name": name, "active": 1},
    ))
    return User(user_id, chat_id, name)


def deactivate(conn: Connection, user_id: int) -> bool:
    """Stop serving a user (after /kick, or when they blocked the bot). Returns False if unknown.

    The owner is never deactivated: otherwise blocking the bot once would lock them out for good.
    """
    if user_id == config.OWNER_ID:
        return False
    result = conn.execute(update(u).where(u.c.id == user_id, u.c.active == 1).values(active=0))
    return result.rowcount > 0
