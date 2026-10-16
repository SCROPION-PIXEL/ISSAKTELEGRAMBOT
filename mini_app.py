"""HTTPS Telegram Mini App for the group-points dashboard.

Run with: uvicorn mini_app:app --host 0.0.0.0 --port 8000
"""

import hashlib
import hmac
import json
import os
import sqlite3
import time
import asyncio
from contextlib import asynccontextmanager, suppress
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
from supporters import verified_supporter, mark_ranking_supporters, mark_panel_supporters
from developer_access import is_developer
import subscriptions
import subscription_launch
import peer_deals
from telegram import LabeledPrice
from economy import member_message_periods, member_claim_streak, claim_streak_leaderboard, chatter_period_leaderboard, chatter_period_rank, member_rank
from cashout_store import initialize_cashouts, reserve_cashout, mark_cashout_notified, release_undelivered_cashout, CashoutError, CASHOUT_METHODS
from cashout_flow import CashoutFlow
from pydantic import StrictInt, StrictBool, Field
from economy import pending_referrer, qualify_referral_record, daily_reward_amount, referral_progress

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
initialize_cashouts(DATABASE_PATH)
@asynccontextmanager
async def game_lifespan(app):
    from custom_prediction_events import run_deadlines
    from prediction_games import run_coin_settlements
    class GameMessenger:
        async def send_message(self,*args,**kwargs):
            async with Bot(BOT_TOKEN) as game_bot:
                return await game_bot.send_message(*args,**kwargs)
    # Telegram connectivity must never prevent local deadline refunds or app startup.
    task=asyncio.create_task(run_deadlines(DATABASE_PATH,GameMessenger()))
    coin_task=asyncio.create_task(run_coin_settlements(DATABASE_PATH))
    try:
        yield
    finally:
        task.cancel()
        coin_task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with suppress(asyncio.CancelledError):
            await coin_task


app = FastAPI(title="Group Pulse Mini App", docs_url=None, redoc_url=None,lifespan=game_lifespan)
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.middleware("http")
async def dashboard_cache_policy(request, call_next):
    if request.url.path.startswith('/api/plans/') and not subscription_launch.available():
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':subscription_launch.UNAVAILABLE,'available':False}, status_code=503, headers={'Cache-Control':'no-store'})
    if request.method == 'POST' and request.url.path.startswith('/api/') and not request.url.path.startswith('/api/plans'):
        try:
            body = await request.json()
        except (ValueError, TypeError):
            body = {}
        chat_id = body.get('chat_id') if isinstance(body, dict) else None
        if subscription_launch.available() and isinstance(chat_id, int) and not subscriptions.legacy(chat_id):
            path = request.url.path
            level = 'advanced' if path.startswith('/api/developer') or path.startswith('/api/staff/access') or path.startswith('/api/staff/administrators') or path.startswith('/api/staff/visibility') or path == '/api/staff/account-review' or path == '/api/staff/member-activity' else 'basic' if path.startswith('/api/staff/media') or path in ('/api/dashboard','/api/staff','/api/staff/action','/api/staff/member-info') else 'economy'
            if path == '/api/staff/action' and body.get('command') in ('grant','setbal'):
                level = 'economy'
            if not subscriptions.feature(chat_id, level):
                from fastapi.responses import JSONResponse
                return JSONResponse({'detail':'Your group plan does not include this feature. Open Plans to upgrade.'}, status_code=403)
    response = await call_next(request)
    # Telegram webviews must fetch current controls and never retain private API data.
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


class AuthPayload(BaseModel):
    init_data: str


class GroupPayload(AuthPayload):
    chat_id: int


class RankingPhotoPayload(GroupPayload):
    user_id: StrictInt


_ranking_photo_cache = {}


@app.post('/api/ranking/photo')
async def ranking_photo(payload: RankingPhotoPayload):
    """Serve a thumbnail through the authenticated API, never a bot-token URL."""
    import asyncio
    import base64
    from io import BytesIO
    from PIL import Image, ImageOps
    user = authenticated_user(payload.init_data)
    await require_group_member(payload.chat_id, user)
    if payload.user_id <= 0:
        raise HTTPException(400, 'Invalid member ID.')
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        known = database.execute('SELECT 1 FROM member_stats WHERE chat_id=? AND user_id=?', (payload.chat_id, payload.user_id)).fetchone()
    if not known:
        raise HTTPException(404, 'Member not recorded in this group.')
    key = (payload.chat_id, payload.user_id)
    cached = _ranking_photo_cache.get(key)
    if cached and cached[0] > time.monotonic():
        return {'photo_url': cached[1]}
    photo_url = None
    try:
        async with Bot(BOT_TOKEN) as telegram_bot:
            photos = await telegram_bot.get_user_profile_photos(payload.user_id, limit=1)
            if photos.photos:
                photo_file = await telegram_bot.get_file(photos.photos[0][0].file_id)
                raw = await photo_file.download_as_bytearray()
                if len(raw) <= 2_000_000:
                    def thumbnail():
                        with Image.open(BytesIO(raw)) as source:
                            image = ImageOps.fit(source.convert('RGB'), (64, 64), method=Image.Resampling.LANCZOS)
                        output = BytesIO()
                        image.save(output, format='JPEG', quality=85)
                        return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
                    photo_url = await asyncio.to_thread(thumbnail)
    except (TelegramError, OSError, ValueError):
        pass  # Hidden or unavailable profile photos use a circular initial instead.
    if len(_ranking_photo_cache) >= 256:
        _ranking_photo_cache.pop(next(iter(_ranking_photo_cache)))
    _ranking_photo_cache[key] = (time.monotonic() + (300 if photo_url else 60), photo_url)
    return {'photo_url': photo_url}


class TransferPayload(GroupPayload):
    recipient_id: int
    amount: int


class CashoutPayload(GroupPayload):
    coins: StrictInt
    method: str
    address: str
    confirmation_token: str


class StaffAction(GroupPayload):
    command: str
    target_id: StrictInt
    amount: StrictInt = 0
    reason: str = "Warning issued by a group administrator."


class MemberInfoPayload(GroupPayload):
    query: str


@app.post("/api/staff/member-info")
async def staff_member_info(payload: MemberInfoPayload):
    from member_info import member_info
    user=authenticated_user(payload.init_data)
    actor=await require_staff(payload.chat_id,user)
    if not is_developer(user["id"]) and actor.status!=ChatMemberStatus.OWNER and not admin_permission(payload.chat_id,user["id"],"command:info",True):
        raise HTTPException(403,"The owner has disabled member lookup for you.")
    try:
        async with Bot(BOT_TOKEN) as telegram_bot:
            return await member_info(telegram_bot,DATABASE_PATH,payload.chat_id,payload.query)
    except ValueError as error:
        raise HTTPException(400,str(error)) from error
    except TelegramError as error:
        raise HTTPException(400,"Telegram could not find or verify this member.") from error


