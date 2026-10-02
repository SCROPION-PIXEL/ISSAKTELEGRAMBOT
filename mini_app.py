"""HTTPS Telegram Mini App for the group-points dashboard.

Run with: uvicorn mini_app:app --host 0.0.0.0 --port 8000
"""

import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from telegram import Bot
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError
from supporters import verified_supporter, mark_ranking_supporters
from economy import pending_referrer, qualify_referral_record, daily_reward_amount

from economy import (
    DAILY_REWARD_POINTS,
    DATABASE_PATH,
    all_leaderboards,
    claim_daily,
    initialise_economy,
    member_summary,
    register_member,
    transfer_points,
)


BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "web"
ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER}


def load_environment_file() -> None:
    path = BASE_DIR / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_environment_file()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
if not BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is required to run the Mini App.")

initialise_economy()
app = FastAPI(title="Group Pulse Mini App", docs_url=None, redoc_url=None)
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


class AuthPayload(BaseModel):
    init_data: str


class GroupPayload(AuthPayload):
    chat_id: int


class TransferPayload(GroupPayload):
    recipient_id: int
    amount: int


def authenticated_user(init_data: str) -> dict:
    """Verify Telegram WebApp initData before trusting its user or chat fields."""
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Missing Telegram authentication data.")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        raise HTTPException(status_code=401, detail="Telegram authentication failed.")
    try:
        auth_date = int(pairs["auth_date"])
        user = json.loads(pairs["user"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=401, detail="Invalid Telegram session.") from error
    if time.time() - auth_date > 86_400:
        raise HTTPException(status_code=401, detail="Telegram session expired. Reopen the Mini App.")
    return user


def registered_groups() -> list[int]:
    if not DATABASE_PATH.exists():
        return []
    with sqlite3.connect(DATABASE_PATH) as database:
        rows = database.execute("SELECT chat_id FROM group_settings").fetchall()
    return [row[0] for row in rows]


async def group_member(chat_id: int, user_id: int):
    try:
        async with Bot(BOT_TOKEN) as bot:
            return await bot.get_chat_member(chat_id, user_id)
    except TelegramError as error:
        raise HTTPException(status_code=403, detail="You cannot access this group’s dashboard.") from error


async def require_group_member(chat_id: int, user: dict):
    if chat_id not in registered_groups():
        raise HTTPException(status_code=404, detail="This group is not registered with the bot yet.")
    member = await group_member(chat_id, user["id"])
    if member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
        raise HTTPException(status_code=403, detail="You are not a member of this group.")
    if member.status == ChatMemberStatus.ADMINISTRATOR and not admin_permission(chat_id, user["id"], "command:app", True):
        raise HTTPException(status_code=403, detail="The owner has disabled mini app access for you.")
    return member


def display_name(user: dict) -> str:
    return " ".join(part for part in (user.get("first_name"), user.get("last_name")) if part) or "Member"


def admin_permission(chat_id, user_id, capability, default=False):
    """Read the same owner-managed permissions used by the group bot."""
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        try:
            row = database.execute(
                "SELECT enabled FROM admin_permissions WHERE chat_id=? AND user_id=? AND capability=?",
                (chat_id, user_id, capability),
            ).fetchone()
        except sqlite3.OperationalError as error:
            if "no such table" not in str(error):
                raise
            return default
    return bool(row[0]) if row else default


async def dashboard_data(chat_id: int, user: dict) -> dict:
    member = await require_group_member(chat_id, user)
    register_member(chat_id, user["id"], display_name(user), user.get("username"))
    try:
        async with Bot(BOT_TOKEN) as telegram_bot:
            admins = await telegram_bot.get_chat_administrators(chat_id)
        excluded = {entry.user.id for entry in admins if entry.user.is_bot or not admin_permission(chat_id, entry.user.id, "benefit:rankings")}
    except TelegramError as error:
        raise HTTPException(status_code=503, detail="Cannot verify ranking permissions. Please try again.") from error
    try:
        async with Bot(BOT_TOKEN) as bot:
            chat = await bot.get_chat(chat_id)
        title = chat.title or "Group"
    except TelegramError:
        title = "Group"
    boards = all_leaderboards(chat_id, excluded_ids=excluded)
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_ranking_supporters(telegram_bot, [entry for entries in boards.values() for entry in entries])
    return {
        "group": {"id": chat_id, "title": title},
        "is_admin": member.status in ADMIN_STATUSES,
        "can_grant": member.status == ChatMemberStatus.OWNER or (
            member.status == ChatMemberStatus.ADMINISTRATOR and admin_permission(chat_id, user["id"], "command:grant")),
        "can_claim": (member.status not in ADMIN_STATUSES or admin_permission(chat_id, user["id"], "benefit:claims")) and (
            member.status != ChatMemberStatus.ADMINISTRATOR or admin_permission(chat_id, user["id"], "command:claim", True)),
        "me": member_summary(chat_id, user["id"]),
        "leaderboards": boards,
        "daily_reward": DAILY_REWARD_POINTS,
    }


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/groups")
async def groups(payload: AuthPayload) -> dict:
    user = authenticated_user(payload.init_data)
    results = []
    for chat_id in registered_groups():
        try:
            member = await group_member(chat_id, user["id"])
            if member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
                continue
            async with Bot(BOT_TOKEN) as bot:
                chat = await bot.get_chat(chat_id)
            results.append(
                {
                    "id": chat_id,
                    "title": chat.title or "Group",
                    "is_admin": member.status in ADMIN_STATUSES,
                }
            )
        except HTTPException:
            continue
    return {"user": {"id": user["id"], "name": display_name(user)}, "groups": results}


@app.post("/api/dashboard")
async def dashboard(payload: GroupPayload) -> dict:
    return await dashboard_data(payload.chat_id, authenticated_user(payload.init_data))


@app.post("/api/daily")
async def daily(payload: GroupPayload) -> dict:
    user = authenticated_user(payload.init_data)
    member = await require_group_member(payload.chat_id, user)
    if member.status in ADMIN_STATUSES and not admin_permission(payload.chat_id, user["id"], "benefit:claims"):
        raise HTTPException(status_code=403, detail="Administrators do not participate in member rewards.")
    if member.status == ChatMemberStatus.ADMINISTRATOR and not admin_permission(payload.chat_id, user["id"], "command:claim", True):
        raise HTTPException(status_code=403, detail="The owner has disabled claims for you.")
    supporter = False
    live_name = getattr(getattr(member, "user", None), "full_name", "")
    async with Bot(BOT_TOKEN) as telegram_bot:
        supporter = await verified_supporter(telegram_bot, user["id"], live_name)
    claimed, points = claim_daily(payload.chat_id, user["id"], display_name(user), user.get("username"), supporter=supporter)
    if claimed:
        referrer_id = pending_referrer(payload.chat_id, user["id"])
        if referrer_id is not None:
            try:
                referrer = await group_member(payload.chat_id, referrer_id)
                if referrer.status not in ADMIN_STATUSES or admin_permission(payload.chat_id, referrer_id, "benefit:referrals"):
                    if referrer.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
                        qualify_referral_record(payload.chat_id, user["id"], 100)
            except HTTPException:
                pass
    return {"claimed": claimed, "points": points, "reward": daily_reward_amount(payload.chat_id, user["id"])}


@app.post("/api/transfer")
async def transfer(payload: TransferPayload) -> dict:
    user = authenticated_user(payload.init_data)
    actor = await require_group_member(payload.chat_id, user)
    if actor.status != ChatMemberStatus.OWNER and not (
        actor.status == ChatMemberStatus.ADMINISTRATOR and admin_permission(payload.chat_id, user["id"], "command:grant")
    ):
        raise HTTPException(status_code=403, detail="Only the owner or an explicitly authorized administrator can grant points.")
    recipient = await group_member(payload.chat_id, payload.recipient_id)
    if recipient.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
        raise HTTPException(status_code=400, detail="That user is not in this group.")
    if recipient.status in ADMIN_STATUSES and not admin_permission(payload.chat_id, payload.recipient_id, "benefit:grants"):
        raise HTTPException(status_code=403, detail="Administrators cannot receive group points.")
    try:
        points = transfer_points(
            payload.chat_id,
            recipient.user.id,
            recipient.user.full_name,
            recipient.user.username,
            payload.amount,
            user["id"],
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"recipient": recipient.user.full_name, "points": points, "amount": payload.amount}