class DeveloperPermission(GroupPayload):
    target_id: StrictInt
    capability: str
    enabled: bool


class RestrictionChange(GroupPayload):
    key: str
    enabled: StrictBool


async def require_restriction_developer(payload):
    user = authenticated_user(payload.init_data)
    if not is_developer(user['id']):
        raise HTTPException(403, 'Developer access only.')
    await require_group_member(payload.chat_id, user)
    return user


@app.post('/api/developer/restrictions')
async def restriction_dashboard(payload: GroupPayload):
    await require_restriction_developer(payload)
    import bot as moderation
    import group_restrictions
    import media_controls
    moderation.ensure_group(payload.chat_id)
    rows = {}
    tables = {'blocked_words': 'word', 'blockaz_terms': 'term', 'admin_permissions': 'user_id,capability,enabled', 'command_visibility': 'scope,command,enabled', 'approved_shared_values': 'value_kind,value'}
    with closing(sqlite3.connect(DATABASE_PATH)) as db:
        for table, columns in tables.items():
            if db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
                try:
                    rows[table] = [list(row) for row in db.execute(f'SELECT {columns} FROM {table} WHERE chat_id=?', (payload.chat_id,))]
                except sqlite3.OperationalError:
                    rows[table] = []
    return {'mentions': group_restrictions.policy(DATABASE_PATH, payload.chat_id),
            'settings': {'filter': moderation.filter_enabled(payload.chat_id), **{key: moderation.safety_feature_enabled(payload.chat_id, key) for key in ['antiflood', 'antiraid', 'cleanservice']}},
            'media': media_controls.categories(DATABASE_PATH, payload.chat_id), 'individual_media': media_controls.individual_rules(DATABASE_PATH, payload.chat_id),
            'records': rows, 'rules': moderation.group_rules(payload.chat_id),
            'fixed': [f'Warnings: {moderation.AUTO_WARNING_THRESHOLD} trigger the existing 24-hour mute policy (Telegram cannot mute owners/admins).',
                      f'Low-value spam: {moderation.LOW_VALUE_SPAM_LIMIT} messages in {moderation.LOW_VALUE_SPAM_WINDOW_SECONDS}s.',
                      'Other bots: banned when detected through joins, membership updates, messages or replies. Startup scans bot admins; use /removebots for existing bots. Admin bots require manual demotion.',
                      'Selected Asian scripts, Arabic, Hebrew and Cyrillic: text and captions are deleted for members, admins and owners; developer exempt. No warnings. Romanized text is not detected.',
                      'Links and wallet addresses: administrator-approved sharing policy remains active.',
                      'Subscription access, cashout limits, referral qualification and developer identity protection remain unchanged.'],
            'note': 'Role switches below apply only to outside mentions. Other protections retain their own rules; existing media and administrator controls are available in their tabs.'}


@app.post('/api/developer/restrictions/action')
async def restriction_action(payload: RestrictionChange):
    user = await require_restriction_developer(payload)
    import bot as moderation
    import group_restrictions
    if payload.key.startswith('mention:'):
        key = payload.key.split(':', 1)[1]
        values = group_restrictions.policy(DATABASE_PATH, payload.chat_id)
        if key not in values: raise HTTPException(400, 'Unknown mention restriction.')
        values[key] = payload.enabled
        group_restrictions.save(DATABASE_PATH, payload.chat_id, values, user['id'])
    elif payload.key == 'filter': moderation.save_filter_state(payload.chat_id, payload.enabled)
    elif payload.key in {'antiflood', 'antiraid', 'cleanservice'}:
        moderation.save_safety_feature(payload.chat_id, payload.key, payload.enabled)
    else: raise HTTPException(400, 'This restriction is not editable here.')
    return {'message': 'Group restriction saved.'}


@app.post("/api/developer/account-review")
async def developer_account_review(payload: GroupPayload):
    from account_review import possible_multiple_accounts
    user = authenticated_user(payload.init_data)
    if not is_developer(user["id"]):
        raise HTTPException(403, "Developer access only.")
    await require_group_member(payload.chat_id, user)
    cases = possible_multiple_accounts(DATABASE_PATH, payload.chat_id)
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_panel_supporters(telegram_bot, [account for case in cases for account in case['accounts']])
    return {"cases": cases}


@app.post("/api/developer")
async def developer_dashboard(payload: GroupPayload):
    import bot as moderation
    user = authenticated_user(payload.init_data)
    if not is_developer(user["id"]):
        raise HTTPException(403, "Developer access only.")
    await require_group_member(payload.chat_id, user)
    async with Bot(BOT_TOKEN) as bot:
        admins = await bot.get_chat_administrators(payload.chat_id)
        supporter_entries = [{'user_id': entry.user.id} for entry in admins if not entry.user.is_bot]
        await mark_panel_supporters(bot, supporter_entries)
        supporter_statuses = {entry['user_id']: entry['supporter'] for entry in supporter_entries}
    capabilities = [("command:" + name, "/" + name) for name in moderation.PERMISSION_COMMANDS] + [("benefit:" + key, label) for key, label in moderation.BENEFIT_OPTIONS]
    return {"admins": [{"id": entry.user.id, "name": entry.user.full_name, "supporter": supporter_statuses.get(entry.user.id, False), "role": entry.status, "permissions": {key: admin_permission(payload.chat_id, entry.user.id, key, key.startswith("command:") and key.split(":",1)[1] not in moderation.OWNER_CAPABILITIES) for key, _ in capabilities}} for entry in admins if not entry.user.is_bot], "capabilities": [{"key": key, "label": label} for key, label in capabilities]}


@app.post("/api/developer/permission")
async def developer_permission(payload: DeveloperPermission):
    import bot as moderation
    user = authenticated_user(payload.init_data)
    if not is_developer(user["id"]):
        raise HTTPException(403, "Developer access only.")
    if is_developer(payload.target_id):
        raise HTTPException(403, "Developer-managed access cannot be changed here.")
    await require_group_member(payload.chat_id, user)
    async with Bot(BOT_TOKEN) as bot:
        target = await bot.get_chat_member(payload.chat_id, payload.target_id)
        if target.status not in ADMIN_STATUSES or target.user.is_bot:
            raise HTTPException(400, "Select a current administrator or owner.")
        try:
            moderation.save_permission(payload.chat_id, payload.target_id, payload.capability, payload.enabled, user["id"])
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        await moderation.sync_admin_permission_menu(bot, payload.chat_id, target)
    return {"message": "Permission updated."}


async def require_staff(chat_id, user):
    member = await require_group_member(chat_id, user)
    if member.status not in ADMIN_STATUSES and not is_developer(user["id"]):
        raise HTTPException(403, "Only group administrators and the owner can access staff tools.")
    return member


@app.post('/api/staff/account-review')
async def customer_account_review(payload: GroupPayload):
    from account_review import possible_multiple_accounts
    user = authenticated_user(payload.init_data)
    actor = await require_staff(payload.chat_id, user)
    if actor.status != ChatMemberStatus.OWNER and not is_developer(user['id']):
        raise HTTPException(403, 'Only the group owner can review sensitive account evidence.')
    if not subscriptions.feature(payload.chat_id, 'advanced'):
        raise HTTPException(403, 'Pro is required for advanced account reviews.')
    cases = possible_multiple_accounts(DATABASE_PATH, payload.chat_id)
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_panel_supporters(telegram_bot, [account for case in cases for account in case['accounts']])
    return {'cases': cases}


@app.post("/api/staff/access")
async def staff_access(payload: GroupPayload):
    import bot as moderation
    user=authenticated_user(payload.init_data)
    actor=await require_staff(payload.chat_id,user)
    can_edit=is_developer(user["id"]) or actor.status==ChatMemberStatus.OWNER
    capabilities=[("command:"+name,"/"+name) for name in moderation.PERMISSION_COMMANDS]+[("benefit:"+key,label) for key,label in moderation.BENEFIT_OPTIONS]
    async with Bot(BOT_TOKEN) as telegram_bot:
        admins=await telegram_bot.get_chat_administrators(payload.chat_id)
        supporter_entries = [{'user_id': entry.user.id} for entry in admins if not entry.user.is_bot]
        await mark_panel_supporters(telegram_bot, supporter_entries)
        supporter_statuses = {entry['user_id']: entry['supporter'] for entry in supporter_entries}
    return {"can_edit":can_edit,"admins":[{"id":entry.user.id,"name":entry.user.full_name,"supporter":supporter_statuses.get(entry.user.id,False),"role":entry.status,"developer":is_developer(entry.user.id),"permissions":{key:admin_permission(payload.chat_id,entry.user.id,key,key.startswith("command:") and key.split(":",1)[1] not in moderation.OWNER_CAPABILITIES) for key,_ in capabilities}} for entry in admins if not entry.user.is_bot],"capabilities":[{"key":key,"label":label} for key,label in capabilities]}


@app.post("/api/staff/access/permission")
async def staff_access_permission(payload: DeveloperPermission):
    import bot as moderation
    user=authenticated_user(payload.init_data)
    actor=await require_staff(payload.chat_id,user)
    if not is_developer(user["id"]) and actor.status!=ChatMemberStatus.OWNER:
        raise HTTPException(403,"Only the owner or developer can change admin permissions.")
    if is_developer(payload.target_id):
        raise HTTPException(403,"Developer-managed access cannot be changed here.")
    async with Bot(BOT_TOKEN) as telegram_bot:
        target=await telegram_bot.get_chat_member(payload.chat_id,payload.target_id)
        if target.status not in ADMIN_STATUSES or target.user.is_bot:
            raise HTTPException(400,"Select a current admin or owner.")
        if target.status==ChatMemberStatus.OWNER and payload.capability.startswith("command:"):
            raise HTTPException(403,"The group owner's inherent command access cannot be changed here.")
        try:
            moderation.save_permission(payload.chat_id,payload.target_id,payload.capability,payload.enabled,user["id"])
        except ValueError as error:
            raise HTTPException(400,str(error)) from error
        await moderation.sync_admin_permission_menu(telegram_bot,payload.chat_id,target)
    return {"message":"Permission saved."}


@app.post("/api/staff")
async def staff_dashboard(payload: GroupPayload):
    import bot as moderation
    user = authenticated_user(payload.init_data)
    actor = await require_staff(payload.chat_id, user)
    developer = is_developer(user["id"])
    owner = actor.status == ChatMemberStatus.OWNER or developer
    commands = moderation.OWNER_MENU_COMMANDS
    # Include explicitly delegated owner commands, excluding owner-exclusive controls.
    allowed = [command for command in commands if subscriptions.command_enabled(payload.chat_id, command.command) and (owner or (
        command.command not in moderation.NON_DELEGATABLE_OWNER_COMMANDS
        and admin_permission(payload.chat_id, user["id"], "command:" + command.command, command.command not in moderation.OWNER_CAPABILITIES)))]
    with sqlite3.connect(DATABASE_PATH) as database:
        database.row_factory = sqlite3.Row
        referrals = [dict(row) for row in database.execute(
            "SELECT r.*, s.display_name AS invited_name, s.username AS invited_username FROM referrals r "
            "LEFT JOIN member_stats s ON s.chat_id=r.chat_id AND s.user_id=r.referee_id "
            "WHERE r.chat_id=? ORDER BY r.referrer_id, r.created_at DESC", (payload.chat_id,))]
        for record in referrals:
            record["claims"] = database.execute("SELECT COUNT(*) FROM daily_claims WHERE chat_id=? AND user_id=? AND claimed_on>=date(?,'unixepoch')", (payload.chat_id, record["referee_id"], record["created_at"])).fetchone()[0]
            record["messages"] = database.execute("SELECT COALESCE(SUM(message_count),0) FROM member_message_days WHERE chat_id=? AND user_id=? AND activity_date>=date(?,'unixepoch')", (payload.chat_id, record["referee_id"], record["created_at"])).fetchone()[0]
            record['progress'] = referral_progress(database, payload.chat_id, record)
    async with Bot(BOT_TOKEN) as telegram_bot:
        await explain_referral_eligibility(telegram_bot, payload.chat_id, referrals)
        await mark_panel_supporters(telegram_bot, referrals, 'referrer_id', 'referrer_supporter')
        await mark_panel_supporters(telegram_bot, referrals, 'referee_id', 'supporter')
    if not owner:
        admin_menu_names = {c.command for c in moderation.ADMIN_MENU_COMMANDS}
        allowed = [c for c in allowed if c.command not in admin_menu_names or moderation.command_visibility_enabled(payload.chat_id, "admin", c.command)]
    return {"role": "developer" if developer else "owner" if owner else "admin", "commands": [{"name": c.command, "description": c.description, "in_app": c.command in {"warn", "unwarn", "mute", "unmute", "ban", "unban", "setbal", "grant"}} for c in allowed], "referrals": referrals}


class ReferralApproval(GroupPayload):
    referee_id: StrictInt = Field(gt=0)


@app.post("/api/staff/referrals/approve")
async def approve_referral(payload: ReferralApproval):
    import bot as moderation
    user = authenticated_user(payload.init_data)
    await require_staff(payload.chat_id, user)
    if not subscriptions.feature(payload.chat_id, "economy"):
        raise HTTPException(403, "Referral rewards are not enabled in this group.")
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        database.row_factory = sqlite3.Row
        if not database.execute("SELECT 1 FROM sqlite_master WHERE name='referrals'").fetchone():
            raise HTTPException(404, "Referral record not found.")
        row = database.execute("SELECT * FROM referrals WHERE chat_id=? AND referee_id=?",
                               (payload.chat_id,payload.referee_id)).fetchone()
        if not row:
            raise HTTPException(404, "Referral record not found in this group.")
        referral = dict(row)
        if referral["qualified_at"]:
            return {"approved": False, "already_confirmed": True, "message": "Already confirmed; no extra reward was paid."}
        progress = referral_progress(database, payload.chat_id, referral)
    if not progress["activity_met"]:
        raise HTTPException(409, progress["reason"])
    async with Bot(BOT_TOKEN) as telegram_bot:
        try:
            inviter = await telegram_bot.get_chat_member(payload.chat_id, referral["referrer_id"])
            invited = await telegram_bot.get_chat_member(payload.chat_id, payload.referee_id)
        except TelegramError as error:
            raise HTTPException(503, "Member eligibility could not be verified. No reward was paid; try again later.") from error
        outside = {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}
        if inviter.status in outside or invited.status in outside:
            raise HTTPException(409, "The inviter and invited member must still be in this group.")
        if inviter.user.is_bot or invited.user.is_bot or referral["referrer_id"] == payload.referee_id:
            raise HTTPException(409, "Bot accounts and self-referrals are not eligible.")
        if inviter.status in ADMIN_STATUSES and not admin_permission(payload.chat_id,referral["referrer_id"],"benefit:referrals"):
            raise HTTPException(403, "Referral benefits are not enabled for this inviter's staff account.")
    # The same atomic qualifier powers automatic approvals and rechecks the current UTC streak.
    approved = qualify_referral_record(payload.chat_id,payload.referee_id,moderation.REFERRAL_REWARD_POINTS,actor_id=user["id"])
    if not approved:
        with closing(sqlite3.connect(DATABASE_PATH)) as database:
            row = database.execute("SELECT qualified_at FROM referrals WHERE chat_id=? AND referee_id=?",
                                   (payload.chat_id,payload.referee_id)).fetchone()
        if row and row[0]:
            return {"approved": False, "already_confirmed": True, "message": "Already confirmed; no extra reward was paid."}
        raise HTTPException(409, "Requirements changed or the UTC streak reset. Refresh the referral review.")
    return {"approved": True, "already_confirmed": False,
            "message": f"Referral approved. {moderation.REFERRAL_REWARD_POINTS} coins paid to the inviter once."}

class AdministratorAction(GroupPayload):
    target_id: StrictInt
    action: str
    rights: dict[str, StrictBool] = Field(default_factory=dict)
    title: str = ''


async def require_admin_manager(payload):
    user = authenticated_user(payload.init_data)
    actor = await require_staff(payload.chat_id, user)
    if actor.status != ChatMemberStatus.OWNER and not is_developer(user['id']):
        raise HTTPException(403, 'Only the group owner or developer can manage administrators.')
    return user


class MemberActivityPayload(GroupPayload):
    target_id: StrictInt = Field(gt=0)
    kind: str = 'coins'
    before: str | None = Field(default=None, max_length=32)


@app.post('/api/staff/member-activity')
async def staff_member_activity(payload: MemberActivityPayload):
    await require_admin_manager(payload)
    from member_activity import history
    try:
        data = history(DATABASE_PATH, payload.chat_id, payload.target_id, payload.kind, payload.before)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_panel_supporters(telegram_bot, [data['member']])
        actors = [record for record in data['records'] if record.get('actor_user_id') and record['actor_user_id'] > 0]
        import asyncio
        semaphore = asyncio.Semaphore(4)
        async def actor_name(uid):
            async with semaphore:
                try:
                    member = await telegram_bot.get_chat_member(payload.chat_id, uid)
                    return uid, member.user
                except TelegramError:
                    return uid, None
        current_names = dict(await asyncio.gather(*(actor_name(uid) for uid in {record['actor_user_id'] for record in actors})))
        for record in actors:
            actor = current_names.get(record['actor_user_id'])
            if actor:
                record['actor_name'], record['actor_username'] = actor.full_name, actor.username
                record['source'] = (('@' + actor.username) if actor.username else actor.full_name) + f' · ID {actor.id}'
        await mark_panel_supporters(telegram_bot, actors, 'actor_user_id', 'actor_supporter')
        if payload.kind == 'referrals':
            await mark_panel_supporters(telegram_bot, data['records'], 'referee_id')
    return data


@app.post('/api/staff/administrators')
async def administrators(payload: GroupPayload):
    from administrator_tools import RIGHTS, rights_of, bot_authority
    user = await require_admin_manager(payload)
    async with Bot(BOT_TOKEN) as telegram_bot:
        enabled, own = await bot_authority(telegram_bot, payload.chat_id)
        admins = await telegram_bot.get_chat_administrators(payload.chat_id)
        entries = [{'user_id': entry.user.id, 'name': entry.user.full_name, 'username': entry.user.username,
                    'role': str(entry.status), 'title': getattr(entry, 'custom_title', '') or '', 'rights': rights_of(entry),
                    'editable': enabled and entry.status == ChatMemberStatus.ADMINISTRATOR and bool(getattr(entry, 'can_be_edited', False)) and entry.user.id != user['id'] and not is_developer(entry.user.id)} for entry in admins if not entry.user.is_bot]
        await mark_panel_supporters(telegram_bot, entries)
    return {'admins': entries, 'enabled': enabled, 'rights': [{'key': key, 'label': label, 'available': bool(getattr(own,key,False))} for key,label in RIGHTS.items()]}


@app.post('/api/staff/administrators/action')
async def administrator_action(payload: AdministratorAction):
    from administrator_tools import change_admin
    user = await require_admin_manager(payload)
    async with Bot(BOT_TOKEN) as telegram_bot:
        return await change_admin(telegram_bot, DATABASE_PATH, payload.chat_id, user['id'], payload.target_id, payload.action, payload.rights, payload.title)


class MediaControlAction(GroupPayload):
    kind: str
    blocked: StrictBool
    value: str = Field(default='', max_length=256)


class VisibilityAction(GroupPayload):
    scope: str
    command: str
    enabled: StrictBool


@app.post('/api/staff/media')
async def staff_media(payload: GroupPayload):
    import media_controls
    await require_admin_manager(payload)
    return {'categories': media_controls.categories(DATABASE_PATH,payload.chat_id), 'individual':media_controls.individual_rules(DATABASE_PATH,payload.chat_id)}


@app.post('/api/staff/media/action')
async def staff_media_action(payload: MediaControlAction):
    import bot as moderation
    import media_controls
    user = await require_admin_manager(payload)
    value = payload.value.strip()
    if not value:
        try:media_controls.set_category(DATABASE_PATH,payload.chat_id,payload.kind,payload.blocked,user['id'])
        except ValueError as error:raise HTTPException(400,str(error)) from error
    elif payload.kind in media_controls.SPECIFIC:
        if not payload.blocked:
            media_controls.unblock_individual(DATABASE_PATH,payload.chat_id,payload.kind,value)
        elif payload.kind == 'unicode_emoji':
            emoji = moderation.standalone_unicode_emoji(value)
            if not emoji:raise HTTPException(400,'Paste one ordinary emoji, for example 👍.')
            moderation.block_unicode_emoji(payload.chat_id,emoji,user['id'])
        elif payload.kind == 'custom_emoji':
            if not value.isdecimal() or len(value)>64:raise HTTPException(400,'Enter a numeric custom emoji ID.')
            async with Bot(BOT_TOKEN) as telegram_bot:
                try:stickers=await telegram_bot.get_custom_emoji_stickers([value])
                except TelegramError as error:raise HTTPException(400,'Telegram could not verify this custom emoji.') from error
            if not stickers:raise HTTPException(400,'Custom emoji not found.')
            moderation.block_custom_emoji(payload.chat_id,value,user['id'])
        else:
            if value.startswith('https://t.me/addstickers/'):value=value.rsplit('/',1)[-1]
            if not value or len(value)>128 or not all(char.isascii() and (char.isalnum() or char=='_') for char in value):raise HTTPException(400,'Enter a sticker pack name or its https://t.me/addstickers/ link.')
            async with Bot(BOT_TOKEN) as telegram_bot:
                try:pack=await telegram_bot.get_sticker_set(value)
                except TelegramError as error:raise HTTPException(400,'Telegram could not find this sticker pack.') from error
            moderation.block_sticker_pack(payload.chat_id,pack.name,user['id'])
    else:
        raise HTTPException(400,'Invalid media rule.')
    return {'message':'Media rule saved. Existing spam checks and other individual blocks remain active.'}


@app.post('/api/staff/visibility')
async def staff_visibility(payload: GroupPayload):
    import bot as moderation
    user=await require_admin_manager(payload)
    scopes=['group_member','group_admin']+(['global_member','global_admin'] if is_developer(user['id']) else [])
    return {'scopes':[{'key':scope,'label':moderation.VISIBILITY_SCOPES[scope],'commands':[{'name':command.command,'description':command.description,'enabled':moderation.command_visibility_enabled(None if scope.startswith('global_') else payload.chat_id,'admin' if scope.endswith('admin') else 'member',command.command)} for command in (moderation.ADMIN_MENU_COMMANDS if scope.endswith('admin') else moderation.MEMBER_MENU_COMMANDS)]} for scope in scopes]}


@app.post('/api/staff/visibility/action')
async def staff_visibility_action(payload: VisibilityAction):
    import bot as moderation
    user=await require_admin_manager(payload)
    if payload.scope.startswith('global_') and not is_developer(user['id']):raise HTTPException(403,'Only the developer can change visibility across all groups from this panel.')
    try:moderation.save_command_visibility(payload.scope,payload.chat_id,payload.command,payload.enabled,user['id'])
    except ValueError as error:raise HTTPException(400,str(error)) from error
    try:
        async with Bot(BOT_TOKEN) as telegram_bot:
            if payload.scope.startswith('global_'):await moderation.refresh_all_visibility_menus(telegram_bot)
            else:await moderation.sync_command_visibility_menus(telegram_bot,payload.chat_id)
    except TelegramError:
        return {'message':'Visibility saved. Telegram menu refresh failed; reopen the menu later or save again to retry.'}
    return {'message':'Command visibility saved. This changes menus, not permission to run the command.'}


@app.post('/api/staff/members')
async def staff_members(payload: GroupPayload):
    from contextlib import closing
    user = authenticated_user(payload.init_data)
    await require_staff(payload.chat_id, user)
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        database.row_factory = sqlite3.Row
        members = [dict(row) for row in database.execute(
            'SELECT user_id, display_name, username, points FROM member_stats WHERE chat_id=? ORDER BY lower(display_name), user_id', (payload.chat_id,))]
    return {'members': members}


@app.post("/api/staff/action")
async def staff_action(payload: StaffAction):
    import bot as moderation
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    from telegram import ChatPermissions
    user = authenticated_user(payload.init_data)
    actor = await require_staff(payload.chat_id, user)
    command = payload.command
    if command not in {"warn", "unwarn", "mute", "unmute", "ban", "unban", "setbal", "grant"}:
        raise HTTPException(400, "Use this command through Telegram with the required reply or controls.")
    if not is_developer(user["id"]) and actor.status != ChatMemberStatus.OWNER and (
        command in moderation.NON_DELEGATABLE_OWNER_COMMANDS or not admin_permission(
            payload.chat_id, user["id"], "command:" + command, command not in moderation.OWNER_CAPABILITIES)):
        raise HTTPException(403, "The owner has not permitted this command for you.")
    if payload.target_id <= 0:
        raise HTTPException(400, "Enter a valid member ID.")
    if is_developer(payload.target_id):
        raise HTTPException(403, 'The developer account is protected. No changes were made.')
    privileged = is_developer(user['id']) or actor.status == ChatMemberStatus.OWNER
    async with Bot(BOT_TOKEN) as telegram_bot:
        target = await telegram_bot.get_chat_member(payload.chat_id, payload.target_id)
        if target.user.is_bot:
            raise HTTPException(400, "Select a member, not a bot.")
        if command in {"warn", "unwarn", "mute", "unmute", "ban", "unban"} and target.status in ADMIN_STATUSES and not privileged:
            raise HTTPException(403, "Group staff cannot be warned, muted or banned.")
        if command in {'mute', 'ban', 'unmute'} and target.status in ADMIN_STATUSES:
            raise HTTPException(400, 'Telegram cannot restrict an active administrator or group owner. Remove administrator rights first; no rights were changed.')
        if command in {"warn", "mute", "ban", "grant", "setbal"} and target.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
            raise HTTPException(400, "This member is not currently in the group.")
        if command == "warn":
            if not 1 <= len(payload.reason.strip()) <= 500:
                raise HTTPException(400, "Enter a reason of 1–500 characters.")
            warning = moderation.create_warning(payload.chat_id, target.user.id, user["id"], payload.reason.strip())
            escalation = await moderation.apply_warning_escalation(payload.chat_id, target.user, moderation.active_warning_count(payload.chat_id, target.user.id), SimpleNamespace(bot=telegram_bot), warning_created=warning is not None)
            result = f"Warning recorded. Active warnings: {moderation.active_warning_count(payload.chat_id, target.user.id)}/3. {escalation}"
        elif command == "unwarn":
            moderation.clear_member_warnings(payload.chat_id, target.user.id)
            result = "Active warnings reset to zero. An existing mute retains its expiry."
        elif command == "mute":
            if not 1 <= payload.amount <= 43200:
                raise HTTPException(400, "Mute duration must be 1–43,200 minutes.")
            await telegram_bot.restrict_chat_member(payload.chat_id, target.user.id, ChatPermissions(can_send_messages=False), until_date=datetime.now(timezone.utc)+timedelta(minutes=payload.amount))
            result = f"Member muted for {payload.amount} minutes."
        elif command == "unmute":
            chat = await telegram_bot.get_chat(payload.chat_id)
            await telegram_bot.restrict_chat_member(payload.chat_id, target.user.id, chat.permissions or ChatPermissions.all_permissions())
            result = "Member unmuted."
        elif command == "ban":
            await telegram_bot.ban_chat_member(payload.chat_id, target.user.id, revoke_messages=True)
            moderation.remember_banned_member(payload.chat_id, target.user)
            result = "Member permanently banned until unban."
        elif command == "unban":
            await telegram_bot.unban_chat_member(payload.chat_id, target.user.id, only_if_banned=True)
            result = "Member unbanned. They can rejoin the group."
        elif command == "setbal":
            if not 0 <= payload.amount <= 2**63-1:
                raise HTTPException(400, "Enter a non-negative whole coin amount.")
            moderation.set_member_coin_balance(payload.chat_id, target.user.id, payload.amount, target.user.full_name, target.user.username, actor_id=user['id'])
            result = "Member balance assigned privately."
        else:
            if target.status in ADMIN_STATUSES and not privileged and not admin_permission(payload.chat_id, target.user.id, "benefit:grants"):
                raise HTTPException(403, "This staff member cannot receive granted coins.")
            try:
                transfer_points(payload.chat_id, target.user.id, target.user.full_name, target.user.username, payload.amount, user["id"])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            result = "Coins granted."
    return {"message": result}


async def explain_referral_eligibility(telegram_bot, chat_id, records):
    """Showing progress never grants or modifies a reward."""
    eligibility = {}
    for record in records:
        if record.get("qualified_at"):
            continue
        uid = record["referrer_id"]
        if uid not in eligibility:
            try:
                member = await telegram_bot.get_chat_member(chat_id, uid)
                if member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
                    problem = "Inviter is no longer in the group."
                elif getattr(member.user, "is_bot", False):
                    problem = "Bot accounts cannot receive referral rewards."
                elif member.status in ADMIN_STATUSES and not admin_permission(chat_id, uid, "benefit:referrals"):
                    problem = "Referral benefits are not enabled for the inviter's staff account."
                elif subscriptions.group_plan(chat_id) == "hobby":
                    problem = "Referral rewards are not enabled for this group's plan."
                else:
                    problem = ""
                eligibility[uid] = problem
            except TelegramError:
                eligibility[uid] = "Inviter eligibility could not be verified; confirmation must wait."
        if eligibility[uid]:
            p = record["progress"]
            p["reason"] = eligibility[uid] + " " + ("Activity requirements are met." if p["activity_met"] else p["reason"])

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
    if not isinstance(user, dict) or type(user.get("id")) is not int or not 0 < user["id"]:
        raise HTTPException(status_code=401, detail="Invalid Telegram user.")
    if not -60 <= time.time() - auth_date <= 86_400:
        raise HTTPException(status_code=401, detail="Telegram session expired. Reopen the Mini App.")
    return user


def registered_groups() -> list[int]:
    if not DATABASE_PATH.exists():
        return []
    with sqlite3.connect(DATABASE_PATH) as database:
        rows = database.execute("SELECT chat_id FROM group_settings").fetchall()
    approved = {int(value.strip()) for value in os.getenv("APPROVED_GROUP_IDS", "").split(",") if value.strip()}
    return [row[0] for row in rows if row[0] in approved or row[0] in subscriptions.active_groups()]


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
    if not is_developer(user["id"]) and member.status == ChatMemberStatus.ADMINISTRATOR and not admin_permission(chat_id, user["id"], "command:app", True):
        raise HTTPException(status_code=403, detail="The owner has disabled mini app access for you.")
    if member.status == ChatMemberStatus.RESTRICTED and not member.is_member:
        raise HTTPException(status_code=403, detail="You are not a member of this group.")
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
    boards = {
        "points": all_leaderboards(chat_id, limit=10, excluded_ids=excluded)["points"],
        "today": chatter_period_leaderboard(chat_id, "today", 10, excluded),
        "month": chatter_period_leaderboard(chat_id, "month", 10, excluded),
        "streak": claim_streak_leaderboard(chat_id, 10, excluded),
    }
    periods = member_message_periods(chat_id, user["id"])
    streak = member_claim_streak(chat_id, user["id"], excluded)
    streak["streak_days"] = streak["current_streak"]
    for entry in boards["streak"]:
        entry["streak_days"] = entry["current_streak"]
    with sqlite3.connect(DATABASE_PATH) as database:
        database.row_factory = sqlite3.Row
        claims = database.execute("SELECT COUNT(*) FROM daily_claims WHERE chat_id=? AND user_id=?", (chat_id, user["id"])).fetchone()[0]
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        invites = [dict(row) for row in database.execute("SELECT r.*, s.display_name, s.username FROM referrals r LEFT JOIN member_stats s ON s.chat_id=r.chat_id AND s.user_id=r.referee_id WHERE r.chat_id=? AND r.referrer_id=? ORDER BY r.created_at DESC", (chat_id, user["id"]))] if "referrals" in tables else []
        link = database.execute("SELECT invite_link FROM referral_invite_links WHERE chat_id=? AND owner_id=?", (chat_id, user["id"])).fetchone() if "referral_invite_links" in tables else None
        for invite in invites:
            invite["claims"] = database.execute("SELECT COUNT(*) FROM daily_claims WHERE chat_id=? AND user_id=? AND claimed_on>=date(?, 'unixepoch')", (chat_id, invite["referee_id"], invite["created_at"])).fetchone()[0]
            invite["messages"] = database.execute("SELECT COALESCE(SUM(message_count),0) FROM member_message_days WHERE chat_id=? AND user_id=? AND activity_date>=date(?, 'unixepoch')", (chat_id, invite["referee_id"], invite["created_at"])).fetchone()[0]
            invite['progress'] = referral_progress(database, chat_id, invite)
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_ranking_supporters(telegram_bot, [entry for entries in boards.values() for entry in entries])
        profile_supporter = await verified_supporter(telegram_bot, user['id'], display_name(user))
        await explain_referral_eligibility(telegram_bot, chat_id, invites)
        await mark_panel_supporters(telegram_bot, invites, 'referee_id')
    return {
        "group": {"id": chat_id, "title": title},
        "is_admin": member.status in ADMIN_STATUSES,
        "is_owner": member.status == ChatMemberStatus.OWNER,
        "is_developer": is_developer(user["id"]),
        "plan": subscriptions.group_plan(chat_id),
        "plan_features": {name: subscriptions.feature(chat_id,name) for name in peer_deals.FEATURES},
        "is_subscription_owner": peer_deals.is_owner(user['id']),
        "subscriptions_available": subscription_launch.available(),
        "can_grant": member.status == ChatMemberStatus.OWNER or (
            member.status == ChatMemberStatus.ADMINISTRATOR and admin_permission(chat_id, user["id"], "command:grant")),
        "can_claim": (member.status not in ADMIN_STATUSES or admin_permission(chat_id, user["id"], "benefit:claims")) and (
            member.status != ChatMemberStatus.ADMINISTRATOR or admin_permission(chat_id, user["id"], "command:claim", True)),
        "me": member_summary(chat_id, user["id"]),
        "profile": {"name": display_name(user), "username": user.get("username"), "supporter": profile_supporter, "photo_url": user.get("photo_url"), "id": user["id"]},
        "activity": {**periods, **streak, "total_claims": claims},
        "referrals": {"link": link[0] if link else None, "members": invites},
        "positions": {"points": member_rank(chat_id, user["id"], "points", excluded), "today": chatter_period_rank(chat_id, user["id"], "today", excluded), "month": chatter_period_rank(chat_id, user["id"], "month", excluded), "streak": streak.get("rank")},
        "cashout_methods": list(CASHOUT_METHODS),
        "leaderboards": boards,
        "daily_reward": DAILY_REWARD_POINTS,
    }


@app.post("/api/referral")
async def referral(payload: GroupPayload):
    user = authenticated_user(payload.init_data)
    member = await require_group_member(payload.chat_id, user)
    if member.status in ADMIN_STATUSES and not admin_permission(payload.chat_id, user["id"], "benefit:referrals"):
        raise HTTPException(403, "Referral benefits are disabled for your account.")
    with sqlite3.connect(DATABASE_PATH) as database:
        existing = database.execute("SELECT invite_link FROM referral_invite_links WHERE chat_id=? AND owner_id=?", (payload.chat_id, user["id"])).fetchone()
    if existing:
        return {"link": existing[0]}
    async with Bot(BOT_TOKEN) as bot:
        invite = await bot.create_chat_invite_link(payload.chat_id, name=f"ref-{user['id']}")
    with sqlite3.connect(DATABASE_PATH) as database:
        database.execute("INSERT OR IGNORE INTO referral_invite_links(chat_id,owner_id,owner_name,invite_link,created_at) VALUES(?,?,?,?,?)", (payload.chat_id, user["id"], display_name(user), invite.invite_link, int(time.time())))
        link = database.execute("SELECT invite_link FROM referral_invite_links WHERE chat_id=? AND owner_id=?", (payload.chat_id, user["id"])).fetchone()[0]
    return {"link": link}


@app.post("/api/cashout")
async def cashout(payload: CashoutPayload):
    user = authenticated_user(payload.init_data)
    member = await require_group_member(payload.chat_id, user)
    if member.status in ADMIN_STATUSES and not admin_permission(payload.chat_id, user["id"], "benefit:cashout"):
        raise HTTPException(403, "Cashout benefits are disabled for your account.")
    if member.status == ChatMemberStatus.ADMINISTRATOR and not admin_permission(payload.chat_id, user["id"], "command:cashout", True):
        raise HTTPException(403, "Cashout access is disabled for your account.")
    async with Bot(BOT_TOKEN) as bot:
        admins = await bot.get_chat_administrators(payload.chat_id)
        owner = next((entry.user for entry in admins if entry.status == ChatMemberStatus.OWNER), None)
        if owner is None:
            raise HTTPException(503, "The group owner could not be verified.")
        try:
            request = reserve_cashout(DATABASE_PATH, payload.chat_id, user["id"], display_name(user), user.get("username"), payload.coins, payload.method, payload.address, payload.confirmation_token)
        except CashoutError as error:
            raise HTTPException(400, str(error)) from error
        if not request["notified_at"] and request["status"] == "pending":
            flow = CashoutFlow(DATABASE_PATH, None, None, None, None, None, {})
            try:
                await bot.send_message(owner.id, await flow.verified_summary(bot, request), reply_markup=flow.review_buttons(request))
                request = mark_cashout_notified(DATABASE_PATH, request["id"], owner.id)
            except TelegramError as error:
                release_undelivered_cashout(DATABASE_PATH, request["id"])
                raise HTTPException(503, "The owner could not receive the request. Reserved coins were returned. Ask the owner to start the bot privately.") from error
    return {"id": request["id"], "status": request["status"], "coins": request["coins"], "usd_cents": request["usd_cents"]}


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "dashboard.html")


@app.get('/plans', include_in_schema=False)
async def plans_page():
    return FileResponse(STATIC_DIR / ('plans.html' if subscription_launch.available() else 'plans-unavailable.html'))


class PlanPurchase(AuthPayload):
    plan: str
    months: StrictInt


class PlanGroup(AuthPayload):
    chat_id: StrictInt
    trial: bool = False


class ReminderChoice(AuthPayload):
    enabled: bool


def require_subscription_launch():
    if not subscription_launch.available():
        raise HTTPException(503, subscription_launch.UNAVAILABLE)


@app.post('/api/plans')
async def plans_status(payload: AuthPayload):
    user = authenticated_user(payload.init_data)
    if not subscription_launch.available():
        return {'available':False,'message':subscription_launch.UNAVAILABLE,'plans':{},'account':None,'peer_owner':peer_deals.is_owner(user['id'])}
    subscriptions.reminders(user['id'], subscriptions.status(user['id'])['reminders'])
    return {'available':True,'plans': subscriptions.PLANS, 'account': subscriptions.status(user['id']), 'peer_owner': peer_deals.is_owner(user['id'])}


class PeerRequest(AuthPayload):
    chat_id: StrictInt
    days: StrictInt
    notes: str = ''


class PeerOffer(AuthPayload):
    deal_id: str
    plan: str
    days: StrictInt
    group_limit: StrictInt
    features: list[str]
    amount: StrictInt
    complimentary: bool = False


class PeerInvoice(AuthPayload):
    deal_id: str


async def verify_deal_group(chat_id,user_id):
    if chat_id >= 0:
        raise HTTPException(400,'Enter a negative group ID.')
    try:
        async with Bot(BOT_TOKEN) as telegram:
            member=await telegram.get_chat_member(chat_id,user_id)
            bot_user=await telegram.get_me()
            own=await telegram.get_chat_member(chat_id,bot_user.id)
    except TelegramError:
        raise HTTPException(400,'Add the bot to the group as an administrator first, then retry.')
    if member.status!=ChatMemberStatus.OWNER or own.status!=ChatMemberStatus.ADMINISTRATOR:
        raise HTTPException(403,'The subscriber must be the group owner and the bot must be a group administrator.')


@app.post('/api/plans/p2p')
async def peer_list(payload: AuthPayload):
    require_subscription_launch()
    user=authenticated_user(payload.init_data)
    deals = peer_deals.list_deals(user['id'])
    async with Bot(BOT_TOKEN) as telegram_bot:
        await mark_panel_supporters(telegram_bot, deals)
    return {'owner':peer_deals.is_owner(user['id']),'deals':deals,'features':peer_deals.FEATURES}


@app.post('/api/plans/p2p/request')
async def peer_request(payload: PeerRequest):
    require_subscription_launch()
    user=authenticated_user(payload.init_data)
    await verify_deal_group(payload.chat_id,user['id'])
    try: result=peer_deals.request(user,payload.chat_id,payload.days,payload.notes.strip())
    except ValueError as error: raise HTTPException(400,str(error))
    result['notified']=False
    try:
        async with Bot(BOT_TOKEN) as telegram:
            await telegram.send_message(peer_deals.OWNER_ID,'🤝 NEW CUSTOM DEAL REQUEST\n\n'+result['message']+'\n\nOpen /plans → Owner · Peer-to-Peer to quote or grant access.')
        result['notified']=True
    except TelegramError:
        pass
    return result


@app.post('/api/plans/p2p/offer')
async def peer_offer(payload: PeerOffer):
    require_subscription_launch()
    user=authenticated_user(payload.init_data)
    if not peer_deals.is_owner(user['id']): raise HTTPException(403,'Only the bot owner can quote or grant custom deals.')
    try: deal=peer_deals.get(payload.deal_id)
    except ValueError as error: raise HTTPException(400,str(error))
    await verify_deal_group(deal['chat_id'],deal['user_id'])
    try: result=peer_deals.offer(user['id'],payload.deal_id,payload.plan,payload.days,payload.group_limit,payload.features,payload.amount,payload.complimentary)
    except ValueError as error: raise HTTPException(400,str(error))
    notified=False
    try:
        async with Bot(BOT_TOKEN) as telegram:
            status='Complimentary access granted' if payload.complimentary else 'Your negotiated Stars quote is ready'
            await telegram.send_message(deal['user_id'],f'🤝 {status}\n\nReference: {deal["id"]}\nTier: {payload.plan.title()}\nDuration added: {payload.days} days\nGroup limit: {payload.group_limit}\nPrice: ⭐ {payload.amount:,}\n\nOpen /plans → Peer-to-Peer to review the exact features and terms. Paid quotes activate only after successful payment.')
        notified=True
    except TelegramError:
        pass
    return {'deal':result,'notified':notified}


@app.post('/api/plans/p2p/invoice')
async def peer_invoice(payload: PeerInvoice):
    require_subscription_launch()
    user=authenticated_user(payload.init_data)
    try: deal=peer_deals.invoice(payload.deal_id,user['id'])
    except ValueError as error: raise HTTPException(400,str(error))
    await verify_deal_group(deal['chat_id'],user['id'])
    async with Bot(BOT_TOKEN) as telegram:
        url=await telegram.create_invoice_link(title=f'GC Custom · {deal["days"]} days',description=f'{deal["plan"].title()} custom access. {deal["group_limit"]} group(s). Ref: {deal["id"]}. Review feature bundles in Peer-to-Peer before paying. Prepaid, no automatic renewal.',payload=deal['payload'],provider_token='',currency='XTR',prices=[LabeledPrice('Negotiated access',deal['amount'])])
    return {'url':url}


@app.post('/api/plans/p2p/cancel')
async def peer_cancel(payload: PeerInvoice):
    require_subscription_launch()
    user=authenticated_user(payload.init_data)
    try: result=peer_deals.cancel(user['id'],payload.deal_id)
    except PermissionError as error: raise HTTPException(403,str(error))
    except ValueError as error: raise HTTPException(400,str(error))
    deal=result['deal']
    recipient=deal['user_id'] if peer_deals.is_owner(user['id']) else peer_deals.OWNER_ID
    if result['changed'] and recipient!=user['id']:
        try:
            async with Bot(BOT_TOKEN) as telegram:
                await telegram.send_message(recipient,f'🤝 CUSTOM REQUEST CANCELLED\n\nReference: {deal["id"]}\nGroup: {deal["chat_id"]}\nCancelled by: {"bot owner" if peer_deals.is_owner(user["id"]) else "subscriber"}\n\nThis unpaid request is closed. Its payment link is no longer valid. Existing subscriptions remain unchanged.')
        except TelegramError:
            pass
    return result


@app.post('/api/plans/invoice')
async def plans_invoice(payload: PlanPurchase):
    require_subscription_launch()
    user = authenticated_user(payload.init_data)
    try:
        order, amount = subscriptions.create_order(user['id'], payload.plan, payload.months)
    except ValueError as error:
        raise HTTPException(400, str(error))
    async with Bot(BOT_TOKEN) as bot:
        url = await bot.create_invoice_link(title=f'GC {payload.plan.title()} · {payload.months} month(s)', description='Prepaid group bot access. Each month is 30 days. No automatic renewal. Group limits apply. Cashouts are funded by your group, not by this purchase.', payload=order, provider_token='', currency='XTR', prices=[LabeledPrice('Group bot access', amount)])
    return {'url': url}


@app.post('/api/plans/group')
async def plans_group(payload: PlanGroup):
    require_subscription_launch()
    user = authenticated_user(payload.init_data)
    if payload.chat_id >= 0:
        raise HTTPException(400, 'Enter a Telegram group ID, not a user ID.')
    async with Bot(BOT_TOKEN) as bot:
        member = await bot.get_chat_member(payload.chat_id, user['id'])
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(payload.chat_id, me.id)
    if member.status != ChatMemberStatus.OWNER:
        raise HTTPException(403, 'Only the Telegram group owner can attach a group.')
    if bot_member.status != ChatMemberStatus.ADMINISTRATOR:
        raise HTTPException(400, 'Add the bot as an administrator with the permissions needed for moderation first.')
    try:
        subscriptions.attach(user['id'], payload.chat_id, payload.trial)
    except ValueError as error:
        raise HTTPException(400, str(error))
    return subscriptions.status(user['id'])


@app.post('/api/plans/reminders')
async def plans_reminders(payload: ReminderChoice):
    require_subscription_launch()
    user = authenticated_user(payload.init_data)
    subscriptions.reminders(user['id'], payload.enabled)
    return {'enabled': payload.enabled}


@app.post('/api/plans/disconnect')
async def plans_disconnect(payload: PlanGroup):
    require_subscription_launch()
    user = authenticated_user(payload.init_data)
    subscriptions.detach(user['id'], payload.chat_id)
    return subscriptions.status(user['id'])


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
    return {"claimed": claimed, "points": member_summary(payload.chat_id, user["id"])["points"], "reward": daily_reward_amount(payload.chat_id, user["id"])}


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


# Separate tables and endpoints: demo games cannot modify spendable group coins.
from prediction_games import install as install_prediction_games
async def require_game_reserve_owner(chat_id,user):
    actor=await require_staff(chat_id,user)
    if actor.status!=ChatMemberStatus.OWNER and not is_developer(user["id"]):
        raise HTTPException(403,"Only the group owner or developer can manage the coin reserve.")

install_prediction_games(app, DATABASE_PATH, authenticated_user, require_group_member, require_staff,wallet_mode="coins",reserve_guard=require_game_reserve_owner)
from custom_prediction_events import install as install_custom_prediction_events
install_custom_prediction_events(app,DATABASE_PATH,authenticated_user,require_group_member,require_staff,wallet_mode="coins")
