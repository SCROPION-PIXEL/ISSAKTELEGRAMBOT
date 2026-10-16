"""Telegram group-moderation bot. See README.md for setup."""

import asyncio
import logging
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from ai import ask as ask_ai
from ai import clear_group_memory
from ai import is_configured as ai_is_configured
from ai import remember_message, review_member_report, review_message, summarize
from cards import chat_race_update_card, balance_card, command_panel_avatar, chatters_comparison_card, details_card, leaderboard_card, leadership_card, podium_card, profile_card, streak_card, top_chatters_card
from panel_avatars import member_avatars
import media_controls
import group_restrictions
from developer_access import is_developer, developer_id
from member_info import member_info, record_join
from blocked_terms import add_term, match_term, first_notice
import subscriptions
import subscription_launch
import peer_deals
from currency import CurrencyBot
from supporters import verified_supporter, mark_ranking_supporters, supporter_verification
from economy import pending_referrer, qualify_referral_record, daily_reward_amount, ranking_exclusion_sql
from group_reset import PendingCashoutsError, reset_group_records
from cashout_flow import CashoutFlow
from cashout_store import initialize_cashouts
from economy import (
    DAILY_REWARD_POINTS,
    claim_daily,
    claim_streak_leaderboard,
    chatter_period_leaderboard,
    chatter_period_rank,
    create_duel,
    decline_duel,
    gamble as play_gamble,
    initialise_economy,
    leaderboard,
    member_rank,
    member_claim_streak,
    member_message_periods,
    member_summary,
    play_jackpot,
    record_participation,
    resolve_duel,
    transfer_points,
)
from telegram import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChatMember,
    BotCommandScopeChat,
    BotCommandScopeChatAdministrators,
    BotCommandScopeDefault,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MessageEntity,
    MenuButtonWebApp,
    Update,
    WebAppInfo,
)
from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    ChatMemberHandler,
    ChatJoinRequestHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters,
)

DATA_DIR = Path(os.getenv("BOT_DATA_DIR", "data"))
DB_PATH = DATA_DIR / "moderator.db"
GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}
ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER}
DEFAULT_GROUP_RULES = (
    "RULES OF BAN COMMAND CHAT\n\n"
    "• Be kind to others.\n"
    "• No alts allowed. If spotted, a direct /ban is applied without negotiations.\n"
    "• English only — no other languages.\n"
    "• No abuse of Telegram's Terms and Conditions.\n"
    "• No begging.\n"
    "• No advertisements or NSFW content. Contact @voryvzakonye for ads."
)
AUTO_WARNING_THRESHOLD = 3
REPORT_SPAM_CONTEXT_MESSAGES = 15
REPORT_REVIEW_TIMEOUT_SECONDS = 30
MEMBER_MESSAGE_HISTORY_LIMIT = REPORT_SPAM_CONTEXT_MESSAGES + 1
DEFAULT_AUTO_MUTE_MINUTES = 24 * 60
WELCOME_BONUS_POINTS = 100
REFERRAL_REWARD_POINTS = 100
REJOIN_INVITE_VALIDITY_HOURS = 24
BANNED_DASHBOARD_PAGE_SIZE = 8
DEFAULT_BLOCKED_WORDS = (
    # Profanity
    "fuck",
    "shit",
    "bullshit",
    "bitch",
    "asshole",
    "bastard",
    "motherfucker",
    "cunt",
    "dickhead",
    "prick",
    # Sexual solicitation and spam
    "send nudes",
    "nude pics",
    "sex chat",
    "sexting",
    "porn links",
    "sexual services",
    "escort services",
    "meet for sex",
    # Scam and credential requests
    "guaranteed profit",
    "guaranteed returns",
    "risk-free investment",
    "double your money",
    "send crypto to claim",
    "pay to unlock your prize",
    "share your otp",
    "send your verification code",
    "send your password",
    "share your seed phrase",
    "send your private key",
    "wallet validation required",
    # Unwanted promotions
    "dm me to earn",
    "earn money fast",
    "free crypto",
    "crypto giveaway",
    "click to claim your prize",
    "join my earning group",
    "investment opportunity",
    "referral bonus",
    "buy followers",
    "buy subscribers",
)
FLOOD_WINDOW_SECONDS = 10
FLOOD_MESSAGE_LIMIT = 6
LOW_VALUE_SPAM_WINDOW_SECONDS = 10
LOW_VALUE_SPAM_LIMIT = 3
LOW_VALUE_SPAM_WARNING_COOLDOWN_SECONDS = 10
TEXT_SPAM_WINDOW_SECONDS = 120
TEXT_SPAM_MESSAGE_LIMIT = 3
SHORT_TEXT_SPAM_MESSAGE_LIMIT = 5
TEXT_SPAM_MUTE_MINUTES = 100
TEXT_SPAM_NONE = 0
TEXT_SPAM_SHORT_GIBBERISH = 1
TEXT_SPAM_OBVIOUS = 2
RESTRICTED_SHARE_DELETE_DELAY_SECONDS = 0.3
RAID_WINDOW_SECONDS = 60
RAID_JOIN_LIMIT = 8
URL_PATTERN = re.compile(
    r"(?i)(?<![\w@])(?:(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>{}\[\]()]+|(?:[a-z0-9-]+\.)+[a-z]{2,24}(?::\d{1,5})?(?:/[^\s<>{}\[\]()]+)?)"
)
WALLET_ADDRESS_PATTERNS = (
    re.compile(r"(?i)(?<![A-Za-z0-9])0x[a-f0-9]{40}(?![A-Za-z0-9])"),
    re.compile(r"(?i)(?<![A-Za-z0-9])(?:bc1|ltc1)[ac-hj-np-z02-9]{11,71}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])[13][a-km-zA-HJ-NP-Z1-9]{25,34}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])r[1-9A-HJ-NP-Za-km-z]{24,34}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])(?:EQ|UQ)[A-Za-z0-9_-]{46}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])"),
)
TEXT_SPAM_REPEATED_CHARACTER_PATTERN = re.compile(r"(?iu)([^\W\d_])\1{6,}")
COMMON_SHORT_CHAT_WORDS = frozenset(
    {
        "a", "i", "k", "kk", "ok", "okay", "lol", "lmao", "lmfao", "rofl", "haha",
        "hahaha", "hehe", "hmm", "hmmm", "hi", "hey", "yo", "yes", "yeah", "yep",
        "yup", "no", "nah", "nope", "sure", "fine", "bro", "bruh", "sis", "gm", "gn", "gg", "wp", "ty",
        "thx", "thanks", "np", "pls", "plz", "dm", "idk", "imo", "imho", "omg",
        "wtf", "wdym", "fr", "irl", "afk", "brb", "omw", "wb", "tbh", "smh", "ngl", "ikr", "rn",
        "bc", "btw", "tho", "hm", "uh", "uhh", "wow", "wait", "help", "done", "same", "true", "real", "btc", "eth", "usdt", "sol", "xrp", "ada", "bnb", "rsi",
        "roi", "ath", "atl", "tp", "sl", "pnl", "buy", "sell", "hold", "long", "short",
        "up", "down", "win", "loss", "lose", "good", "bad", "nice", "cool",
    }
)
message_windows: dict[tuple[int, int], deque[float]] = defaultdict(deque)
low_value_spam_windows: dict[tuple[int, int], deque[float]] = defaultdict(deque)
low_value_spam_warnings: dict[tuple[int, int], float] = {}
text_spam_windows: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)
join_windows: dict[int, deque[float]] = defaultdict(deque)
flood_notices: dict[tuple[int, int], float] = {}
minute_spam_windows: dict[tuple[int, int], deque[float]] = defaultdict(deque)
minute_spam_notices: dict[tuple[int, int], float] = {}
raid_notices: dict[int, float] = {}
unapproved_group_logs: set[int] = set()
unapproved_group_notices: dict[int, float] = {}
UNAPPROVED_NOTICE_COOLDOWN_SECONDS = 6 * 60 * 60
PURGE_BATCH_SIZE = 100
active_purges: set[int] = set()
owner_command_menu_cache: dict[int, int] = {}
record_reset_epochs: dict[int, int] = defaultdict(int)
pending_group_resets: dict[str, dict] = {}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)


def load_environment_file(path: Path = Path(".env")) -> None:
    """Load simple KEY=VALUE entries without adding another dependency."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def approved_group_ids() -> set[int]:
    """Read the explicit group allowlist from the bot's private environment."""
    values: set[int] = set()
    for item in os.getenv("APPROVED_GROUP_IDS", "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            values.add(int(item))
        except ValueError:
            logger.warning("Ignoring an invalid APPROVED_GROUP_IDS value: %r", item)
    return values


def is_approved_group(chat_id: int) -> bool:
    """Deny groups by default; only exact immutable Telegram chat IDs are trusted."""
    return chat_id in approved_group_ids() or subscriptions.group_plan(chat_id) is not None


def owner_contact() -> str | None:
    """Return a safe public @username for unapproved-group access requests."""
    contact = os.getenv("BOT_OWNER_CONTACT", "").strip()
    return contact if re.fullmatch(r"@[A-Za-z0-9_]{5,32}", contact) else None


def auto_mute_minutes() -> int:
    """The group policy is a fixed 24-hour mute on the third active warning."""
    return DEFAULT_AUTO_MUTE_MINUTES


def log_unapproved_group(chat) -> None:
    """Log a pending group ID once without replying or storing group activity."""
    if chat.id in unapproved_group_logs:
        return
    unapproved_group_logs.add(chat.id)
    logger.warning(
        "Ignored unapproved group: id=%s title=%r. Add this exact ID to APPROVED_GROUP_IDS to approve it.",
        chat.id,
        chat.title,
    )


async def send_unapproved_group_notice(chat, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Give one controlled access contact notice without enabling the bot in that group."""
    if not subscription_launch.available():
        return
    now = time.monotonic()
    if now - unapproved_group_notices.get(chat.id, 0) < UNAPPROVED_NOTICE_COOLDOWN_SECONDS:
        return
    message = ('This group needs an active plan. The group owner can start a one-hour trial or choose Hobby, Plus or Pro.\n\n'
               f'Group ID: {chat.id}\nOpen Plans privately, then attach this group. Cashout rewards are funded by your group owner.')
    username = context.bot.username
    markup = InlineKeyboardMarkup([[InlineKeyboardButton('Choose a plan / Free trial', url=f'https://t.me/{username}?start=plans')]])
    try:
        await context.bot.send_message(chat.id, message, reply_markup=markup)
        unapproved_group_notices[chat.id] = now
    except TelegramError:
        logger.warning("Could not post an unapproved-group access notice in chat %s", chat.id)


def initialise_database() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS group_settings (
                chat_id INTEGER PRIMARY KEY,
                filter_enabled INTEGER NOT NULL DEFAULT 1,
                ai_enabled INTEGER NOT NULL DEFAULT 0,
                rules TEXT NOT NULL DEFAULT '',
                antiflood_enabled INTEGER NOT NULL DEFAULT 0,
                antiraid_enabled INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS admin_permissions (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                capability TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                updated_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY(chat_id, user_id, capability)
            );
            CREATE TABLE IF NOT EXISTS command_visibility (
                scope TEXT NOT NULL,
                chat_id INTEGER NOT NULL,
                command TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                updated_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY(scope, chat_id, command)
            );
            CREATE TABLE IF NOT EXISTS blocked_words (
                chat_id INTEGER NOT NULL,
                word TEXT NOT NULL,
                PRIMARY KEY (chat_id, word)
            );
            CREATE TABLE IF NOT EXISTS blocked_sticker_packs (
                chat_id INTEGER NOT NULL,
                set_name TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, set_name)
            );
            CREATE TABLE IF NOT EXISTS blocked_custom_emojis (
                chat_id INTEGER NOT NULL,
                custom_emoji_id TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, custom_emoji_id)
            );
            CREATE TABLE IF NOT EXISTS blocked_unicode_emojis (
                chat_id INTEGER NOT NULL,
                emoji TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, emoji)
            );
            CREATE TABLE IF NOT EXISTS ai_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                categories TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                UNIQUE(chat_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS member_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                reporter_id INTEGER NOT NULL,
                reporter_name TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                target_name TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                UNIQUE(chat_id, message_id, reporter_id)
            );
            CREATE TABLE IF NOT EXISTS member_message_history (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );
            CREATE INDEX IF NOT EXISTS idx_member_message_history_member
            ON member_message_history(chat_id, user_id, message_id DESC);
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                admin_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
            );
            CREATE INDEX IF NOT EXISTS idx_warnings_daily_member
            ON warnings(chat_id, user_id, status, created_at);
            CREATE TABLE IF NOT EXISTS report_warnings (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                warning_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS referrals (
                chat_id INTEGER NOT NULL,
                referrer_id INTEGER NOT NULL,
                referrer_name TEXT NOT NULL,
                referee_id INTEGER NOT NULL,
                referee_name TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                qualified_at INTEGER,
                PRIMARY KEY (chat_id, referee_id)
            );
            CREATE TABLE IF NOT EXISTS banned_member_directory (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                username TEXT,
                display_name TEXT NOT NULL,
                banned_at INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_banned_member_directory_username
            ON banned_member_directory(chat_id, username);
            CREATE TABLE IF NOT EXISTS silent_rejoins (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                invite_link TEXT,
                expires_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS approved_shared_values (
                chat_id INTEGER NOT NULL,
                value_kind TEXT NOT NULL,
                value TEXT NOT NULL,
                approved_by INTEGER NOT NULL,
                approved_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, value_kind, value)
            );
            CREATE TABLE IF NOT EXISTS restricted_share_notices (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                reminded_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS welcome_bonuses (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                awarded_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS referral_invite_links (
                chat_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                owner_name TEXT NOT NULL,
                invite_link TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, owner_id),
                UNIQUE (chat_id, invite_link)
            );
            CREATE TABLE IF NOT EXISTS bug_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                reporter_id INTEGER NOT NULL,
                reporter_name TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
            );
            CREATE TABLE IF NOT EXISTS tracked_group_messages (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                received_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );
            CREATE INDEX IF NOT EXISTS idx_tracked_group_messages_purge
            ON tracked_group_messages(chat_id, message_id);
            CREATE TABLE IF NOT EXISTS owner_command_scopes (
                chat_id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                configured_at INTEGER NOT NULL
            );
            """
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(group_settings)")}
        if "ai_enabled" not in columns:
            connection.execute(
                "ALTER TABLE group_settings ADD COLUMN ai_enabled INTEGER NOT NULL DEFAULT 0"
            )
        if "rules" not in columns:
            connection.execute("ALTER TABLE group_settings ADD COLUMN rules TEXT NOT NULL DEFAULT ''")
        if "antiflood_enabled" not in columns:
            connection.execute(
                "ALTER TABLE group_settings ADD COLUMN antiflood_enabled INTEGER NOT NULL DEFAULT 0"
            )
        connection.execute("CREATE TABLE IF NOT EXISTS service_messages(chat_id INTEGER, message_id INTEGER, sent_at INTEGER, PRIMARY KEY(chat_id,message_id))")
        if "cleanservice_enabled" not in columns:
            connection.execute("ALTER TABLE group_settings ADD COLUMN cleanservice_enabled INTEGER NOT NULL DEFAULT 0")
        if "antiraid_enabled" not in columns:
            connection.execute(
                "ALTER TABLE group_settings ADD COLUMN antiraid_enabled INTEGER NOT NULL DEFAULT 0"
            )
        banned_directory_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(banned_member_directory)")
        }
        if "is_active" not in banned_directory_columns:
            connection.execute(
                "ALTER TABLE banned_member_directory ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
            )
        silent_rejoin_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(silent_rejoins)")
        }
        if "invite_link" not in silent_rejoin_columns:
            connection.execute("ALTER TABLE silent_rejoins ADD COLUMN invite_link TEXT")
        # The configured automatic policy is active for existing groups as well as new ones.
        connection.execute("UPDATE group_settings SET filter_enabled = 1")
    initialise_economy()


@contextmanager
def database():
    connection = sqlite3.connect(DB_PATH)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def ensure_group(chat_id: int) -> None:
    with database() as connection:
        connection.execute("INSERT OR IGNORE INTO group_settings(chat_id) VALUES (?)", (chat_id,))
        connection.executemany(
            "INSERT OR IGNORE INTO blocked_words(chat_id, word) VALUES (?, ?)",
            [(chat_id, word) for word in DEFAULT_BLOCKED_WORDS],
        )


def filter_enabled(chat_id: int) -> bool:
    ensure_group(chat_id)
    with database() as connection:
        row = connection.execute(
            "SELECT filter_enabled FROM group_settings WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return bool(row[0])


def save_filter_state(chat_id: int, enabled: bool) -> None:
    ensure_group(chat_id)
    with database() as connection:
        connection.execute(
            "UPDATE group_settings SET filter_enabled = ? WHERE chat_id = ?",
            (int(enabled), chat_id),
        )


def ai_enabled(chat_id: int) -> bool:
    ensure_group(chat_id)
    with database() as connection:
        row = connection.execute(
            "SELECT ai_enabled FROM group_settings WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return bool(row[0])


def save_ai_state(chat_id: int, enabled: bool) -> None:
    ensure_group(chat_id)
    with database() as connection:
        connection.execute(
            "UPDATE group_settings SET ai_enabled = ? WHERE chat_id = ?",
            (int(enabled), chat_id),
        )


def group_rules(chat_id: int) -> str:
    ensure_group(chat_id)
    with database() as connection:
        row = connection.execute(
            "SELECT rules FROM group_settings WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return row[0].strip() if row and row[0].strip() else DEFAULT_GROUP_RULES


def save_group_rules(chat_id: int, rules: str) -> None:
    ensure_group(chat_id)
    with database() as connection:
        connection.execute(
            "UPDATE group_settings SET rules = ? WHERE chat_id = ?", (rules.strip(), chat_id)
        )


def safety_feature_enabled(chat_id: int, feature: str) -> bool:
    if feature not in {"antiflood", "antiraid", "cleanservice"}:
        raise ValueError("Unknown safety feature.")
    ensure_group(chat_id)
    with database() as connection:
        row = connection.execute(
            f"SELECT {feature}_enabled FROM group_settings WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return bool(row[0])


def save_safety_feature(chat_id: int, feature: str, enabled: bool) -> None:
    if feature not in {"antiflood", "antiraid", "cleanservice"}:
        raise ValueError("Unknown safety feature.")
    ensure_group(chat_id)
    with database() as connection:
        connection.execute(
            f"UPDATE group_settings SET {feature}_enabled = ? WHERE chat_id = ?",
            (int(enabled), chat_id),
        )


def create_referral(
    chat_id: int,
    referrer_id: int,
    referrer_name: str,
    referee_id: int,
    referee_name: str,
) -> bool:
    if referrer_id == referee_id:
        raise ValueError("You cannot use your own referral code.")
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO referrals(
                chat_id, referrer_id, referrer_name, referee_id, referee_name, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                referrer_id,
                referrer_name[:128],
                referee_id,
                referee_name[:128],
                int(time.time()),
            ),
        )
    return bool(result.rowcount)


async def qualify_referral(chat_id: int, referee_id: int, context) -> None:
    referrer_id = pending_referrer(chat_id, referee_id)
    if referrer_id is not None and await is_reward_eligible_user(chat_id, referrer_id, context, "referrals"):
        qualify_referral_record(chat_id, referee_id, REFERRAL_REWARD_POINTS)


async def ranking_excluded_admins(chat_id, context):
    """Verify live roles; API failure aborts rendering rather than exposing admins."""
    admins = await context.bot.get_chat_administrators(chat_id)
    return {member.user.id for member in admins if member.user.is_bot or not permission_enabled(chat_id, member.user.id, "benefit:rankings", False)}


def referral_leaderboard(chat_id: int, limit: int = 10, excluded_ids=()) -> list[dict]:
    exclusion, ids = ranking_exclusion_sql(excluded_ids, "referrer_id")
    with database() as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"""
            SELECT totals.referrer_id AS user_id,
                   COALESCE(NULLIF(m.display_name, ''), totals.fallback_name) AS display_name,
                   m.username, totals.referral_count
            FROM (
                SELECT referrer_id, MAX(referrer_name) AS fallback_name, COUNT(*) AS referral_count
                FROM referrals
                WHERE chat_id = ? AND qualified_at IS NOT NULL{exclusion}
                GROUP BY referrer_id
            ) AS totals
            LEFT JOIN member_stats AS m ON m.chat_id = ? AND m.user_id = totals.referrer_id
            ORDER BY totals.referral_count DESC, totals.referrer_id ASC
            LIMIT ?
            """,
            (chat_id, *ids, chat_id, min(max(limit, 1), 100)),
        ).fetchall()
    return [dict(row) for row in rows]


def referral_invite_link(chat_id: int, owner_id: int):
    with database() as connection:
        row = connection.execute(
            "SELECT invite_link FROM referral_invite_links WHERE chat_id = ? AND owner_id = ?", (chat_id, owner_id)
        ).fetchone()
    return row[0] if row else None


def save_referral_invite_link(chat_id: int, owner_id: int, owner_name: str, invite_link: str) -> None:
    with database() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO referral_invite_links(chat_id, owner_id, owner_name, invite_link, created_at) VALUES (?, ?, ?, ?, ?)",
            (chat_id, owner_id, owner_name[:128], invite_link, int(time.time())),
        )


def referral_link_owner(chat_id: int, invite_link: str):
    with database() as connection:
        row = connection.execute(
            "SELECT owner_id, owner_name FROM referral_invite_links WHERE chat_id = ? AND invite_link = ?", (chat_id, invite_link)
        ).fetchone()
    return (int(row[0]), row[1]) if row else None


def remember_banned_member(chat_id, user):
    with database() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO banned_member_directory(chat_id, user_id, username, display_name, banned_at, is_active) VALUES (?, ?, ?, ?, ?, 1)",
            (
                chat_id,
                user.id,
                user.username.casefold() if user.username else None,
                user.full_name[:128],
                int(time.time()),
            ),
        )


def banned_member_id_for_username(chat_id, username):
    normalized = username.lstrip("@").casefold()
    if not normalized:
        return None
    with database() as connection:
        row = connection.execute(
            "SELECT user_id FROM banned_member_directory WHERE chat_id = ? AND username = ? AND is_active = 1",
            (chat_id, normalized),
        ).fetchone()
        if not row:
            row = connection.execute(
                "SELECT user_id FROM member_stats WHERE chat_id = ? AND lower(username) = ?", (chat_id, normalized)
            ).fetchone()
    return int(row[0]) if row else None


def banned_member_record(chat_id, user_id):
    with database() as connection:
        row = connection.execute(
            "SELECT user_id, username, display_name, banned_at, is_active "
            "FROM banned_member_directory WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
    if not row:
        return None
    return {
        "user_id": int(row[0]),
        "username": row[1],
        "display_name": row[2],
        "banned_at": int(row[3]),
        "is_active": bool(row[4]),
    }


def active_banned_member_count(chat_id: int) -> int:
    with database() as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM banned_member_directory WHERE chat_id = ? AND is_active = 1",
            (chat_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def active_banned_members(chat_id: int, page: int = 0, limit: int = BANNED_DASHBOARD_PAGE_SIZE):
    page = max(int(page), 0)
    limit = max(min(int(limit), 20), 1)
    with database() as connection:
        rows = connection.execute(
            "SELECT user_id, username, display_name, banned_at, is_active "
            "FROM banned_member_directory "
            "WHERE chat_id = ? AND is_active = 1 "
            "ORDER BY banned_at DESC, user_id ASC LIMIT ? OFFSET ?",
            (chat_id, limit, page * limit),
        ).fetchall()
    return [
        {
            "user_id": int(row[0]),
            "username": row[1],
            "display_name": row[2],
            "banned_at": int(row[3]),
            "is_active": bool(row[4]),
        }
        for row in rows
    ]


def mark_banned_member_unbanned(chat_id: int, user_id: int) -> None:
    with database() as connection:
        connection.execute(
            "UPDATE banned_member_directory SET is_active = 0 WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )


def schedule_silent_rejoin(chat_id: int, user_id: int, invite_link: str, expires_at: int) -> None:
    now = int(time.time())
    with database() as connection:
        connection.execute("DELETE FROM silent_rejoins WHERE expires_at < ?", (now,))
        connection.execute(
            "INSERT OR REPLACE INTO silent_rejoins(chat_id, user_id, invite_link, expires_at) VALUES (?, ?, ?, ?)",
            (chat_id, user_id, invite_link, expires_at),
        )


def silent_rejoin_target_for_link(chat_id: int, invite_link: str):
    if not invite_link:
        return None
    with database() as connection:
        connection.execute("DELETE FROM silent_rejoins WHERE expires_at < ?", (int(time.time()),))
        row = connection.execute(
            "SELECT user_id FROM silent_rejoins WHERE chat_id = ? AND invite_link = ?",
            (chat_id, invite_link),
        ).fetchone()
    return int(row[0]) if row else None


def consume_silent_rejoin(chat_id: int, user_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            "DELETE FROM silent_rejoins WHERE chat_id = ? AND user_id = ? AND expires_at >= ?",
            (chat_id, user_id, int(time.time())),
        )
    return bool(result.rowcount)


def banned_member_label(member: dict) -> str:
    username = member.get("username")
    if username:
        return f"@{username}"
    return member.get("display_name") or f"User {member['user_id']}"


def banned_dashboard(chat_id: int, page: int = 0):
    total = active_banned_member_count(chat_id)
    page_count = max((total + BANNED_DASHBOARD_PAGE_SIZE - 1) // BANNED_DASHBOARD_PAGE_SIZE, 1)
    page = min(max(int(page), 0), page_count - 1)
    members = active_banned_members(chat_id, page)
    text = (
        "BANNED MEMBERS\n"
        f"Active bans: {total}\n\n"
        "Choose a member to remove their ban. The bot will privately send a one-use return link; "
        "nothing is announced in the group.\n"
        f"Page {page + 1} of {page_count}"
    )
    if not members:
        text += "\n\nNo known active bans yet. New bans are saved here automatically."
        return text, None
    rows = []
    for member in members:
        label = banned_member_label(member).replace("\n", " ")[:48]
        rows.append(
            [
                InlineKeyboardButton(
                    f"Unban {label}",
                    callback_data=f"banned:unban:{chat_id}:{member['user_id']}:{page}",
                )
            ]
        )
    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton("‹ Previous", callback_data=f"banned:page:{chat_id}:{page - 1}")
        )
    if page + 1 < page_count:
        navigation.append(
            InlineKeyboardButton("Next ›", callback_data=f"banned:page:{chat_id}:{page + 1}")
        )
    if navigation:
        rows.append(navigation)
    return text, InlineKeyboardMarkup(rows)


async def quietly_delete_message(message) -> None:
    """Best-effort removal used for private moderation actions in a group."""
    try:
        await message.delete()
    except TelegramError:
        logger.debug("Could not delete a private moderation command", exc_info=True)


async def create_and_deliver_rejoin_link(chat_id: int, user_id: int, context):
    """Create a short-lived, identity-checked return path without a group announcement."""
    expires_at = datetime.now(timezone.utc) + timedelta(hours=REJOIN_INVITE_VALIDITY_HOURS)
    try:
        invite = await context.bot.create_chat_invite_link(
            chat_id,
            name=f"return-{user_id}",
            expire_date=expires_at,
            creates_join_request=True,
        )
    except Forbidden:
        return False, None, "The bot needs the Invite users permission to create a private return link."
    except TelegramError:
        logger.exception("Could not create a rejoin link in chat %s", chat_id)
        return False, None, "The private return link could not be created."
    schedule_silent_rejoin(chat_id, user_id, invite.invite_link, int(expires_at.timestamp()))
    try:
        await context.bot.send_message(
            user_id,
            "Your group ban has been removed. Tap below to return. Your request is approved automatically, "
            "and this private link expires in 24 hours.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Return to group", url=invite.invite_link)]]
            ),
        )
    except TelegramError:
        logger.info("Could not privately deliver rejoin link to member %s", user_id)
        return False, invite.invite_link, "Telegram did not allow a direct message to this member."
    return True, None, "A private return link was sent to the member."


async def notify_unban_operator(
    operator_id: int,
    member_label: str,
    delivered: bool,
    fallback_link: str | None,
    detail: str,
    context,
) -> None:
    if delivered:
        text = (
            f"Ban removed for {member_label}. {detail} "
            "No unban notice was posted in the group."
        )
    elif fallback_link:
        text = (
            f"Ban removed for {member_label}. {detail}\n\n"
            "Send this private return link to that member:\n"
            f"{fallback_link}"
        )
    else:
        text = f"Ban removed for {member_label}. {detail}"
    try:
        await context.bot.send_message(operator_id, text)
    except TelegramError:
        logger.info("Could not privately confirm unban to operator %s", operator_id)

def award_join_bonus(chat_id, user):
    with database() as connection:
        awarded = connection.execute(
            "INSERT OR IGNORE INTO welcome_bonuses(chat_id, user_id, awarded_at) VALUES (?, ?, ?)",
            (chat_id, user.id, int(time.time())),
        ).rowcount
    if not awarded:
        return None
    return transfer_points(
        chat_id, user.id, user.full_name, user.username, WELCOME_BONUS_POINTS, 0
    )


async def ensure_referral_invite_link(chat, user, context):
    existing = referral_invite_link(chat.id, user.id)
    if existing:
        return existing
    try:
        invite = await context.bot.create_chat_invite_link(chat.id, name=f"ref-{user.id}")
    except Forbidden:
        logger.warning("Missing invite-users permission for referral links in chat %s", chat.id)
        return None
    except TelegramError:
        logger.exception("Could not create a referral link in chat %s", chat.id)
        return None
    save_referral_invite_link(chat.id, user.id, user.full_name, invite.invite_link)
    return invite.invite_link

def create_bug_report(chat_id: int, reporter_id: int, reporter_name: str, details: str) -> int:
    with database() as connection:
        result = connection.execute(
            """
            INSERT INTO bug_reports(chat_id, reporter_id, reporter_name, details, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, reporter_id, reporter_name[:128], details[:1_500], int(time.time())),
        )
    return int(result.lastrowid)


def pending_bug_reports(chat_id: int, limit: int = 10) -> list[tuple]:
    with database() as connection:
        return connection.execute(
            """
            SELECT id, reporter_name, details, created_at FROM bug_reports
            WHERE chat_id = ? AND status = 'pending'
            ORDER BY created_at DESC LIMIT ?
            """,
            (chat_id, limit),
        ).fetchall()


def resolve_bug_report(chat_id: int, report_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            "UPDATE bug_reports SET status = 'resolved' WHERE chat_id = ? AND id = ? AND status = 'pending'",
            (chat_id, report_id),
        )
    return bool(result.rowcount)


def create_member_report(
    chat_id: int,
    message_id: int,
    reporter_id: int,
    reporter_name: str,
    target_id: int,
    target_name: str,
    reason: str,
) -> int | None:
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO member_reports(
                chat_id, message_id, reporter_id, reporter_name, target_id, target_name, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                message_id,
                reporter_id,
                reporter_name[:128],
                target_id,
                target_name[:128],
                reason[:600],
                int(time.time()),
            ),
        )
        return int(result.lastrowid) if result.rowcount else None


def pending_member_reports(chat_id: int, limit: int = 15) -> list[tuple]:
    with database() as connection:
        return connection.execute(
            """
            SELECT id, message_id, reporter_id, reporter_name, target_id, target_name, reason, created_at, status
            FROM member_reports WHERE chat_id = ? AND status IN ('pending', 'admin_review')
            ORDER BY created_at DESC LIMIT ?
            """,
            (chat_id, limit),
        ).fetchall()


def resolve_member_report(chat_id: int, report_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            """
            UPDATE member_reports SET status = 'resolved'
            WHERE id = ? AND chat_id = ? AND status IN ('pending', 'admin_review')
            """,
            (report_id, chat_id),
        )
    return bool(result.rowcount)


def complete_member_report(chat_id: int, report_id: int, status: str) -> bool:
    """Close an AI-reviewed member report without leaving it in the admin queue."""
    with database() as connection:
        result = connection.execute(
            "UPDATE member_reports SET status = ? WHERE id = ? AND chat_id = ? AND status = 'pending'",
            (status, report_id, chat_id),
        )
    return bool(result.rowcount)


def route_member_report_to_admin_review(chat_id: int, report_id: int) -> bool:
    """Keep an inconclusive report visible in the administrator inbox."""
    with database() as connection:
        result = connection.execute(
            """
            UPDATE member_reports SET status = 'admin_review'
            WHERE id = ? AND chat_id = ? AND status = 'pending'
            """,
            (report_id, chat_id),
        )
    return bool(result.rowcount)


def remember_member_message_text(chat_id: int, user_id: int, message_id: int, text: str) -> None:
    """Persist only a short rolling transcript for reason-aware spam reports."""
    content = text.strip()
    if not content:
        return
    with database() as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO member_message_history(
                chat_id, user_id, message_id, content, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, user_id, message_id, content[:1_000], int(time.time())),
        )
        connection.execute(
            """
            DELETE FROM member_message_history
            WHERE chat_id = ? AND user_id = ? AND message_id NOT IN (
                SELECT message_id FROM member_message_history
                WHERE chat_id = ? AND user_id = ?
                ORDER BY message_id DESC LIMIT ?
            )
            """,
            (chat_id, user_id, chat_id, user_id, MEMBER_MESSAGE_HISTORY_LIMIT),
        )


def recent_member_message_texts(
    chat_id: int,
    user_id: int,
    limit: int = REPORT_SPAM_CONTEXT_MESSAGES,
    exclude_message_id: int | None = None,
) -> list[str]:
    """Return the newest retained member messages in chronological order."""
    with database() as connection:
        if exclude_message_id is None:
            rows = connection.execute(
                """
                SELECT content FROM member_message_history
                WHERE chat_id = ? AND user_id = ?
                ORDER BY message_id DESC LIMIT ?
                """,
                (chat_id, user_id, min(max(limit, 1), MEMBER_MESSAGE_HISTORY_LIMIT)),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT content FROM member_message_history
                WHERE chat_id = ? AND user_id = ? AND message_id != ?
                ORDER BY message_id DESC LIMIT ?
                """,
                (
                    chat_id,
                    user_id,
                    exclude_message_id,
                    min(max(limit, 1), MEMBER_MESSAGE_HISTORY_LIMIT),
                ),
            ).fetchall()
    return [str(row[0]) for row in reversed(rows)]


def resolve_ai_report(chat_id: int, report_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            "UPDATE ai_reports SET status = 'resolved' WHERE id = ? AND chat_id = ? AND status = 'pending'",
            (report_id, chat_id),
        )
    return bool(result.rowcount)


def insert_capped_warning(connection, chat_id: int, user_id: int, admin_id: int, reason: str) -> int | None:
    """Check the cap and insert in one SQL write, safe across concurrent connections."""
    now = int(time.time())
    result = connection.execute(
        """
        INSERT INTO warnings(chat_id, user_id, admin_id, reason, created_at)
        SELECT ?, ?, ?, ?, ?
        WHERE (
            SELECT COUNT(*) FROM warnings
            WHERE chat_id = ? AND user_id = ? AND status = 'active' AND created_at >= ?
        ) < ?
        """,
        (chat_id, user_id, admin_id, reason[:500], now,
         chat_id, user_id, warning_day_start(now), AUTO_WARNING_THRESHOLD),
    )
    return int(result.lastrowid) if result.rowcount else None


def create_warning(chat_id: int, user_id: int, admin_id: int, reason: str) -> int | None:
    with database() as connection:
        return insert_capped_warning(connection, chat_id, user_id, admin_id, reason)


def warning_record_notice(warning_id: int | None) -> str:
    if warning_id is None:
        return f"the warning limit of {AUTO_WARNING_THRESHOLD} has been reached; no additional warning was recorded"
    return f"warning #{warning_id} was recorded"


def complete_report_with_warning(
    chat_id: int, report_id: int, message_id: int, user_id: int, reason: str
) -> tuple[bool, int | None]:
    """Atomically finish a pending report and create at most one warning for its message."""
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        pending = connection.execute(
            "SELECT 1 FROM member_reports WHERE id = ? AND chat_id = ? AND status = 'pending'",
            (report_id, chat_id),
        ).fetchone()
        if not pending:
            return False, None
        existing = connection.execute(
            "SELECT warning_id FROM report_warnings WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        ).fetchone()
        if existing:
            connection.execute(
                "UPDATE member_reports SET status = 'ai_warning' WHERE id = ? AND chat_id = ?",
                (report_id, chat_id),
            )
            return True, None
        warning_id = insert_capped_warning(connection, chat_id, user_id, 0, reason)
        if warning_id is None:
            connection.execute(
                "UPDATE member_reports SET status = 'admin_review' WHERE id = ? AND chat_id = ?",
                (report_id, chat_id),
            )
            return True, None
        connection.execute(
            """
            INSERT INTO report_warnings(chat_id, message_id, warning_id, target_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, message_id, warning_id, user_id, int(time.time())),
        )
        connection.execute(
            "UPDATE member_reports SET status = 'ai_warning' WHERE id = ? AND chat_id = ?",
            (report_id, chat_id),
        )
    return True, warning_id


def warning_day_start(now: float | None = None) -> int:
    """Unix days start at 00:00 UTC, independent of the host's local timezone."""
    timestamp = time.time() if now is None else now
    return int(timestamp) // 86_400 * 86_400


def reset_expired_warnings(now: float | None = None) -> int:
    """Archive earlier UTC days; retain report markers to prevent duplicate warnings."""
    with database() as connection:
        result = connection.execute(
            "UPDATE warnings SET status = 'expired' WHERE status = 'active' AND created_at < ?",
            (warning_day_start(now),),
        )
    return result.rowcount


def enforce_warning_cap() -> int:
    """Repair legacy counts above three while keeping the original three warnings."""
    with database() as connection:
        result = connection.execute(
            """
            WITH ranked AS (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY chat_id, user_id ORDER BY created_at, id
                ) AS position
                FROM warnings WHERE status = 'active' AND created_at >= ?
            )
            UPDATE warnings SET status = 'capped'
            WHERE id IN (SELECT id FROM ranked WHERE position > ?)
            """,
            (warning_day_start(), AUTO_WARNING_THRESHOLD),
        )
        return connection.execute("SELECT changes()").fetchone()[0]


async def daily_warning_reset_loop() -> None:
    """Reset quietly at each UTC midnight, with catch-up after delayed wakes."""
    while True:
        try:
            reset_count = reset_expired_warnings()
            if reset_count:
                logger.info("Daily UTC reset expired %s warning(s)", reset_count)
        except sqlite3.Error:
            logger.exception("Daily warning reset failed; retrying in 60 seconds")
            await asyncio.sleep(60)
            continue
        now = time.time()
        seconds_to_midnight = warning_day_start(now) + 86_400 - now
        await asyncio.sleep(max(0.1, seconds_to_midnight))


def active_warnings(chat_id: int, user_id: int, limit: int = 5) -> list[tuple]:
    with database() as connection:
        return connection.execute(
            """
            SELECT id, reason, created_at FROM warnings
            WHERE chat_id = ? AND user_id = ? AND status = 'active' AND created_at >= ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (chat_id, user_id, warning_day_start(), limit),
        ).fetchall()


def active_warning_count(chat_id: int, user_id: int) -> int:
    with database() as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM warnings WHERE chat_id = ? AND user_id = ? "
            "AND status = 'active' AND created_at >= ?",
            (chat_id, user_id, warning_day_start()),
        ).fetchone()
    return int(row[0])


def remove_warning(chat_id: int, warning_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            "UPDATE warnings SET status = 'removed' WHERE id = ? AND chat_id = ? AND status = 'active'",
            (warning_id, chat_id),
        )
    return bool(result.rowcount)


def reset_warnings_after_mute(chat_id: int, user_id: int) -> int:
    """Archive served warnings after Telegram confirms the mute; retain audit history."""
    with database() as connection:
        result = connection.execute(
            "UPDATE warnings SET status = 'served' WHERE chat_id = ? AND user_id = ? AND status = 'active'",
            (chat_id, user_id),
        )
    return result.rowcount


def clear_member_warnings(chat_id: int, user_id: int) -> int:
    """Clear every active warning for exactly one member in one group."""
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        result = connection.execute(
            "UPDATE warnings SET status = 'removed' WHERE chat_id = ? AND user_id = ? AND status = 'active'",
            (chat_id, user_id),
        )
        # A review already in flight must not restore old warnings after an admin reset.
        connection.execute(
            "UPDATE member_reports SET status = 'resolved' WHERE chat_id = ? AND target_id = ? "
            "AND status IN ('pending', 'admin_review')",
            (chat_id, user_id),
        )
    return result.rowcount


def erase_member_records(chat_id: int, user_id: int) -> int:
    """Remove all stored bot data for one member in one group, atomically."""
    statements = (
        ("DELETE FROM member_message_days WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        ("DELETE FROM daily_claims WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        ("DELETE FROM point_ledger WHERE chat_id = ? AND user_id = ? AND COALESCE(reason, '') NOT IN ('cashout_hold', 'cashout_refund')", (chat_id, user_id)),
        (
            "DELETE FROM duels WHERE chat_id = ? AND (challenger_id = ? OR challenged_id = ?)",
            (chat_id, user_id, user_id),
        ),
        ("DELETE FROM warnings WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        ("DELETE FROM report_warnings WHERE chat_id = ? AND target_id = ?", (chat_id, user_id)),
        ("DELETE FROM ai_reports WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        ("DELETE FROM member_message_history WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        (
            "DELETE FROM member_reports WHERE chat_id = ? AND (reporter_id = ? OR target_id = ?)",
            (chat_id, user_id, user_id),
        ),
        (
            "DELETE FROM referrals WHERE chat_id = ? AND (referrer_id = ? OR referee_id = ?)",
            (chat_id, user_id, user_id),
        ),
        ("DELETE FROM bug_reports WHERE chat_id = ? AND reporter_id = ?", (chat_id, user_id)),
        ("DELETE FROM restricted_share_notices WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
        ("DELETE FROM approved_shared_values WHERE chat_id = ? AND approved_by = ?", (chat_id, user_id)),
        ("DELETE FROM member_stats WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)),
    )
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cashout_requests'").fetchone():
            if connection.execute(
                "SELECT 1 FROM cashout_requests WHERE chat_id = ? AND user_id = ? "
                "AND status IN ('preparing', 'pending', 'approved') LIMIT 1", (chat_id, user_id)
            ).fetchone():
                raise PendingCashoutsError("Resolve this member's open cashouts in /cashouts before erasing records.")
        from prediction_reserve import block_reset
        block_reset(connection,chat_id,user_id)
        deleted = sum(connection.execute(statement, parameters).rowcount for statement, parameters in statements)
    # Reset in-memory anti-flood state too, so a just-erased member is immediately fresh.
    message_windows.pop((chat_id, user_id), None)
    minute_spam_windows.pop((chat_id, user_id), None)
    minute_spam_notices.pop((chat_id, user_id), None)
    flood_notices.pop((chat_id, user_id), None)
    low_value_spam_windows.pop((chat_id, user_id), None)
    low_value_spam_warnings.pop((chat_id, user_id), None)
    text_spam_windows.pop((chat_id, user_id), None)
    return deleted


def track_group_message(chat_id: int, message_id: int) -> None:
    """Keep a small local index of received group messages for owner-requested purges."""
    with database() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO tracked_group_messages(chat_id, message_id, received_at)
            VALUES (?, ?, ?)
            """,
            (chat_id, message_id, int(time.time())),
        )


def tracked_message_ids_above(chat_id: int, boundary_message_id: int) -> list[int]:
    """Return tracked messages older than the replied message, newest first."""
    with database() as connection:
        rows = connection.execute(
            """
            SELECT message_id FROM tracked_group_messages
            WHERE chat_id = ? AND message_id < ?
            ORDER BY message_id DESC
            """,
            (chat_id, boundary_message_id),
        ).fetchall()
    return [int(row[0]) for row in rows]


def tracked_message_ids_below(chat_id: int, boundary_message_id: int) -> list[int]:
    """Return tracked messages newer than the replied message, oldest first."""
    with database() as connection:
        rows = connection.execute(
            """
            SELECT message_id FROM tracked_group_messages
            WHERE chat_id = ? AND message_id > ?
            ORDER BY message_id ASC
            """,
            (chat_id, boundary_message_id),
        ).fetchall()
    return [int(row[0]) for row in rows]


def forget_tracked_messages(chat_id: int, message_ids: list[int]) -> None:
    if not message_ids:
        return
    placeholders = ", ".join("?" for _ in message_ids)
    with database() as connection:
        connection.execute(
            f"DELETE FROM tracked_group_messages WHERE chat_id = ? AND message_id IN ({placeholders})",
            (chat_id, *message_ids),
        )
        connection.execute(
            f"DELETE FROM member_message_history WHERE chat_id = ? AND message_id IN ({placeholders})",
            (chat_id, *message_ids),
        )


def owner_command_scope_owner(chat_id: int) -> int | None:
    with database() as connection:
        row = connection.execute(
            "SELECT owner_id FROM owner_command_scopes WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return int(row[0]) if row else None


def save_owner_command_scope(chat_id: int, owner_id: int) -> None:
    with database() as connection:
        connection.execute(
            """
            INSERT INTO owner_command_scopes(chat_id, owner_id, configured_at)
            VALUES (?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                owner_id = excluded.owner_id,
                configured_at = excluded.configured_at
            """,
            (chat_id, owner_id, int(time.time())),
        )


def create_ai_report(chat_id: int, message_id: int, user_id: int, categories: list[str]) -> int | None:
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO ai_reports(chat_id, message_id, user_id, categories, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, message_id, user_id, ", ".join(categories), int(time.time())),
        )
        if result.rowcount == 0:
            return None
        return result.lastrowid


def pending_ai_reports(chat_id: int, limit: int = 10) -> list[tuple]:
    with database() as connection:
        rows = connection.execute(
            """
            SELECT id, message_id, user_id, categories, created_at
            FROM ai_reports WHERE chat_id = ? AND status = 'pending'
            ORDER BY created_at DESC LIMIT ?
            """,
            (chat_id, limit),
        ).fetchall()
    return rows


def blocked_words(chat_id: int) -> list[str]:
    with database() as connection:
        rows = connection.execute(
            "SELECT word FROM blocked_words WHERE chat_id = ? ORDER BY word", (chat_id,)
        ).fetchall()
    return [row[0] for row in rows]


def block_sticker_pack(chat_id: int, set_name: str, admin_id: int) -> bool:
    """Remember an exact Telegram sticker-pack name for one group."""
    ensure_group(chat_id)
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO blocked_sticker_packs(chat_id, set_name, added_by, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, set_name, admin_id, int(time.time())),
        )
    return bool(result.rowcount)


def sticker_pack_is_blocked(chat_id: int, set_name: str) -> bool:
    with database() as connection:
        row = connection.execute(
            "SELECT 1 FROM blocked_sticker_packs WHERE chat_id = ? AND set_name = ?",
            (chat_id, set_name),
        ).fetchone()
    return row is not None


def block_custom_emoji(chat_id: int, custom_emoji_id: str, admin_id: int) -> bool:
    ensure_group(chat_id)
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO blocked_custom_emojis(chat_id, custom_emoji_id, added_by, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, custom_emoji_id, admin_id, int(time.time())),
        )
    return bool(result.rowcount)


def custom_emoji_ids_in_message(message) -> set[str]:
    """Return custom-emoji IDs from text or caption entities without parsing visible text."""
    entities = [*(message.entities or ()), *(message.caption_entities or ())]
    return {
        entity.custom_emoji_id
        for entity in entities
        if entity.type == MessageEntity.CUSTOM_EMOJI and entity.custom_emoji_id
    }


def custom_emoji_is_blocked(chat_id: int, custom_emoji_id: str) -> bool:
    with database() as connection:
        row = connection.execute(
            "SELECT 1 FROM blocked_custom_emojis WHERE chat_id = ? AND custom_emoji_id = ?",
            (chat_id, custom_emoji_id),
        ).fetchone()
    return row is not None


def message_has_blocked_custom_emoji(chat_id: int, message) -> bool:
    custom_ids = custom_emoji_ids_in_message(message)
    if not custom_ids:
        return False
    with database() as connection:
        placeholders = ", ".join("?" for _ in custom_ids)
        row = connection.execute(
            f"SELECT 1 FROM blocked_custom_emojis WHERE chat_id = ? "
            f"AND custom_emoji_id IN ({placeholders}) LIMIT 1",
            (chat_id, *custom_ids),
        ).fetchone()
    return row is not None


def _is_emoji_base(codepoint: int) -> bool:
    if 0x1F3FB <= codepoint <= 0x1F3FF:  # Skin-tone modifier, not a standalone base.
        return False
    return (
        0x1F000 <= codepoint <= 0x1FAFF
        or 0x2600 <= codepoint <= 0x27BF
        or codepoint in {0x00A9, 0x00AE, 0x3030, 0x303D, 0x3297, 0x3299}
    )


def standalone_unicode_emoji(text: str | None) -> str | None:
    """Accept one ordinary emoji, not an arbitrary text message containing emojis."""
    candidate = (text or "").strip()
    if not candidate:
        return None
    bases = [character for character in candidate if _is_emoji_base(ord(character))]
    allowed_modifiers = {0x200D, 0x20E3, 0xFE0E, 0xFE0F, *range(0x1F3FB, 0x1F400)}
    if len(bases) != 1 or any(
        not _is_emoji_base(ord(character)) and ord(character) not in allowed_modifiers
        for character in candidate
    ):
        return None
    return candidate


def emoji_only_text(text: str | None) -> bool:
    """Recognise an emoji-only message while allowing normal words plus emojis."""
    candidate = (text or "").strip()
    if not candidate:
        return False
    keycap_found = bool(re.search(r"[#*0-9]\ufe0f?\u20e3", candidate))
    candidate = re.sub(r"[#*0-9]\ufe0f?\u20e3", "", candidate)
    allowed_modifiers = {0x200D, 0x20E3, 0xFE0E, 0xFE0F, *range(0x1F3FB, 0x1F400)}
    emoji_found = False
    for character in candidate:
        if character.isspace():
            continue
        codepoint = ord(character)
        if _is_emoji_base(codepoint):
            emoji_found = True
            continue
        if codepoint not in allowed_modifiers:
            return False
    return emoji_found or keycap_found


def text_without_shared_values(text: str | None) -> str:
    """Remove links and wallet addresses before evaluating ordinary text content."""
    candidate = URL_PATTERN.sub(" ", normalise_share_text(text))
    for pattern in WALLET_ADDRESS_PATTERNS:
        candidate = pattern.sub(" ", candidate)
    return candidate


def has_countable_words(text: str | None) -> bool:
    """Activity needs at least three words; links, wallets, emojis and numbers do not count as words."""
    candidate = text_without_shared_values(text)
    words = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", candidate, flags=re.UNICODE)
    return len(words) >= 3


def normalise_share_text(text: str | None) -> str:
    """Remove invisible separators that are commonly used to disguise links and wallets."""
    return (text or "").translate(
        {ord(character): None for character in "\u200b\u200c\u200d\u2060\ufeff"}
    )


def text_spam_level(text: str | None) -> int:
    """Classify clear gibberish and repeated short nonsense without judging normal chat."""
    candidate = text_without_shared_values(text)
    words = re.findall(r"[^\W\d_]+", candidate, flags=re.UNICODE)
    if not words:
        return TEXT_SPAM_NONE
    if TEXT_SPAM_REPEATED_CHARACTER_PATTERN.search(candidate):
        return TEXT_SPAM_OBVIOUS
    normalised_words = [word.casefold() for word in words]
    if any(len(word) >= 6 and len(set(word)) == 1 for word in normalised_words):
        return TEXT_SPAM_OBVIOUS

    ascii_letters = "".join(
        character for character in candidate.casefold() if character.isascii() and character.isalpha()
    )
    if any(run in ascii_letters for run in ("qwerty", "asdf", "zxcv", "hjkl", "poiuy", "mnbv")):
        return TEXT_SPAM_OBVIOUS
    is_short_gibberish = (
        len(normalised_words) == 1
        and all(word.isascii() and len(word) <= 4 for word in normalised_words)
        and all(word not in COMMON_SHORT_CHAT_WORDS for word in normalised_words)
        and (
            all(not any(character in "aeiou" for character in word) for word in normalised_words)
            or any(len(word) >= 3 and len(set(word)) == 1 for word in normalised_words)
        )
    )
    if is_short_gibberish:
        return TEXT_SPAM_SHORT_GIBBERISH
    if len(ascii_letters) < 8:
        return TEXT_SPAM_NONE
    vowel_count = sum(character in "aeiou" for character in ascii_letters)
    unusual_case_transitions = sum(
        len(re.findall(r"[a-z][A-Z]", word)) for word in words
    )
    if unusual_case_transitions >= 2 and vowel_count * 5 <= len(ascii_letters):
        return TEXT_SPAM_OBVIOUS
    return TEXT_SPAM_NONE


def looks_like_text_spam(text: str | None) -> bool:
    """Compatibility helper for places that only need a yes-or-no text-spam result."""
    return text_spam_level(text) != TEXT_SPAM_NONE


def strip_share_punctuation(value: str) -> str:
    return value.strip().rstrip(".,!?;:)]}>\"'")


def normalise_shared_link(value: str) -> str | None:
    cleaned = strip_share_punctuation(normalise_share_text(value))
    if not cleaned:
        return None
    candidate = cleaned if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", cleaned) else f"https://{cleaned}"
    try:
        parts = urlsplit(candidate)
        host = parts.hostname
        if not host:
            return cleaned.casefold()
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return cleaned.casefold()
    scheme = parts.scheme.casefold()
    host = host.casefold()
    path = "" if parts.path == "/" else parts.path
    query = f"?{parts.query}" if parts.query else ""
    return f"{scheme}://{host}{port}{path}{query}"


def normalise_wallet_address(value: str) -> str:
    cleaned = strip_share_punctuation(normalise_share_text(value))
    lowered = cleaned.casefold()
    if lowered.startswith(("0x", "bc1", "ltc1", "addr1")):
        return lowered
    return cleaned


def shared_values_in_message(message, text: str | None) -> tuple[set[str], set[str]]:
    """Return canonical external links and wallet addresses in a text or caption."""
    visible_text = normalise_share_text(text)
    raw_links = {match.group(0) for match in URL_PATTERN.finditer(visible_text)}
    entities = [*(message.entities or ()), *(message.caption_entities or ())]
    raw_links.update(
        entity.url
        for entity in entities
        if entity.type == MessageEntity.TEXT_LINK and entity.url
    )
    links = {normalise_shared_link(value) for value in raw_links}
    links.discard(None)
    without_links = URL_PATTERN.sub(" ", visible_text)
    wallets = {
        normalise_wallet_address(match.group(0))
        for pattern in WALLET_ADDRESS_PATTERNS
        for match in pattern.finditer(without_links)
    }
    return links, wallets


def remember_approved_shared_values(
    chat_id: int, admin_id: int, links: set[str], wallets: set[str]
) -> None:
    values = [("link", value) for value in links] + [("wallet", value) for value in wallets]
    if not values:
        return
    with database() as connection:
        connection.executemany(
            "INSERT OR IGNORE INTO approved_shared_values(chat_id, value_kind, value, approved_by, approved_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(chat_id, kind, value, admin_id, int(time.time())) for kind, value in values],
        )


def has_unapproved_shared_value(chat_id: int, links: set[str], wallets: set[str]) -> bool:
    values = [("link", value) for value in links] + [("wallet", value) for value in wallets]
    if not values:
        return False
    with database() as connection:
        for kind, value in values:
            row = connection.execute(
                "SELECT 1 FROM approved_shared_values "
                "WHERE chat_id = ? AND value_kind = ? AND value = ?",
                (chat_id, kind, value),
            ).fetchone()
            if not row:
                return True
    return False


def first_restricted_share_notice(chat_id: int, user_id: int) -> bool:
    with database() as connection:
        result = connection.execute(
            "INSERT OR IGNORE INTO restricted_share_notices(chat_id, user_id, reminded_at) VALUES (?, ?, ?)",
            (chat_id, user_id, int(time.time())),
        )
    return bool(result.rowcount)


def block_unicode_emoji(chat_id: int, emoji: str, admin_id: int) -> bool:
    ensure_group(chat_id)
    with database() as connection:
        result = connection.execute(
            """
            INSERT OR IGNORE INTO blocked_unicode_emojis(chat_id, emoji, added_by, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, emoji, admin_id, int(time.time())),
        )
    return bool(result.rowcount)


def message_has_blocked_unicode_emoji(chat_id: int, text: str | None) -> bool:
    if not text:
        return False
    with database() as connection:
        blocked = connection.execute(
            "SELECT emoji FROM blocked_unicode_emojis WHERE chat_id = ?", (chat_id,)
        ).fetchall()
    return any(emoji in text for (emoji,) in blocked)


def registered_group_ids() -> list[int]:
    """Return groups in which the bot has already stored settings."""
    with database() as connection:
        rows = connection.execute("SELECT chat_id FROM group_settings").fetchall()
    return [row[0] for row in rows]


def add_word(chat_id: int, word: str) -> bool:
    ensure_group(chat_id)
    with database() as connection:
        result = connection.execute(
            "INSERT OR IGNORE INTO blocked_words(chat_id, word) VALUES (?, ?)",
            (chat_id, word.casefold()),
        )
    return result.rowcount == 1


def remove_word(chat_id: int, word: str) -> bool:
    with database() as connection:
        result = connection.execute(
            "DELETE FROM blocked_words WHERE chat_id = ? AND word = ?",
            (chat_id, word.casefold()),
        )
    return result.rowcount == 1


def match_blocked_word(text: str, words: list[str]) -> str | None:
    """Match whole words or phrases, case-insensitively."""
    text = text.casefold()
    for word in words:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text):
            return word
    return None


def is_group(update: Update) -> bool:
    return bool(update.effective_chat and update.effective_chat.type in GROUP_TYPES)


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not is_group(update) or not update.effective_user:
        return False
    if is_developer(update.effective_user.id):
        return True
    try:
        member = await context.bot.get_chat_member(
            update.effective_chat.id, update.effective_user.id
        )
        return member.status in ADMIN_STATUSES
    except TelegramError:
        logger.exception("Could not check administrator status")
        return False


async def is_reward_eligible_user(chat_id, user_id, context, benefit="grants"):
    if subscriptions.group_plan(chat_id) == 'hobby':
        return False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except TelegramError:
        logger.warning("Could not verify reward eligibility in chat %s", chat_id)
        return False
    if member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED} or getattr(getattr(member, "user", None), "is_bot", False):
        return False
    if member.status in ADMIN_STATUSES:
        return permission_enabled(chat_id, user_id, "benefit:" + benefit, False)
    return True

async def is_group_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not is_group(update) or not update.effective_user:
        return False
    if is_developer(update.effective_user.id):
        return True
    try:
        member = await context.bot.get_chat_member(
            update.effective_chat.id, update.effective_user.id
        )
        return member.status == ChatMemberStatus.OWNER
    except TelegramError:
        logger.warning("Could not check group-owner status in chat %s", update.effective_chat.id)
        return False


async def is_admin_of_registered_group(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Allow private access only to admins of an approved group the bot knows."""
    for chat_id in registered_group_ids():
        if not is_approved_group(chat_id):
            continue
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            if member.status in ADMIN_STATUSES:
                return True
        except TelegramError:
            # The bot may have been removed from an old group; ignore that record.
            continue
    return False


def cashout_ui():
    return CashoutFlow(DB_PATH, is_approved_group, registered_group_ids, is_reward_eligible_user,
                       is_owner_for_chat, command_allowed_for_user, record_reset_epochs)


async def cashout_command(update, context):
    await cashout_ui().command(update, context)


async def cashout_private_message(update, context):
    await cashout_ui().private_text(update, context)


async def cashout_callback(update, context):
    await cashout_ui().callback(update, context)


async def cashout_review_callback(update, context):
    await cashout_ui().review(update, context)


async def cashout_inbox_command(update, context):
    await cashout_ui().inbox(update, context)


async def cashout_inbox_callback(update, context):
    await cashout_ui().inbox_callback(update, context)


async def cashout_cancel_command(update, context):
    await cashout_ui().cancel(update, context)


async def private_chat_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admins retain private access; members have a tightly scoped cashout flow."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or chat.type != ChatType.PRIVATE or not user:
        return
    if message and (getattr(message, 'successful_payment', None) or (message.text or "").split(" ", 1)[0].split("@", 1)[0].lower() in {"/start", "/app", "/plans", "/paysupport", "/stopreminders"}):
        return
    if message and (message.text or "").split(" ", 1)[0].split("@", 1)[0].lower() == "/dev":
        return
    if cashout_ui().allows_private_message(update, context):
        return
    if await is_admin_of_registered_group(user.id, context):
        return
    if message:
        await message.reply_text(
            "Private access is restricted to administrators of a group that uses this bot. "
            "Use member commands inside your group. For cashout-only private access, start /cashout there."
        )
    raise ApplicationHandlerStop


async def approved_group_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop all bot actions in unapproved groups after one owner-contact notice."""
    chat = update.effective_chat
    if not chat or chat.type not in GROUP_TYPES or is_approved_group(chat.id):
        return
    log_unapproved_group(chat)
    message = update.effective_message
    command_attempt = bool(message and (message.text or message.caption or "").startswith("/"))
    if update.my_chat_member or command_attempt:
        await send_unapproved_group_notice(chat, context)
    raise ApplicationHandlerStop


async def require_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    if not is_group(update):
        await message.reply_text("Use this command in a group.")
        return False
    if not is_approved_group(update.effective_chat.id):
        log_unapproved_group(update.effective_chat)
        return False
    ensure_group(update.effective_chat.id)
    if not await is_admin(update, context):
        await message.reply_text("Only group administrators can use this command.")
        return False
    if not await update_command_allowed(update, context):
        await message.reply_text("The group owner has disabled this command for you.")
        return False
    return True


async def require_group_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Allow the destructive member reset only to Telegram's actual group owner."""
    message = update.effective_message
    if not is_group(update):
        await message.reply_text("Use this command in a group.")
        return False
    if not is_approved_group(update.effective_chat.id):
        log_unapproved_group(update.effective_chat)
        return False
    if not await is_group_owner(update, context) and not await delegated_command_allowed(update, context):
        await message.reply_text("Only the Telegram group owner can use this command.")
        return False
    ensure_group(update.effective_chat.id)
    return True


def replied_user(update: Update):
    message = update.effective_message
    return message.reply_to_message.from_user if message.reply_to_message else None


def command_argument(context: ContextTypes.DEFAULT_TYPE) -> str:
    return " ".join(context.args).strip()


async def reply_with_card(update: Update, image, reply_markup=None) -> None:
    """Send a visual panel only where rankings, rewards, or progress benefit from it."""
    if getattr(image, 'panel_kind', None) == 'details' and update.effective_user:
        user = update.effective_user
        try:
            telegram_bot = update.get_bot() if hasattr(update, 'get_bot') else None
        except RuntimeError:
            telegram_bot = None
        photos = await member_avatars(telegram_bot, [{'user_id': user.id}])
        image = await asyncio.to_thread(command_panel_avatar, image, user.full_name, photos.get(user.id))
    if getattr(image, "name", "").endswith(".gif"):
        try:
            await update.effective_message.reply_animation(animation=image, reply_markup=reply_markup)
            return
        except BadRequest:
            logger.warning("Telegram rejected the animated panel; sending its still preview instead")
            from PIL import Image
            from io import BytesIO
            image.seek(0)
            with Image.open(image) as animation:
                still = BytesIO()
                animation.convert("RGB").save(still, format="PNG")
            still.seek(0)
            image = still
    await update.effective_message.reply_photo(photo=image, reply_markup=reply_markup)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await broadcast_start_link(update, context):
        return
    if update.effective_chat.type == ChatType.PRIVATE and context.args and context.args[0] == 'plans':
        await plans_command(update, context)
        return
    if await cashout_ui().start(update, context):
        return
    if is_group(update):
        ensure_group(update.effective_chat.id)
        if subscription_launch.available() and not subscriptions.legacy(update.effective_chat.id):
            await update.effective_message.reply_text('Welcome to your GC dashboard. Use /rules for this group’s rules, /app for your profile, and /guide for the tools included in your group plan. Coins and cashouts, when enabled, are managed and funded by this group’s owner.')
            return
        await update.effective_message.reply_text(
            "You get 100 points coins just for joining. Here’s how it works:\n\n"
            "Before continuing, first use:\n"
            "/rules — to get rules for this GC\n"
            "/claim — every day coins are given, converted for rewards in /app. Check for yourself.\n"
            "/me — to see your current status in the GC (messages, coins, ATMs, scores).\n"
            "/refer — get a unique referral link. You earn 100 coins per valid referral.\n"
            "/activity — your current activity in the group for giveaways.\n"
            "/dev — report a bot problem to the developer.\n"
            "/supportgc — support the GC to earn a bonus and increase your chance to win giveaways.\n\n"
            "More details: use /guide."
        )
        return
    await update.effective_message.reply_text(
        "Welcome to BANNER.\n\n"
        "Your BAN command chat dashboard brings together:\n"
        "• Your profile and coin balance\n"
        "• Daily claims and message activity\n"
        "• Referral links and confirmed invitations\n"
        "• Group rankings and claim streaks\n"
        "• Cashout requests\n\n"
        "Tap Open Mini App below to begin. Group administrators, the owner and the developer see their permitted controls after signing in.",
        reply_markup=private_app_keyboard(),
    )
    if subscription_launch.available():
        await plans_command(update, context)


def private_app_keyboard():
    url = os.getenv("MINI_APP_URL", "").strip()
    if url.startswith("https://"):
        return InlineKeyboardMarkup([[InlineKeyboardButton("Open Mini App", web_app=WebAppInfo(url=url))]])
    return None


def _panel_command_enabled(chat_id: int | None, role: str, command: str) -> bool:
    """Return whether a panel entry backed by a slash command is visible."""
    if chat_id is None:
        return True
    return command_visibility_enabled(chat_id, role, command)


def _visible_command_summary(chat_id: int, role: str) -> str:
    """Describe the effective slash-command menu for the current panel viewer."""
    commands = visible_commands_for_scope(chat_id, role)
    if not commands:
        return "Visible slash commands: none (the owner can enable them with /hidecom)."
    return "Visible slash commands: " + ", ".join(f"/{command.command}" for command in commands)


def home_keyboard(show_admin: bool, chat_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("Member Panel", callback_data="panel:member")]]
    if show_admin:
        rows.append([InlineKeyboardButton("Admin Panel", callback_data="panel:admin")])
    return InlineKeyboardMarkup(rows)


def member_keyboard(chat_id: int | None = None) -> InlineKeyboardMarkup:
    """Build the member panel using the same effective visibility as the slash menu."""
    rows = []
    profile_buttons = []
    if _panel_command_enabled(chat_id, "member", "me"):
        profile_buttons.append(InlineKeyboardButton("My Profile", callback_data="panel:profile"))
    if _panel_command_enabled(chat_id, "member", "activity"):
        profile_buttons.append(InlineKeyboardButton("My Activity", callback_data="panel:activity"))
    if profile_buttons:
        rows.append(profile_buttons)

    reward_buttons = []
    if _panel_command_enabled(chat_id, "member", "claim"):
        reward_buttons.append(InlineKeyboardButton("Daily Reward", callback_data="panel:daily"))
    if any(_panel_command_enabled(chat_id, "member", command) for command in
           ("topchatters", "chatters", "leaderboard", "toprefers")):
        reward_buttons.append(InlineKeyboardButton("Leaderboards", callback_data="panel:leaders"))
    if reward_buttons:
        rows.append(reward_buttons)

    rules_buttons = []
    if _panel_command_enabled(chat_id, "member", "rules"):
        rules_buttons.append(InlineKeyboardButton("Rules", callback_data="panel:rules"))
    # Filter status and group information are panel utilities, not slash
    # commands, so they remain available even when an owner hides commands.
    rules_buttons.append(InlineKeyboardButton("Filter Status", callback_data="panel:filters"))
    rows.append(rules_buttons)
    rows.append([InlineKeyboardButton("Group Information", callback_data="panel:info")])
    rows.append([InlineKeyboardButton("Back", callback_data="panel:home")])
    return InlineKeyboardMarkup(rows)


def leaderboard_keyboard(chat_id: int | None = None) -> InlineKeyboardMarkup:
    rows = []
    if any(_panel_command_enabled(chat_id, "member", command) for command in ("topchatters", "chatters")):
        rows.append([InlineKeyboardButton("Top Chatters", callback_data="panel:leader:chatters")])
    if _panel_command_enabled(chat_id, "member", "leaderboard"):
        rows.append([InlineKeyboardButton("Rich List", callback_data="panel:leader:points")])
        rows.append([InlineKeyboardButton("Top Gamblers", callback_data="panel:leader:gamblers")])
    rows.append([InlineKeyboardButton("Back", callback_data="panel:member")])
    return InlineKeyboardMarkup(rows)


def admin_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    toggle_label = "Disable Filter" if enabled else "Enable Filter"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Filter Status", callback_data="panel:filter_status")],
            [InlineKeyboardButton(toggle_label, callback_data="panel:filter_toggle")],
            [InlineKeyboardButton("Blocked Words", callback_data="panel:words")],
            [InlineKeyboardButton("Admin Commands", callback_data="panel:admin_commands")],
            [InlineKeyboardButton("Transfer Points", callback_data="panel:transfer_help")],
            [InlineKeyboardButton("AI Controls", callback_data="panel:ai_controls")],
            [InlineKeyboardButton("Back", callback_data="panel:home")],
        ]
    )


async def group_information_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    chat = update.effective_chat
    try:
        count = await context.bot.get_chat_member_count(chat.id)
        count_text = f"{count:,}"
    except TelegramError:
        count_text = "unavailable"
    return f"ℹ️ Group information\n\nName: {chat.title or 'Unnamed group'}\nMembers: {count_text}"


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Open /panel inside a group.")
        return
    ensure_group(update.effective_chat.id)
    admin = await is_admin(update, context)
    message = "Select a workspace.\n\nMembers can view their profile, rewards, activity, rules, and rankings."
    if admin:
        message += "\nAdministrators can also open moderation controls."
    message += "\n\n" + _visible_command_summary(update.effective_chat.id, "admin" if admin else "member")
    await update.effective_message.reply_text(message, reply_markup=home_keyboard(admin, update.effective_chat.id))


async def member_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Open /member inside a group.")
        return
    ensure_group(update.effective_chat.id)
    await update.effective_message.reply_text(
        "MEMBER PANEL\n\nProfile, balance, rating, and activity\nDaily points, duels, and jackpot\nRules, safe reporting, and rankings\n\n"
        + _visible_command_summary(update.effective_chat.id, "member"),
        reply_markup=member_keyboard(update.effective_chat.id),
    )


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    enabled = filter_enabled(update.effective_chat.id)
    await update.effective_message.reply_text(
        "ADMIN PANEL\n\nManage filtering, review moderation reports, and grant points to members.\n\n"
        + _visible_command_summary(update.effective_chat.id, "admin"),
        reply_markup=admin_keyboard(enabled),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    member_help = (
        "👥 Member commands (group only)\n\n"
        "/start, /panel, /member — open the menus\n"
        "/guide — this command guide\n/rules — read group rules\n/supporter — see your supporter tier\n"
        "/balance, /rating, /me, /activity — view your profile\n"
        "/claim or /daily — claim daily points\n"
        "/gamble <points> — virtual 45% game\n"
        "/jackpot <points> — virtual 5% game, 10× return\n"
        "/duel <points> (reply) — challenge a member\n"
        "/leaderboard or /top — rich list\n/topchat — top chatters\n"
        "/myrace — your chatter-race position\n"
        "/report [reason] (reply) — send a report to admins; reason optional\n"
        "/mywarns — view your active warnings\n"
        "/filters — see whether content filtering is active\n"
        "/app — open the Mini App\n/ask <question> — ask the AI assistant\n"
        "/refer — explains the private-chat referral policy"
    )
    if is_group(update) and await is_admin(update, context):
        member_help += (
            "\n\n🛡 Admin-only commands\n\n/admin — open admin controls\n"
            "/ban, /mute [minutes], /unmute (reply)\n"
            "/warn [reason] (reply), /unwarn (reply; clear all warnings)\n"
            "/addword, /removeword, /words\n/filter on|off\n"
            "/setrules — owner/developer: update rules privately\n/settings\n"
            "/give <points> (reply) — grant points\n"
            "/ai on|off|status, /summary\n/reports — review member and AI reports"
            "\n/dismissreport member|ai <ID> — close a reviewed report"
        )
    await update.effective_message.reply_text(member_help)


async def guide_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /guide in a group."):
        return
    if subscription_launch.available() and not subscriptions.legacy(update.effective_chat.id):
        plan = subscriptions.group_plan(update.effective_chat.id)
        await update.effective_message.reply_text(f'Your group plan: {plan}.\n/rules — group rules\n/app — member dashboard\n/info — staff member lookup\n/report — report a replied message\n/plans — plans and upgrades\nPlus and Pro also include /claim, /refer, /activity and rankings. Rewards are managed by this group’s owner; this bot does not guarantee earnings.')
        return
    message = (
        "Hey there 😊, I'm Banner from Ban Chat. Let me guide you through this group!\n\n"
        "Hit <b>/claim</b> every day <b>to claim group coins</b>, which can be "
        "<b>converted in /app</b>.\n\n"
        "Use <b>/topchatters</b> to see <b>chatters for today</b> and "
        "<b>/chatters</b> to see <b>both today and the current month</b>.\n\n"
        "See anything violating <b>/rules</b>? Reply to that message and use "
        "<b>/report</b> to send it to admins. You can add a reason if you wish.\n\n"
        "Use <b>/streak</b> to see the OGs. Spam won't work here!\n\n"
        "We'd also like you to be our <b>ambassador</b>! Use <b>/supporter</b> "
        "for bonus coins and an increased chance to win giveaways in the group.\n\n"
        "<i>The top 3 chatters of this month will share a $100 prize pool!</i>\n"
        "<b>1st: $50</b>\n"
        "<b>2nd: $30</b>\n"
        "<b>3rd: $20</b>"
    )
    await update.effective_message.reply_text(message, parse_mode="HTML")


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /info in a group.")
        return
    ensure_group(update.effective_chat.id)
    try:
        count = await context.bot.get_chat_member_count(update.effective_chat.id)
        member_count = f"{count:,}"
    except TelegramError:
        member_count = "Unavailable"
    await reply_with_card(
        update,
        details_card(
            "Group overview",
            update.effective_chat.title or "Unnamed group",
            [("Members", member_count), ("Content filter", "Active" if filter_enabled(update.effective_chat.id) else "Paused")],
        ),
    )


def ai_ready_message() -> str:
    if not ai_is_configured():
        return "The AI key has not been configured. Add OPENAI_API_KEY to .env, then restart the bot."
    return "AI is not enabled for this group. An admin can turn it on with /ai on."


async def ask_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /ask inside a group.")
        return
    question = command_argument(context)
    if not question or len(question) > 2_000:
        await update.effective_message.reply_text("Usage: /ask <your question, up to 2,000 characters>")
        return
    if not ai_enabled(update.effective_chat.id) or not ai_is_configured():
        await update.effective_message.reply_text(ai_ready_message())
        return
    try:
        answer = await ask_ai(
            question,
            update.effective_chat.title or "this group",
            update.effective_user.id,
            update.effective_chat.id,
        )
        await update.effective_message.reply_text(f"🤖 {answer}")
    except (RuntimeError, ValueError) as error:
        await update.effective_message.reply_text(str(error))


async def summarize_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    if not ai_enabled(update.effective_chat.id) or not ai_is_configured():
        await update.effective_message.reply_text(ai_ready_message())
        return
    try:
        summary = await summarize(
            update.effective_chat.title or "this group",
            update.effective_user.id,
            update.effective_chat.id,
        )
        await update.effective_message.reply_text(f"🤖 Group summary\n\n{summary}")
    except (RuntimeError, ValueError) as error:
        await update.effective_message.reply_text(str(error))


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    argument = context.args[0].casefold() if len(context.args) == 1 else "status"
    if argument not in {"on", "off", "status"}:
        await update.effective_message.reply_text("Usage: /ai on, /ai off, or /ai status")
        return
    if argument == "on":
        if not ai_is_configured():
            await update.effective_message.reply_text(
                "Add OPENAI_API_KEY to .env and restart the bot before enabling AI."
            )
            return
        save_ai_state(update.effective_chat.id, True)
        await update.effective_message.reply_text(
            "🤖 AI is on. Members can use /ask; potentially harmful messages are flagged for admin review."
        )
        return
    if argument == "off":
        save_ai_state(update.effective_chat.id, False)
        await update.effective_message.reply_text("🤖 AI is off for this group.")
        return
    await update.effective_message.reply_text(
        f"🤖 AI status: {'on' if ai_enabled(update.effective_chat.id) else 'off'}\n"
        f"API key: {'configured' if ai_is_configured() else 'missing'}"
    )


def telegram_message_link(chat_id: int, message_id: int) -> str | None:
    if str(chat_id).startswith("-100"):
        return f"https://t.me/c/{str(chat_id)[4:]}/{message_id}"
    return None


async def reports_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    # The moderation inbox contains reporter identities, reasons, and message links.
    # Remove the group command and deliver the inbox only to the requesting admin.
    await quietly_delete_message(update.effective_message)
    chat_id = update.effective_chat.id
    member_reports = pending_member_reports(chat_id)
    ai_reports = pending_ai_reports(chat_id)
    if not member_reports and not ai_reports:
        await send_private_admin_message(
            update.effective_user.id,
            "MODERATION INBOX\n\nNo member or AI reports are waiting for review.",
            context,
        )
        return
    lines = ["MODERATION INBOX"]
    if member_reports:
        lines.append("\n👥 Member reports")
        for (
            report_id,
            message_id,
            _reporter_id,
            reporter_name,
            _target_id,
            target_name,
            reason,
            _created_at,
            status,
        ) in member_reports:
            link = telegram_message_link(chat_id, message_id)
            location = link or f"message {message_id}"
            state = "Needs administrator review" if status == "admin_review" else "AI review in progress"
            lines.append(
                f"#{report_id} · {reporter_name} reported {target_name}\n"
                f"Status: {state}\nReason: {reason}\n{location}"
            )
    if ai_reports:
        lines.append("\n🤖 AI review flags")
        for report_id, message_id, user_id, categories, _created_at in ai_reports:
            link = telegram_message_link(chat_id, message_id)
            location = link or f"message {message_id}"
            lines.append(f"AI #{report_id} · user {user_id} · {categories}\n{location}")
    await send_private_admin_message(update.effective_user.id, "\n\n".join(lines), context)


async def dismiss_report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    # Keep both the instruction and result out of the member-visible group history.
    await quietly_delete_message(update.effective_message)
    if len(context.args) != 2 or context.args[0].casefold() not in {"member", "ai"}:
        await send_private_admin_message(
            update.effective_user.id,
            "Usage: /dismissreport member|ai <report ID>",
            context,
        )
        return
    try:
        report_id = int(context.args[1])
    except ValueError:
        await send_private_admin_message(
            update.effective_user.id,
            "The report ID must be a whole number.",
            context,
        )
        return
    kind = context.args[0].casefold()
    resolved = (
        resolve_member_report(update.effective_chat.id, report_id)
        if kind == "member"
        else resolve_ai_report(update.effective_chat.id, report_id)
    )
    if resolved:
        result = f"{kind.title()} report #{report_id} was marked resolved."
    else:
        result = "That pending report was not found in this group."
    await send_private_admin_message(update.effective_user.id, result, context)


async def members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /members in a group.")
        return
    ensure_group(update.effective_chat.id)
    try:
        count = await context.bot.get_chat_member_count(update.effective_chat.id)
        await reply_with_card(
            update,
            details_card(
                "Member count",
                update.effective_chat.title or "Group overview",
                [("Current members", f"{count:,}")],
            ),
        )
    except TelegramError:
        await update.effective_message.reply_text("I could not retrieve the member count.")


async def require_group_command(update: Update, message: str) -> bool:
    """Check that a member-facing command is used in one of the bot's groups."""
    if not is_group(update):
        await update.effective_message.reply_text(message)
        return False
    if not is_approved_group(update.effective_chat.id):
        log_unapproved_group(update.effective_chat)
        return False
    ensure_group(update.effective_chat.id)
    return True


def activity_rating(stats: dict[str, int]) -> tuple[str, int]:
    """A simple, transparent rating based on participation rather than money."""
    score = stats["message_count"] + stats["games_played"] * 5
    if score >= 2_000:
        return "Legend", score
    if score >= 750:
        return "Champion", score
    if score >= 250:
        return "Contributor", score
    if score >= 50:
        return "Active member", score
    return "Newcomer", score


def supporter_tier(points: int) -> str:
    if points >= 5_000:
        return "Diamond supporter"
    if points >= 1_500:
        return "Gold supporter"
    if points >= 500:
        return "Silver supporter"
    if points >= 100:
        return "Bronze supporter"
    return "Community member"


def profile_text(user, stats: dict[str, int]) -> str:
    rating_name, rating_score = activity_rating(stats)
    return (
        f"{user.full_name}\n\n"
        f"Balance: {stats['points']:,} points\n"
        f"Rating: {rating_name} ({rating_score:,} activity score)\n"
        f"Messages counted: {stats['message_count']:,}\n"
        f"Games played: {stats['games_played']:,}\n"
        f"Total wagered: {stats['total_wagered']:,} points\n"
        f"Tier: {supporter_tier(stats['points'])}"
    )


async def rating_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /rating in a group."):
        return
    stats = member_summary(update.effective_chat.id, update.effective_user.id)
    rating_name, rating_score = activity_rating(stats)
    await reply_with_card(
        update,
        details_card(
            "Activity rating",
            update.effective_chat.title or "Group ranking",
            [("Rating", rating_name), ("Activity score", f"{rating_score:,}")],
            "The score uses accepted messages and games played, not administrator-granted points.",
        ),
    )


async def me_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /me in a group."):
        return
    chat_id = update.effective_chat.id
    user = update.effective_user
    if await is_admin(update, context) and not any(permission_enabled(chat_id, user.id, "benefit:" + key, False) for key, _ in BENEFIT_OPTIONS if key != "rankings"):
        try:
            membership = await context.bot.get_chat_member(chat_id, user.id)
            is_owner = membership.status == ChatMemberStatus.OWNER
        except TelegramError:
            is_owner = False
        role = "Group Owner" if is_owner else "Group Administrator"
        access = "Full group ownership and controls" if is_owner else "Moderation and management controls"
        username = f"@{user.username}" if user.username else "Not set"
        avatar = (await podium_avatars(context, [{"user_id": user.id}])).get(user.id)
        await reply_with_card(
            update,
            leadership_card(
                user.full_name,
                user.username,
                update.effective_chat.title or "This group",
                role,
                access,
                avatar,
                supporter=await verified_supporter(context.bot, user.id, user.full_name),
            ),
        )
        return
    stats = member_summary(chat_id, user.id)
    stats.update(member_message_periods(chat_id, user.id))
    stats["supporter"] = await verified_supporter(context.bot, user.id, user.full_name)
    rating_name, rating_score = activity_rating(stats)
    avatar = (await podium_avatars(context, [{"user_id": user.id}])).get(user.id)
    await reply_with_card(
        update,
        await asyncio.to_thread(profile_card,
            user.full_name,
            user.username,
            update.effective_chat.title or "This group",
            stats,
            rating_name,
            rating_score,
            member_rank(chat_id, user.id, "chatters", excluded_ids=await ranking_excluded_admins(chat_id, context)),
            avatar,
            animated=False,
        ),
    )


async def activity_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /activity in a group."):
        return
    stats = member_summary(update.effective_chat.id, update.effective_user.id)
    rating_name, rating_score = activity_rating(stats)
    await reply_with_card(
        update,
        details_card(
            "Your activity",
            update.effective_chat.title or "Participation summary",
            [
                ("Messages counted", f"{stats['message_count']:,}"),
                ("Games played", f"{stats['games_played']:,}"),
                ("Activity rating", f"{rating_name} · {rating_score:,}"),
            ],
            "A normal, accepted group message earns one point at most once every 60 seconds.",
        ),
    )


async def supporter_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /supporter in a group."):
        return
    stats = member_summary(update.effective_chat.id, update.effective_user.id)
    user = update.effective_user
    verification = await supporter_verification(context.bot, user.id, user.full_name)
    status = "Verified supporter" if verification.verified else "Requirements not met"
    if verification.status in {"temporary_error", "profile_unavailable", "bio_unavailable"}:
        status = "Unable to verify right now"
    await reply_with_card(
        update,
        details_card(
            "Supporter tier",
            update.effective_chat.title or "Community status",
            [("Support program", status),
             ("Display name · @bancmdchat", "Matched" if verification.name_matches else "Missing"),
             ("Bio · #ban4life", "Matched" if verification.bio_matches else "Not visible or unavailable" if verification.bio_matches is None else "Missing"),
             ("Balance", f"{stats['points']:,} points")],
            "Keep @bancmdchat in your display name and #ban4life anywhere in your bio. Other words, emojis, and line breaks are welcome. Verified supporters receive a profile star and one extra coin with each successful daily claim. If your profile cannot be read, check your bio visibility and try /supporter again.",
        ),
    )


async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /rules in a group."):
        return
    await update.effective_message.reply_text(
        "Group rules\n\n" + group_rules(update.effective_chat.id)
    )


async def filters_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /filters in a group."):
        return
    enabled = filter_enabled(update.effective_chat.id)
    await reply_with_card(
        update,
        details_card(
            "Content filter",
            update.effective_chat.title or "Group safety",
            [("Status", "Active" if enabled else "Paused")],
            "The detailed blocked-word list is visible only to group administrators.",
        ),
    )


def report_reason_is_spam(reason: str) -> bool:
    """Use the reporter's wording only to decide whether a 15-message context is useful."""
    return bool(re.search(r"\b(?:spam(?:ming|mer|med)?|flood(?:ing)?)\b", reason, re.IGNORECASE))


def report_member_label(member) -> str:
    """Give an administrator an identifiable, plain-text member label for a private notice."""
    display_name = " ".join((member.full_name or "Unknown member").split())[:128]
    identifier = f"@{member.username}" if member.username else f"ID {member.id}"
    return f"{display_name} ({identifier})"


async def send_private_admin_message(
    admin_id: int, text: str, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    """Send an admin-only notice without falling back to a public group message."""
    try:
        # Telegram counts astral characters as two UTF-16 units. A 1,900-character
        # chunk stays below its 4,096-unit limit, including emoji-heavy reports.
        for offset in range(0, len(text), 1_900):
            await context.bot.send_message(
                admin_id, text[offset:offset + 1_900], disable_web_page_preview=True
            )
    except Forbidden:
        # Telegram does not let a bot initiate a private chat. Never leak report data
        # to the group as a fallback; the administrator must press Start once first.
        logger.info("Admin %s has not started the bot; private moderation notice was not delivered", admin_id)
        return False
    except TelegramError:
        logger.warning("Could not privately notify admin %s", admin_id)
        return False
    return True


async def notify_admins_privately_for_report(
    chat_id: int,
    chat_title: str,
    report_id: int,
    target,
    reporter,
    report_reason: str,
    review_summary: str,
    source_message_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    heading: str = "MODERATION REPORT",
    action_required: bool = True,
    next_step: str | None = None,
) -> int:
    """Best-effort private report notice; Telegram requires each admin to have started the bot."""
    try:
        administrators = await context.bot.get_chat_administrators(chat_id)
    except TelegramError:
        logger.warning("Could not retrieve administrators for report %s in chat %s", report_id, chat_id)
        return 0

    location = telegram_message_link(chat_id, source_message_id) or f"Message ID: {source_message_id}"
    if next_step is None:
        next_step = (
            "Run /reports in the group to view or dismiss pending items; the inbox is delivered privately here."
            if action_required
            else "This report has been completed; no further action is required."
        )
    notice = (
        f"{heading}\n"
        "────────────────────\n"
        f"Group: {chat_title[:128]}\n"
        f"Report: #{report_id}\n"
        f"Submitted by: {report_member_label(reporter)}\n"
        f"Reported member: {report_member_label(target)}\n"
        f"Reporter reason: {report_reason[:600]}\n"
        f"Review note: {review_summary[:500]}\n"
        f"Message: {location}\n\n"
        f"{next_step}"
    )
    delivered = 0
    for administrator in administrators:
        admin = administrator.user
        if admin.is_bot:
            continue
        if await send_private_admin_message(admin.id, notice, context):
            delivered += 1
    return delivered


async def finish_report_review(
    chat_id: int,
    chat_title: str,
    report_id: int,
    source_message_id: int,
    target,
    reporter,
    source_text: str,
    report_reason: str,
    recent_messages: list[str],
    context: ContextTypes.DEFAULT_TYPE,
    expected_epoch: int | None = None,
) -> None:
    """Resolve a report without ever publishing its outcome in the group."""
    expected_epoch = record_reset_epochs[chat_id] if expected_epoch is None else expected_epoch
    started_at = time.monotonic()
    try:
        review = await asyncio.wait_for(
            review_member_report(source_text, report_reason, recent_messages, target.id),
            timeout=REPORT_REVIEW_TIMEOUT_SECONDS,
        )
    except (RuntimeError, TelegramError, asyncio.TimeoutError) as error:
        logger.warning("AI could not review member report %s: %s", report_id, error)
        await asyncio.sleep(max(0, 3 - (time.monotonic() - started_at)))
        if record_reset_epochs[chat_id] != expected_epoch:
            return
        if route_member_report_to_admin_review(chat_id, report_id):
            await notify_admins_privately_for_report(
                chat_id,
                chat_title,
                report_id,
                target,
                reporter,
                report_reason,
                "AI review was unavailable, so a human decision is required.",
                source_message_id,
                context,
                heading="REPORT NEEDS ADMIN REVIEW",
            )
        else:
            await notify_admins_privately_for_report(
                chat_id,
                chat_title,
                report_id,
                target,
                reporter,
                report_reason,
                "The report was dismissed before the AI review completed. No warning was recorded.",
                source_message_id,
                context,
                heading="REPORT REVIEW CLOSED",
                action_required=False,
            )
        return

    # Keep the review private while still giving the AI a short, natural processing window.
    await asyncio.sleep(max(0, 3 - (time.monotonic() - started_at)))
    if record_reset_epochs[chat_id] != expected_epoch:
        return
    if review.decision == "warn":
        category = review.category or "policy violation"
        completed, warning_id = complete_report_with_warning(
            chat_id,
            report_id,
            source_message_id,
            target.id,
            f"Automatic AI warning after a member report ({category}): {review.summary}",
        )
        if not completed:
            await notify_admins_privately_for_report(
                chat_id,
                chat_title,
                report_id,
                target,
                reporter,
                report_reason,
                "The report was dismissed before the AI review completed. No warning was recorded.",
                source_message_id,
                context,
                heading="REPORT REVIEW CLOSED",
                action_required=False,
            )
            return

        warning_count = active_warning_count(chat_id, target.id)
        if warning_id is None:
            summary = (
                "AI found a violation, but no additional warning was recorded: the message was "
                "already warned or the member has reached the three-warning limit. "
                f"Active warnings: {warning_count}/{AUTO_WARNING_THRESHOLD}."
            )
            escalation = ""
        else:
            escalation = await apply_warning_escalation(
                chat_id, target, warning_count, context, notify_admin_review=False
            )
            warning_count = active_warning_count(chat_id, target.id)
            summary = (
                f"AI found clear {category}. Warning #{warning_id} was recorded. "
                f"Active warnings: {warning_count}/{AUTO_WARNING_THRESHOLD}."
            )
            if escalation:
                summary += f" {escalation}"

        requires_action = warning_count >= AUTO_WARNING_THRESHOLD or "could not" in escalation.casefold()
        await notify_admins_privately_for_report(
            chat_id,
            chat_title,
            report_id,
            target,
            reporter,
            report_reason,
            summary,
            source_message_id,
            context,
            heading=("REPORT REVIEW — ADMIN ACTION NEEDED" if requires_action else "REPORT REVIEW — WARNING RECORDED"),
            action_required=requires_action,
            next_step=(
                "Review the member and decide whether a ban or longer restriction is appropriate."
                if requires_action
                else None
            ),
        )
    elif review.decision == "clear":
        if complete_member_report(chat_id, report_id, "cleared"):
            summary = "AI found no clear policy violation in the available evidence. No warning was recorded."
        else:
            summary = "The report was dismissed before the AI review completed. No warning was recorded."
        await notify_admins_privately_for_report(
            chat_id,
            chat_title,
            report_id,
            target,
            reporter,
            report_reason,
            summary,
            source_message_id,
            context,
            heading="REPORT REVIEW COMPLETE",
            action_required=False,
        )
    elif route_member_report_to_admin_review(chat_id, report_id):
        await notify_admins_privately_for_report(
            chat_id,
            chat_title,
            report_id,
            target,
            reporter,
            report_reason,
            review.summary,
            source_message_id,
            context,
            heading="REPORT NEEDS ADMIN REVIEW",
        )
    else:
        await notify_admins_privately_for_report(
            chat_id,
            chat_title,
            report_id,
            target,
            reporter,
            report_reason,
            "The report was dismissed before the AI review completed. No warning was recorded.",
            source_message_id,
            context,
            heading="REPORT REVIEW CLOSED",
            action_required=False,
        )


async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /report by replying to a message in a group."):
        return
    # Keep reporter identity, reasons and review outcomes private. Only a neutral
    # acknowledgement is posted publicly as a reply to the reported message.
    report_message = update.effective_message
    await quietly_delete_message(report_message)
    reporter = update.effective_user
    if not reporter:
        return
    target = replied_user(update)
    replied_message = report_message.reply_to_message
    if not target or not replied_message:
        return
    if target.id == reporter.id:
        return
    if target.is_bot:
        return
    try:
        target_membership = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if target_membership.status in ADMIN_STATUSES:
            return
    except TelegramError:
        return
    reason = command_argument(context)
    if len(reason) > 600:
        return
    reason = reason.strip() or "No reason provided."
    source_text = (replied_message.text or replied_message.caption or "").strip()
    spam_report = report_reason_is_spam(reason)
    recent_messages = (
        recent_member_message_texts(
            update.effective_chat.id,
            target.id,
            REPORT_SPAM_CONTEXT_MESSAGES,
            replied_message.message_id,
        )
        if spam_report
        else []
    )
    report_id = create_member_report(
        update.effective_chat.id,
        replied_message.message_id,
        reporter.id,
        reporter.full_name,
        target.id,
        target.full_name,
        reason,
    )
    if report_id is None:
        return
    try:
        await replied_message.reply_text(
            f"{target.mention_html()}, your message has been reported for review. "
            "This is not a warning; the report will be reviewed first.",
            parse_mode="HTML",
        )
    except TelegramError:
        logger.warning("Could not post report acknowledgement in chat %s", update.effective_chat.id)
    if not ai_is_configured():
        if route_member_report_to_admin_review(update.effective_chat.id, report_id):
            await notify_admins_privately_for_report(
                update.effective_chat.id,
                update.effective_chat.title or "This group",
                report_id,
                target,
                reporter,
                reason,
                "AI review is unavailable, so a human decision is required.",
                replied_message.message_id,
                context,
                heading="REPORT NEEDS ADMIN REVIEW",
            )
        return
    context.application.create_task(
        finish_report_review(
            update.effective_chat.id,
            update.effective_chat.title or "This group",
            report_id,
            replied_message.message_id,
            target,
            reporter,
            source_text,
            reason,
            recent_messages,
            context,
            expected_epoch=record_reset_epochs[update.effective_chat.id],
        ),
        update=update,
    )


async def mywarns_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /mywarns in a group."):
        return
    warnings_for_member = active_warnings(update.effective_chat.id, update.effective_user.id)
    if not warnings_for_member:
        await update.effective_message.reply_text("Your warnings\n\nYou have no active warnings.")
        return
    warning_count = active_warning_count(update.effective_chat.id, update.effective_user.id)
    lines = [f"Your warnings\n\nActive warnings: {warning_count}"]
    for warning_id, reason, created_at in warnings_for_member:
        date = datetime.fromtimestamp(created_at, timezone.utc).strftime("%Y-%m-%d")
        if reason.startswith("Automatic AI warning after a member report"):
            reason = "A group-rule warning was recorded. Contact an administrator for details."
        lines.append(f"\nWarning #{warning_id} · {date}\n{reason}")
    await update.effective_message.reply_text("\n".join(lines))


async def refer_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /refer in a group."):
        return
    user = update.effective_user
    if not await is_reward_eligible_user(update.effective_chat.id, user.id, context, "referrals"):
        await update.effective_message.reply_text(
            "Administrators can manage the group, but do not participate in referral rewards."
        )
        return
    link = await ensure_referral_invite_link(update.effective_chat, user, context)
    if not link:
        await update.effective_message.reply_text(
            "Referral links are unavailable. An administrator must give the bot the Invite Users permission."
        )
        return
    try:
        await context.bot.send_message(
            user.id,
            "YOUR REFERRAL LINK\n"
            "────────────\n"
            f"<code>{link}</code>\n\n"
            f"Share this link with friends. You receive {REFERRAL_REWARD_POINTS} points after they claim on three consecutive UTC days and send 30 accepted messages during those days.",
            parse_mode="HTML",
        )
    except Forbidden:
        await update.effective_message.reply_text(
            "For privacy, your referral link is sent privately. Open the bot in a private chat once, tap Start, then use /refer again in this group."
        )
        return
    except TelegramError:
        logger.warning("Could not deliver a private referral link to user %s", user.id)
        await update.effective_message.reply_text("Your referral link could not be delivered right now. Please try again.")
        return
    await update.effective_message.reply_text(
        "Your personal referral link has been sent privately. Only you can view and copy it there."
    )


async def toprefers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /toprefers in a group."):
        return
    entries = referral_leaderboard(update.effective_chat.id, limit=10, excluded_ids=await ranking_excluded_admins(update.effective_chat.id, context))
    if not entries:
        await reply_with_card(
            update,
            details_card(
                "Top referrers",
                update.effective_chat.title or "Community referrals",
                [("Status", "No qualified referrals yet")],
                "A referral qualifies after three consecutive daily claims and 30 accepted messages during those three UTC days.",
            ),
        )
        return
    avatars = await podium_avatars(context, entries, limit=10)
    await reply_with_card(
        update,
        leaderboard_card(
            "Top referrers",
            (update.effective_chat.title or "Community referrals") + " · Confirmed referrals",
            entries,
            "referral_count",
            "referrals",
            update.effective_user.id,
            avatars=avatars,
        ),
    )


async def dev_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user, chat, message = update.effective_user, update.effective_chat, update.effective_message
    if not user or not chat or not message:
        return
    details = command_argument(context)
    if not details or len(details) > 1_500:
        await message.reply_text("Use /dev <the bot problem, up to 1,500 characters>.")
        return
    report_id = create_bug_report(chat.id, user.id, user.full_name, details)
    username = f"@{user.username}" if user.username else "No username"
    origin = getattr(chat, 'title', None) or "Private chat"
    report = (
        f"BOT ISSUE #{report_id}\n\n"
        f"From: {user.full_name}\nUsername: {username}\nUser ID: {user.id}\n"
        f"Chat: {origin}\nChat ID: {chat.id}\n\nProblem:\n{details}"
    )
    try:
        await context.bot.send_message(developer_id(), report, parse_mode=None)
    except TelegramError:
        logger.warning("Developer delivery failed for bug report %s", report_id)
        await message.reply_text("Your report was saved, but I couldn't deliver it to the developer. Please try again later.")
        return
    await message.reply_text("Thank you! Your report has been sent to the developer.")


async def bugreport_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /bugreport in a group."):
        return
    is_group_admin = await is_admin(update, context)
    if is_group_admin and len(context.args) == 2 and context.args[0].casefold() == "close":
        try:
            report_id = int(context.args[1])
        except ValueError:
            report_id = 0
        if report_id <= 0:
            await update.effective_message.reply_text("Use /bugreport close <report ID>.")
            return
        if resolve_bug_report(update.effective_chat.id, report_id):
            await update.effective_message.reply_text(f"Bug report #{report_id} was marked closed.")
        else:
            await update.effective_message.reply_text("That pending bug report was not found.")
        return
    if is_group_admin and not context.args:
        reports = pending_bug_reports(update.effective_chat.id)
        if not reports:
            await update.effective_message.reply_text("Bug reports\n\nThere are no pending reports.")
            return
        lines = ["Pending bug reports"]
        for report_id, reporter_name, details, created_at in reports:
            date = datetime.fromtimestamp(created_at, timezone.utc).strftime("%Y-%m-%d")
            entry = f"\n#{report_id} · {reporter_name} · {date}\n{details}"
            if len("\n".join(lines)) + len(entry) > 3_600:
                lines.append("\nAdditional reports are not shown in this message.")
                break
            lines.append(entry)
        lines.append("\nClose a reviewed item with /bugreport close <report ID>.")
        await update.effective_message.reply_text("\n".join(lines))
        return
    details = command_argument(context)
    if not details or len(details) > 1_500:
        await update.effective_message.reply_text("Use /bugreport <what happened, up to 1,500 characters>.")
        return
    report_id = create_bug_report(
        update.effective_chat.id,
        update.effective_user.id,
        update.effective_user.full_name,
        details,
    )
    hidden = True
    try:
        await update.effective_message.delete()
    except TelegramError:
        hidden = False
        logger.warning("Could not delete bug-report source message in chat %s", update.effective_chat.id)
    await context.bot.send_message(
        update.effective_chat.id,
        f"Bug report #{report_id} received.\n\n"
        + (
            "Your report text was removed from the group."
            if hidden
            else "Your report is stored for administrator review."
        ),
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /balance in a group.")
        return
    ensure_group(update.effective_chat.id)
    user = update.effective_user
    stats = member_summary(update.effective_chat.id, user.id)
    supporter = await verified_supporter(context.bot, user.id, user.full_name)
    avatar = (await podium_avatars(context, [{"user_id": user.id}])).get(user.id)
    await reply_with_card(
        update,
        await asyncio.to_thread(balance_card,
            user.full_name, user.username, update.effective_chat.title or "This group",
            stats['points'], avatar, supporter=supporter,
        ),
    )


async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Claim your daily reward inside the group with /claim.")
        return
    ensure_group(update.effective_chat.id)
    user = update.effective_user
    if not await is_reward_eligible_user(update.effective_chat.id, user.id, context, "claims"):
        await update.effective_message.reply_text(
            "Administrators manage the group but do not participate in member rewards."
        )
        return
    claimed, points = claim_daily(
        update.effective_chat.id, user.id, user.full_name, user.username,
        supporter=await verified_supporter(context.bot, user.id, user.full_name),
    )
    streak_days = member_claim_streak(update.effective_chat.id, user.id)["current_streak"]
    if claimed:
        await qualify_referral(update.effective_chat.id, user.id, context)
    if claimed:
        await update.effective_message.reply_text(
            "DAILY CLAIM\n"
            "────────────\n"
            f"Reward: +{daily_reward_amount(update.effective_chat.id, user.id):,} points\n"
            f"New balance: {points:,} points\n"
            f"Streak: {streak_days} day(s)"
        )
    else:
        await update.effective_message.reply_text(
            "DAILY CLAIM\n"
            "────────────\n"
            "Status: Already claimed today\n"
            f"Balance: {points:,} points\n"
            "Next reward: after 00:00 UTC\n"
            f"Streak: {streak_days} day(s)"
        )


async def streak_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the active daily-claim streak board and a non-top-ten member's record."""
    if not await require_group_command(update, "Use /streak in a group."):
        return
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    excluded = await ranking_excluded_admins(chat_id, context)
    entries = claim_streak_leaderboard(chat_id, limit=10, excluded_ids=excluded)
    personal = member_claim_streak(chat_id, user_id, excluded_ids=excluded)
    if not entries:
        await reply_with_card(
            update,
            details_card(
                "Claim streaks",
                update.effective_chat.title or "Daily rewards",
                [("Active streaks", "No active claim streaks yet")],
                "Use /claim once a day to start a streak.",
            ),
        )
    else:
        avatars = await podium_avatars(context, entries, limit=10)
        await reply_with_card(
            update,
            streak_card(
                update.effective_chat.title or "Daily rewards",
                entries,
                avatars,
                user_id,
            ),
        )

    if user_id not in {entry["user_id"] for entry in entries}:
        position = f"#{personal['rank']}" if personal["rank"] else "Not currently ranked"
        await update.effective_message.reply_text(
            "Your claim record\n"
            f"Current streak: {personal['current_streak']:,} days\n"
            f"Total claims: {personal['total_claims']:,}\n"
            f"Position: {position}"
        )


async def gamble_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /gamble <points> in a group.")
        return
    ensure_group(update.effective_chat.id)
    try:
        wager = int(context.args[0]) if len(context.args) == 1 else 0
        won, points, change = play_gamble(
            update.effective_chat.id,
            update.effective_user.id,
            update.effective_user.full_name,
            update.effective_user.username,
            wager,
        )
    except ValueError as error:
        await update.effective_message.reply_text(f"Usage: /gamble <points>\n{error}")
        return
    await reply_with_card(
        update,
        details_card(
            "Points game",
            update.effective_chat.title or "Virtual rewards",
            [
                ("Result", "Win" if won else "Loss"),
                ("Change", f"{'+' if change > 0 else '-'}{abs(change):,} points"),
                ("Balance", f"{points:,} points"),
            ],
        ),
    )


async def jackpot_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /jackpot <points> in a group."):
        return
    try:
        wager = int(context.args[0]) if len(context.args) == 1 else 0
        won, points, change = play_jackpot(
            update.effective_chat.id,
            update.effective_user.id,
            update.effective_user.full_name,
            update.effective_user.username,
            wager,
        )
    except ValueError as error:
        await update.effective_message.reply_text(f"Usage: /jackpot <points>\n{error}")
        return
    if won:
        await reply_with_card(
            update,
            details_card(
                "Jackpot won",
                update.effective_chat.title or "Virtual rewards",
                [("Return", "10×"), ("Net gain", f"+{change:,} points"), ("Balance", f"{points:,} points")],
            ),
        )
    else:
        await reply_with_card(
            update,
            details_card(
                "Jackpot result",
                update.effective_chat.title or "Virtual rewards",
                [("Result", "No jackpot"), ("Change", f"-{abs(change):,} points"), ("Balance", f"{points:,} points")],
            ),
        )


async def duel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /duel <points> by replying to a member in a group."):
        return
    target = replied_user(update)
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /duel <points>.")
        return
    if target.is_bot:
        await update.effective_message.reply_text("You cannot challenge a bot to a duel.")
        return
    try:
        wager = int(context.args[0]) if len(context.args) == 1 else 0
        duel_id, _expires_at = create_duel(
            update.effective_chat.id,
            update.effective_user.id,
            update.effective_user.full_name,
            update.effective_user.username,
            target.id,
            target.full_name,
            target.username,
            wager,
        )
    except ValueError as error:
        await update.effective_message.reply_text(f"Usage: /duel <points> (reply)\n{error}")
        return
    await update.effective_message.reply_text(
        f"⚔️ {update.effective_user.mention_html()} challenged {target.mention_html()} to a "
        f"{wager:,}-point duel.\n\n"
        "Only the challenged member can accept. The duel expires in 5 minutes.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Accept duel", callback_data=f"duel:accept:{duel_id}"),
                    InlineKeyboardButton("Decline", callback_data=f"duel:decline:{duel_id}"),
                ]
            ]
        ),
    )


async def duel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not isinstance(query.data, str) or not is_group(update):
        return
    try:
        _prefix, action, duel_id_text = query.data.split(":", maxsplit=2)
        duel_id = int(duel_id_text)
    except ValueError:
        await query.answer("This duel is invalid.", show_alert=True)
        return
    try:
        if action == "accept":
            result = resolve_duel(update.effective_chat.id, duel_id, query.from_user.id)
            await query.answer("Duel settled!")
            await query.edit_message_text(
                f"⚔️ Duel settled\n\n🏆 Winner: {result['winner_name']}\n"
                f"Pot: {result['wager'] * 2:,} points\n"
                f"Winner's balance: {result['winner_balance']:,} points"
            )
        elif action == "decline":
            status = decline_duel(update.effective_chat.id, duel_id, query.from_user.id)
            await query.answer("Duel closed.")
            await query.edit_message_text(
                "⚔️ Duel cancelled." if status == "cancelled" else "⚔️ Duel declined."
            )
        else:
            await query.answer("This duel action is invalid.", show_alert=True)
    except ValueError as error:
        await query.answer(str(error), show_alert=True)


async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /leaderboard in a group."):
        return
    entries = leaderboard(update.effective_chat.id, "points", limit=10, excluded_ids=await ranking_excluded_admins(update.effective_chat.id, context))
    await mark_ranking_supporters(context.bot, entries)
    avatars = await member_avatars(context.bot, entries)
    if not entries:
        await update.effective_message.reply_text("No leaderboard entries yet. Start chatting to earn points!")
        return
    # Rendering animation frames must not block moderation of incoming messages.
    panel = await asyncio.to_thread(
        leaderboard_card,
        "Points leaderboard",
        update.effective_chat.title or "All-time group ranking",
        entries,
        "points",
        "points",
        update.effective_user.id,
        animated=False,
        avatars=avatars,
    )
    await reply_with_card(update, panel)


async def podium_avatars(
    context: ContextTypes.DEFAULT_TYPE, entries: list[dict], limit: int = 3
) -> dict[int, bytes]:
    """Fetch ranking profile photos, falling back to initials when unavailable."""
    await mark_ranking_supporters(context.bot, entries)
    return await member_avatars(context.bot, entries, limit=limit)


async def topchat_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Use /topchatters in a group.")
        return
    ensure_group(update.effective_chat.id)
    entries = leaderboard(update.effective_chat.id, "chatters", limit=5, excluded_ids=await ranking_excluded_admins(update.effective_chat.id, context))
    if not entries:
        await update.effective_message.reply_text("No chatter-race entries yet. Start chatting to take part!")
        return
    avatars = await podium_avatars(context, entries, limit=5)
    await reply_with_card(
        update,
        top_chatters_card(
            update.effective_chat.title or "All-time group activity",
            entries,
            avatars,
            update.effective_user.id,
        ),
    )


async def chatters_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the top ten chatters side by side for today and the current month."""
    if not await require_group_command(update, "Use /chatters in a group."):
        return
    chat_id = update.effective_chat.id
    member_id = update.effective_user.id
    periods = member_message_periods(chat_id, member_id)
    excluded = await ranking_excluded_admins(chat_id, context)
    today_entries = chatter_period_leaderboard(chat_id, "today", limit=10, excluded_ids=excluded)
    month_entries = chatter_period_leaderboard(chat_id, "month", limit=10, excluded_ids=excluded)
    await mark_ranking_supporters(context.bot, today_entries + month_entries)
    avatars = await member_avatars(context.bot, today_entries + month_entries)
    await reply_with_card(
        update,
        chatters_comparison_card(
            update.effective_chat.title or "Group message activity",
            today_entries,
            month_entries,
            chatter_period_rank(chat_id, member_id, "today", excluded_ids=excluded),
            periods["today_messages"],
            chatter_period_rank(chat_id, member_id, "month", excluded_ids=excluded),
            periods["month_messages"],
            avatars=avatars,
        ),
    )


async def myrace_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /myrace in a group."):
        return
    chat_id = update.effective_chat.id
    stats = member_summary(chat_id, update.effective_user.id)
    rank = member_rank(chat_id, update.effective_user.id, "chatters", excluded_ids=await ranking_excluded_admins(chat_id, context))
    if rank is None:
        await reply_with_card(
            update,
            details_card(
                "Your chatter race",
                update.effective_chat.title or "Group activity",
                [("Current position", "Not ranked yet")],
                "Send a normal group message to join the activity ranking.",
            ),
        )
        return
    await reply_with_card(
        update,
        details_card(
            "Your chatter race",
            update.effective_chat.title or "Group activity",
            [("Position", f"#{rank}"), ("Messages counted", f"{stats['message_count']:,}")],
            "Use /topchatters to view the full ranking.",
        ),
    )


async def open_mini_app(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await update.effective_message.reply_text("Open the Mini App from inside a group with /app.")
        return
    try:
        bot_user = await context.bot.get_me()
        url = f"https://t.me/{bot_user.username}?startapp=group_pulse&mode=compact"
        await update.effective_message.reply_text(
            "🚀 Open the Group Pulse dashboard for rewards and live leaderboards.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Open Group Pulse", url=url)]]
            ),
        )
    except TelegramError:
        await update.effective_message.reply_text("I could not open the Mini App link right now.")


async def app_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.effective_chat.type == ChatType.PRIVATE:
        await update.effective_message.reply_text("Open your BAN member dashboard.", reply_markup=private_app_keyboard())
        return
    if not await require_group_command(update, "Use /app in a group."):
        return
    url = os.getenv("MINI_APP_URL", "").strip()
    if url.startswith("https://"):
        username = (await context.bot.get_me()).username
        await update.effective_message.reply_text(
            "Open your member dashboard: profile, activity, referrals, rankings and cashout.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Open dashboard", url=f"https://t.me/{username}?startapp")]]),
        )
        return
    await update.effective_message.reply_text(
        "GC APP\n\nThe app is currently under maintenance by the staff team. "
        "Please try again later."
    )


async def quotex_po_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_command(update, "Use /quotex_po in a group."):
        return
    url = os.getenv("QUOTEX_PO_URL", "").strip()
    if not url.startswith(("https://", "http://")):
        await update.effective_message.reply_text(
            "Quotex & PO is not configured yet. Ask a group administrator to add the resource link."
        )
        return
    await update.effective_message.reply_text(
        "Quotex & PO is available below.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Open Quotex & PO", url=url)]]),
    )


async def setbal_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Set only a replied member's available coins, with the result kept owner-private."""
    message = update.effective_message
    if not is_group(update):
        await message.reply_text("Use /setbal in your group while replying to a member.")
        return
    chat_id = update.effective_chat.id
    if not is_approved_group(chat_id):
        return
    if not await is_group_owner(update, context):
        await message.reply_text("Only the Telegram group owner can use /setbal.")
        return

    # A balance assignment must never be disclosed in the group. Delete the
    # owner's command before validating it, then deliver every result privately.
    await quietly_delete_message(message)

    async def owner_result(text: str) -> None:
        delivered = await send_private_admin_message(update.effective_user.id, text, context)
        if not delivered:
            # Do not disclose the amount or target if the owner has not started
            # a private chat with the bot yet.
            try:
                await context.bot.send_message(
                    chat_id,
                    "Owner: open the bot privately, press Start, then send /setbal again. "
                    "No balance details were posted in this group.",
                )
            except TelegramError:
                logger.info("Could not post the private /setbal reminder in chat %s", chat_id)

    target = replied_user(update)
    args = list(getattr(context, "args", None) or [])
    if not target or len(args) != 1:
        await owner_result(
            "SETBAL was not applied. Reply to a member and send /setbal <non-negative integer>."
        )
        return
    if target.is_bot:
        await owner_result("SETBAL was not applied. Bots do not have member coin balances.")
        return
    if not await member_control_allowed(update, context, target):
        return
    raw_amount = args[0].replace(",", "")
    if not raw_amount.isdigit():
        await owner_result("SETBAL was not applied. The amount must be a whole number of coins (0 or higher).")
        return
    try:
        amount = int(raw_amount)
    except ValueError:
        await owner_result("SETBAL was not applied. That amount is too large.")
        return
    if amount > 9_223_372_036_854_775_807:
        await owner_result("SETBAL was not applied. That amount is too large.")
        return

    # This changes only spendable points in this group. It intentionally does
    # not erase history, claims, warnings, or existing cashout reservations.
    set_member_coin_balance(chat_id, target.id, amount, target.full_name, target.username, actor_id=update.effective_user.id)
    await owner_result(
        "SETBAL completed privately.\n\n"
        f"Member: {target.full_name}\n"
        f"Available balance set to {amount:,} coins.\n"
        "Messages, claims, warnings, history, and reserved cashouts are unchanged."
    )
    logger.info("Group owner %s set user %s available coin balance to %s in chat %s",
                update.effective_user.id, target.id, amount, chat_id)


async def give_points(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_group_owner(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /grant <points>.")
        return
    privileged = await is_group_owner(update, context)
    if privileged:
        try:
            membership = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        except TelegramError:
            await update.effective_message.reply_text("I could not verify that member right now.")
            return
        if target.is_bot or membership.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
            await update.effective_message.reply_text("Select a current group member, not a bot.")
            return
    if not privileged and not await is_reward_eligible_user(update.effective_chat.id, target.id, context):
        await update.effective_message.reply_text(
            "Administrators and the group owner cannot receive group points."
        )
        return
    try:
        amount = int(context.args[0]) if len(context.args) == 1 else 0
        balance = transfer_points(
            update.effective_chat.id,
            target.id,
            target.full_name,
            target.username,
            amount,
            update.effective_user.id,
        )
    except ValueError as error:
        await update.effective_message.reply_text(f"Usage: /grant <positive number>\n{error}")
        return
    await update.effective_message.reply_text(
        f"✅ Granted {target.mention_html()} {amount:,} points.\n"
        f"Their balance is now {balance:,} points.",
        parse_mode="HTML",
    )


async def info_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    query = command_argument(context) or (str(target.id) if target else "")
    if not query:
        await update.effective_message.reply_text("Reply to a member and send /info, or use /info @username or /info member_id.")
        return
    try:
        details = await member_info(context.bot, DB_PATH, update.effective_chat.id, query)
    except (ValueError, TelegramError) as error:
        await update.effective_message.reply_text(str(error) if isinstance(error, ValueError) else "I could not verify that member with Telegram.")
        return
    def stamp(value):
        return datetime.fromtimestamp(value, timezone.utc).strftime("%d %b %Y · %H:%M UTC") if value else "Not recorded"
    username = "@" + details["username"] if details["username"] else "Not set"
    if details.get("supporter"):
        username += " ★"
    text = (f"<b>MEMBER INFO</b>\n\nID: <code>{details['id']}</code>\nName: {escape(details['name'])}\n"
            f"Username: {escape(username)}\nStatus: {escape(details['status'])}\nWarnings: {details['warns']}/3\n"
            f"Joined: {stamp(details['joined_at'])}\nLanguage: {escape(details['language'] or 'Not available')}\n"
            f"Accepted messages: {details['messages']:,}\nLast recorded message: {stamp(details['last_message_at'])}")
    await update.effective_message.reply_text(text, parse_mode="HTML")


async def member_control_allowed(update, context, target) -> bool:
    """Never let member-management commands modify the protected developer."""
    if is_developer(target.id):
        await update.effective_message.reply_text("The developer account is protected. No changes were made.")
        return False
    return True

async def warn_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /warn <reason>.")
        return
    if target.is_bot:
        await update.effective_message.reply_text("Bots cannot receive member warnings.")
        return
    try:
        target_member = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if target_member.status in ADMIN_STATUSES and not await is_group_owner(update, context):
            await update.effective_message.reply_text("I will not warn a group administrator.")
            return
    except TelegramError:
        await update.effective_message.reply_text("I could not verify that member right now.")
        return
    reason = command_argument(context) or "Warning issued by a group administrator."
    if len(reason) > 500:
        await update.effective_message.reply_text("Usage: /warn <reason up to 500 characters> (reply)")
        return
    warning_id = create_warning(
        update.effective_chat.id, target.id, update.effective_user.id, reason
    )
    warning_count = active_warning_count(update.effective_chat.id, target.id)
    escalation = await apply_warning_escalation(
        update.effective_chat.id, target, warning_count, context,
        warning_created=warning_id is not None,
    )
    warning_count = active_warning_count(update.effective_chat.id, target.id)
    warning_text = (
        f"{target.mention_html()} has been warned by {update.effective_user.mention_html()}.\n"
        f"Reason: {escape(reason)}\nWarning #{warning_id}"
        if warning_id is not None
        else f"{target.mention_html()} already has the maximum three warnings. No additional warning was added."
    )
    await update.effective_message.reply_text(
        "<b>ADMIN WARNING</b>\n"
        f"{warning_text}\nActive warnings: {warning_count}/{AUTO_WARNING_THRESHOLD}."
        + (f"\n{escape(escalation)}" if escalation else ""),
        parse_mode="HTML",
    )


async def unwarn_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target or context.args:
        await update.effective_message.reply_text("Reply to a member's message, then send /unwarn to clear all their warnings.")
        return
    cleared = clear_member_warnings(update.effective_chat.id, target.id)
    await update.effective_message.reply_text(
        f"<b>WARNINGS CLEARED</b>\n{target.mention_html()}: {cleared} warning(s) cleared.\n"
        "Active warnings: 0/3.\n"
        "An existing mute keeps its original expiry. Use /unmute to remove it.",
        parse_mode="HTML",
    )


async def ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /ban.")
        return
    try:
        member = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if member.status in ADMIN_STATUSES:
            await update.effective_message.reply_text("Telegram cannot ban an active administrator or group owner. Remove administrator rights first; no rights were changed.")
            return
        await context.bot.ban_chat_member(
        update.effective_chat.id, target.id, until_date=None, revoke_messages=True
    )
        remember_banned_member(update.effective_chat.id, target)
        await update.effective_message.reply_text(f"Permanently banned {target.mention_html()}. They cannot rejoin until an administrator uses /unban.", parse_mode="HTML")
    except Forbidden:
        await update.effective_message.reply_text("I need the 'Ban users' permission to do that.")
    except TelegramError:
        logger.exception("Could not ban member")
        await update.effective_message.reply_text("I could not ban that member. Check my group permissions.")


async def mute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /mute [minutes].")
        return
    try:
        minutes = int(context.args[0]) if context.args else 60
        if not 1 <= minutes <= 43_200:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("Use a whole number from 1 to 43,200 minutes.")
        return
    try:
        member = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if member.status in ADMIN_STATUSES:
            await update.effective_message.reply_text("Telegram cannot mute an active administrator or group owner. Remove administrator rights first; no rights were changed.")
            return
        await context.bot.restrict_chat_member(
            update.effective_chat.id,
            target.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=datetime.now(timezone.utc) + timedelta(minutes=minutes),
        )
        await update.effective_message.reply_text(
            f"Muted {target.mention_html()} for {minutes} minute(s).", parse_mode="HTML"
        )
    except Forbidden:
        await update.effective_message.reply_text("I need the 'Restrict users' permission to do that.")
    except TelegramError:
        logger.exception("Could not mute member")
        await update.effective_message.reply_text("I could not mute that member. Check my group permissions.")


async def delete_blocked_reply(message, chat_id: int) -> bool:
    """Remove the original item after its sticker/emoji rule has been stored."""
    try:
        await message.delete()
        return True
    except Forbidden:
        logger.warning("Missing delete-message permission for /blocksticker in chat %s", chat_id)
    except TelegramError:
        logger.exception("Could not delete the /blocksticker source message in chat %s", chat_id)
    return False


async def blocksticker_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Block a sticker pack, Telegram custom emoji, or one normal emoji in this group."""
    if not await require_admin(update, context):
        return
    replied_message = update.effective_message.reply_to_message
    if not replied_message:
        await update.effective_message.reply_text(
            "Reply to a sticker or one emoji, then send /blocksticker."
        )
        return
    sticker = replied_message.sticker
    if sticker and sticker.set_name:
        added = block_sticker_pack(
            update.effective_chat.id, sticker.set_name, update.effective_user.id
        )
        removed = await delete_blocked_reply(replied_message, update.effective_chat.id)
        if not added:
            await update.effective_message.reply_text(
                "That sticker pack is already blocked in this group. "
                + ("The replied sticker was deleted." if removed else "I could not delete the replied sticker.")
            )
            return
        await update.effective_message.reply_text(
            "Sticker pack blocked.\n\n"
            f"Replied sticker: {'deleted' if removed else 'could not be deleted'}\n"
            "Future stickers from this pack will be removed automatically."
        )
        return
    custom_emoji_ids = (
        {sticker.custom_emoji_id} if sticker and sticker.custom_emoji_id else custom_emoji_ids_in_message(replied_message)
    )
    if len(custom_emoji_ids) == 1:
        custom_emoji_id = next(iter(custom_emoji_ids))
        added = block_custom_emoji(
            update.effective_chat.id, custom_emoji_id, update.effective_user.id
        )
        removed = await delete_blocked_reply(replied_message, update.effective_chat.id)
        if not added:
            await update.effective_message.reply_text(
                "That custom emoji is already blocked in this group. "
                + ("The replied item was deleted." if removed else "I could not delete the replied item.")
            )
            return
        await update.effective_message.reply_text(
            "Custom emoji blocked.\n\n"
            f"Replied item: {'deleted' if removed else 'could not be deleted'}\n"
            "Any message containing this custom emoji will be removed automatically."
        )
        return
    if len(custom_emoji_ids) > 1:
        await update.effective_message.reply_text(
            "Reply to a message containing only one custom emoji so I know which one to block."
        )
        return
    emoji = standalone_unicode_emoji(replied_message.text or replied_message.caption)
    if not emoji:
        await update.effective_message.reply_text(
            "Reply to a sticker, one Telegram custom emoji, or one ordinary emoji such as 👍."
        )
        return
    added = block_unicode_emoji(update.effective_chat.id, emoji, update.effective_user.id)
    removed = await delete_blocked_reply(replied_message, update.effective_chat.id)
    if not added:
        await update.effective_message.reply_text(
            "That emoji is already blocked in this group. "
            + ("The replied message was deleted." if removed else "I could not delete the replied message.")
        )
        return
    await update.effective_message.reply_text(
        "Emoji blocked.\n\n"
        f"Replied message: {'deleted' if removed else 'could not be deleted'}\n"
        "Any message containing this emoji will be removed automatically."
    )


async def unmute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /unmute.")
        return
    try:
        await context.bot.restrict_chat_member(
            update.effective_chat.id,
            target.id,
            permissions=ChatPermissions.all_permissions(),
        )
        await update.effective_message.reply_text(f"Unmuted {target.mention_html()}.", parse_mode="HTML")
    except Forbidden:
        await update.effective_message.reply_text("I need the 'Restrict users' permission to do that.")
    except TelegramError:
        logger.exception("Could not unmute member")
        await update.effective_message.reply_text("I could not unmute that member. Check my group permissions.")


async def unban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    if len(context.args) != 1:
        await update.effective_message.reply_text("Use /unban @username.")
        return
    supplied_username = context.args[0]
    if supplied_username.lstrip("@").isdigit():
        user_id = int(supplied_username.lstrip("@"))
    else:
        user_id = banned_member_id_for_username(update.effective_chat.id, supplied_username)
    if not user_id:
        await update.effective_message.reply_text(
            "I could not find a banned member with that username. The member must have had a username when they were banned."
        )
        return
    if is_developer(user_id):
        await update.effective_message.reply_text('The developer account is protected. No changes were made.')
        return
    member = banned_member_record(update.effective_chat.id, user_id)
    member_label = (
        banned_member_label(member)
        if member
        else (
            "that member"
            if supplied_username.lstrip("@").isdigit()
            else f"@{supplied_username.lstrip('@')}"
        )
    )
    try:
        unbanned = await context.bot.unban_chat_member(
            update.effective_chat.id, user_id, only_if_banned=True
        )
        if unbanned:
            mark_banned_member_unbanned(update.effective_chat.id, user_id)
            delivered, fallback_link, detail = await create_and_deliver_rejoin_link(
                update.effective_chat.id, user_id, context
            )
            await quietly_delete_message(update.effective_message)
            await notify_unban_operator(
                update.effective_user.id,
                member_label,
                delivered,
                fallback_link,
                detail,
                context,
            )
        else:
            await update.effective_message.reply_text("No active ban was found for that member.")
    except Forbidden:
        await update.effective_message.reply_text("I need the 'Ban users' permission to do that.")
    except TelegramError:
        logger.exception("Could not unban member")
        await update.effective_message.reply_text("I could not unban that member. Check my group permissions.")


async def banned_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Open the stored active-ban list only for Telegram's actual group owner."""
    if not await require_group_owner(update, context):
        return
    text, markup = banned_dashboard(update.effective_chat.id)
    try:
        await context.bot.send_message(update.effective_user.id, text, reply_markup=markup)
    except TelegramError:
        await update.effective_message.reply_text(
            "I could not open your private banned-members dashboard. Open a private chat with me, tap Start, then try /banned again."
        )
        return
    await quietly_delete_message(update.effective_message)


async def is_owner_for_chat(chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if is_developer(user_id) and is_approved_group(chat_id):
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except TelegramError:
        logger.warning("Could not verify owner status for chat %s", chat_id)
        return False
    return member.status == ChatMemberStatus.OWNER


async def banned_dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    parts = query.data.split(":")
    if len(parts) not in {4, 5} or parts[0] != "banned":
        return
    try:
        chat_id = int(parts[2])
        page = int(parts[-1])
    except ValueError:
        await query.answer("This dashboard control has expired.", show_alert=True)
        return
    if not is_approved_group(chat_id) or not update.effective_user:
        await query.answer("This dashboard is no longer available.", show_alert=True)
        return
    if not await command_allowed_for_user(chat_id, update.effective_user.id, "banned", context):
        await query.answer("Only this group's owner can use this dashboard.", show_alert=True)
        return
    if parts[1] == "page" and len(parts) == 4:
        await query.answer()
        text, markup = banned_dashboard(chat_id, page)
        try:
            await query.edit_message_text(text, reply_markup=markup)
        except BadRequest:
            pass
        return
    if parts[1] != "unban" or len(parts) != 5:
        await query.answer("This dashboard control has expired.", show_alert=True)
        return
    try:
        user_id = int(parts[3])
    except ValueError:
        await query.answer("This member record is invalid.", show_alert=True)
        return
    member = banned_member_record(chat_id, user_id)
    if not member or not member["is_active"]:
        await query.answer("That ban is no longer active.", show_alert=True)
        text, markup = banned_dashboard(chat_id, page)
        try:
            await query.edit_message_text(text, reply_markup=markup)
        except BadRequest:
            pass
        return
    try:
        unbanned = await context.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
    except Forbidden:
        await query.answer("I need the Ban users permission to do that.", show_alert=True)
        return
    except TelegramError:
        logger.exception("Could not unban member from the owner dashboard")
        await query.answer("I could not remove that ban. Check my group permissions.", show_alert=True)
        return
    if not unbanned:
        mark_banned_member_unbanned(chat_id, user_id)
        await query.answer("No active Telegram ban was found. The list was updated.", show_alert=True)
    else:
        mark_banned_member_unbanned(chat_id, user_id)
        delivered, fallback_link, detail = await create_and_deliver_rejoin_link(
            chat_id, user_id, context
        )
        await query.answer("Ban removed. Check this private chat for the return-link status.")
        await notify_unban_operator(
            update.effective_user.id,
            banned_member_label(member),
            delivered,
            fallback_link,
            detail,
            context,
        )
    text, markup = banned_dashboard(chat_id, page)
    try:
        await query.edit_message_text(text, reply_markup=markup)
    except BadRequest:
        pass


async def approve_silent_rejoin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Approve only the unbanned account that uses its private return link."""
    request = update.chat_join_request
    chat = update.effective_chat
    if not request or not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return
    invite = request.invite_link
    invite_link = invite.invite_link if invite else ""
    intended_user_id = silent_rejoin_target_for_link(chat.id, invite_link)
    if not intended_user_id:
        return
    try:
        if request.from_user.id == intended_user_id:
            await context.bot.approve_chat_join_request(chat.id, request.from_user.id)
        else:
            await context.bot.decline_chat_join_request(chat.id, request.from_user.id)
    except TelegramError:
        logger.warning("Could not process a private rejoin request in chat %s", chat.id)


def forget_group_runtime_records(chat_id: int) -> None:
    record_reset_epochs[chat_id] += 1
    for store in (message_windows, low_value_spam_windows, low_value_spam_warnings, text_spam_windows, flood_notices, minute_spam_windows, minute_spam_notices):
        for key in list(store):
            if key[0] == chat_id:
                store.pop(key, None)
    join_windows.pop(chat_id, None)
    raid_notices.pop(chat_id, None)
    clear_group_memory(chat_id)


async def reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete the owner's group command and request confirmation only in private."""
    if not is_group(update) or not is_approved_group(update.effective_chat.id) or not await is_group_owner(update, context):
        return
    owner_id, chat_id = update.effective_user.id, update.effective_chat.id
    try:
        await update.effective_message.delete()
    except TelegramError:
        await send_private_admin_message(owner_id, "Reset was not started. Give the bot Delete messages permission so /reset can remain private.", context)
        return
    for token, request in list(pending_group_resets.items()):
        if request["expires_at"] <= time.monotonic() or request["chat_id"] == chat_id:
            pending_group_resets.pop(token, None)
    token = secrets.token_urlsafe(16)
    pending_group_resets[token] = {"chat_id": chat_id, "owner_id": owner_id, "expires_at": time.monotonic() + 600,
                                   "epoch": record_reset_epochs[chat_id]}
    try:
        await context.bot.send_message(
            owner_id,
            "RESET GROUP RECORDS\n" + (update.effective_chat.title or str(chat_id)) + "\n\n"
            "All members start at zero: coins, message counts, claims/streaks, referrals, games, warnings, reports and stored conversation history.\n\n"
            "Rules, filters, permissions, existing referral links and banned-member records are kept. Telegram messages, bans and mutes are not changed.\n"
            "Resolve open cashouts first. Closed cashout records are retained for financial audit.\n"
            "A local recovery backup is saved first. Nothing is announced in the group.\n\n"
            "Confirm within 10 minutes. Only this group's current owner can proceed.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Confirm reset to zero", callback_data=f"reset:{token}:confirm")],
                [InlineKeyboardButton("Cancel", callback_data=f"reset:{token}:cancel")],
            ]),
        )
    except TelegramError:
        pending_group_resets.pop(token, None)
        logger.warning("Owner must start the bot privately before /reset; no group records were changed in %s", chat_id)


async def reset_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "reset" or parts[2] not in {"confirm", "cancel"}:
        await query.answer("Invalid reset control.", show_alert=True)
        return
    request = pending_group_resets.get(parts[1])
    if not request or request["expires_at"] <= time.monotonic():
        pending_group_resets.pop(parts[1], None)
        await query.answer("Confirmation expired. Use /reset again.", show_alert=True)
        return
    chat_id = request["chat_id"]
    if (not update.effective_user or not update.effective_chat or update.effective_chat.type != ChatType.PRIVATE
            or update.effective_chat.id != request["owner_id"] or update.effective_user.id != request["owner_id"]
            or not is_approved_group(chat_id) or not await is_owner_for_chat(chat_id, request["owner_id"], context)):
        await query.answer("Only this group's current owner can confirm privately.", show_alert=True)
        return
    if parts[2] == "cancel":
        pending_group_resets.pop(parts[1], None)
        await query.answer("Cancelled")
        await query.edit_message_text("Reset cancelled. No records were changed.")
        return
    await query.answer("Checking reset")
    if chat_id in active_purges:
        await query.edit_message_text("Wait for the current message deletion to finish, then use /reset again.")
        pending_group_resets.pop(parts[1], None)
        return
    claimed = pending_group_resets.pop(parts[1], None)
    if claimed is not request or request["expires_at"] <= time.monotonic() or request["epoch"] != record_reset_epochs[chat_id]:
        await query.edit_message_text("This confirmation was already used or expired. Use /reset again if needed.")
        return
    try:
        count, backup_path = reset_group_records(DB_PATH, chat_id, request["owner_id"])
    except PendingCashoutsError as error:
        await query.edit_message_text(str(error) + " No records were changed.")
        return
    except (OSError, sqlite3.Error, TypeError, ValueError):
        logger.exception("Group record reset failed for %s", chat_id)
        await query.edit_message_text("Reset failed. No reset was committed. Check the bot logs and use /reset again.")
        return
    forget_group_runtime_records(chat_id)
    logger.info("Owner %s reset %s records in group %s; recovery backup: %s", request["owner_id"], count, chat_id, backup_path)
    await query.edit_message_text("Reset complete. All member records start from zero.\nNo group announcement was sent.\n"
                                  "Settings and Telegram messages/restrictions are unchanged.\nA recovery backup was saved locally.")


async def erase_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Let Telegram's actual group owner reset one replied member's stored bot state."""
    if not await require_group_owner(update, context):
        return
    target = replied_user(update)
    if target and not await member_control_allowed(update, context, target):
        return
    if not target:
        await update.effective_message.reply_text("Reply to a member, then send /erase.")
        return
    if target.is_bot:
        await update.effective_message.reply_text("Bots cannot be reset with this command.")
        return
    try:
        erased_count = erase_member_records(update.effective_chat.id, target.id)
    except PendingCashoutsError as error:
        await send_private_admin_message(update.effective_user.id, str(error) + " No records were erased.", context)
        return
    mute_result = "No active mute was found."
    try:
        membership = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if membership.status == ChatMemberStatus.RESTRICTED:
            await context.bot.restrict_chat_member(
                update.effective_chat.id,
                target.id,
                permissions=ChatPermissions.all_permissions(),
            )
            mute_result = "Any active mute was removed."
    except Forbidden:
        mute_result = "The data was erased, but I need Restrict members permission to remove an active mute."
    except TelegramError:
        mute_result = "The data was erased, but I could not check or remove an active mute."
    await update.effective_message.reply_text(
        f"{target.mention_html()} was reset as a new member.\n\n"
        "Erased: points, claims, activity/messages, games, referrals, warnings, reports, and bot history.\n"
        f"{mute_result}\n\n"
        "Existing Telegram chat messages were not deleted.",
        parse_mode="HTML",
    )
    logger.info(
        "Group owner %s erased %s stored member records for user %s in chat %s",
        update.effective_user.id,
        erased_count,
        target.id,
        update.effective_chat.id,
    )


async def finish_purge(
    status_message, chat_id: int, message_ids: list[int], context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Delete the locally tracked messages in bulk without blocking new bot updates."""
    processed = 0
    failed = 0
    permission_error = False
    try:
        for start in range(0, len(message_ids), PURGE_BATCH_SIZE):
            batch = message_ids[start : start + PURGE_BATCH_SIZE]
            try:
                await context.bot.delete_messages(chat_id, batch)
            except Forbidden:
                permission_error = True
                failed += len(batch)
                break
            except TelegramError:
                # If a batch is rejected, try individual items so one undeletable
                # service/old message does not prevent the rest of the purge.
                for message_id in batch:
                    try:
                        await context.bot.delete_message(chat_id, message_id)
                    except TelegramError:
                        failed += 1
                    else:
                        forget_tracked_messages(chat_id, [message_id])
                        processed += 1
            else:
                forget_tracked_messages(chat_id, batch)
                processed += len(batch)
            await asyncio.sleep(0.05)
    finally:
        active_purges.discard(chat_id)
    result = f"Purge complete. Processed {processed} message(s) newer than the replied message."
    if failed:
        result += f" {failed} item(s) could not be deleted and were left untouched."
    if permission_error:
        result += " The bot needs Delete messages permission to continue."
    try:
        await status_message.edit_text(result)
    except TelegramError:
        try:
            await context.bot.send_message(chat_id, result)
        except TelegramError:
            logger.warning("Could not post purge completion status in chat %s", chat_id)


async def purge_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Owner-only purge of all tracked items below a replied message."""
    if not await require_group_owner(update, context):
        return
    replied_message = update.effective_message.reply_to_message
    if not replied_message:
        await update.effective_message.reply_text(
            "Reply to a message, then send /purge. Messages newer than that message will be removed."
        )
        return
    chat_id = update.effective_chat.id
    if chat_id in active_purges:
        await update.effective_message.reply_text("A purge is already running in this group.")
        return
    message_ids = tracked_message_ids_below(chat_id, replied_message.message_id)
    if not message_ids:
        await update.effective_message.reply_text(
            "There are no later messages tracked by the bot to purge."
        )
        return
    active_purges.add(chat_id)
    status_message = await update.effective_message.reply_text(
        f"Purge started. Removing {len(message_ids)} tracked message(s) below the replied message."
    )
    context.application.create_task(
        finish_purge(status_message, chat_id, message_ids, context), update=update
    )


async def clear_delete_request(method, *args) -> None:
    """Respect Telegram rate limits and retry only the same deletion request."""
    for attempt in range(3):
        try:
            await method(*args)
            return
        except RetryAfter as error:
            if attempt == 2:
                raise
            delay = error.retry_after
            seconds = delay.total_seconds() if isinstance(delay, timedelta) else float(delay)
            await asyncio.sleep(seconds + 0.1)


async def finish_clear(
    chat_id: int, boundary_message_id: int, owner_id: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Attempt every earlier ID, including messages absent from the local index."""
    failed = 0
    stopped = False
    try:
        # Work backwards in small batches, without allocating the entire chat history.
        for upper in range(boundary_message_id - 1, 0, -PURGE_BATCH_SIZE):
            batch = list(range(upper, max(0, upper - PURGE_BATCH_SIZE), -1))
            try:
                await clear_delete_request(context.bot.delete_messages, chat_id, batch)
            except (Forbidden, RetryAfter):
                stopped = True
                break
            except TelegramError:
                # One old/service message must not prevent deleting other recent items.
                for message_id in batch:
                    try:
                        await clear_delete_request(context.bot.delete_message, chat_id, message_id)
                    except (Forbidden, RetryAfter):
                        stopped = True
                        break
                    except BadRequest as error:
                        if "message to delete not found" not in str(error).casefold():
                            failed += 1
                    except TelegramError:
                        failed += 1
                    else:
                        forget_tracked_messages(chat_id, [message_id])
                if stopped:
                    break
            else:
                # Bulk deletion skips missing IDs, so never claim an exact deleted count.
                forget_tracked_messages(chat_id, batch)
            await asyncio.sleep(0.05)
    except Exception:
        logger.exception("Clear interrupted in chat %s", chat_id)
        stopped = True
    finally:
        active_purges.discard(chat_id)

    result = (
        f"CLEAR {'INTERRUPTED' if stopped else 'FINISHED'}\n"
        f"Group ID: {chat_id}\n"
        f"Attempted removal of messages above message #{boundary_message_id}.\n"
        "The replied message and later messages were kept.\n"
        "Telegram can retain messages older than 48 hours and certain service messages."
    )
    if failed:
        result += f"\nTelegram rejected {failed} message deletion request(s)."
    if stopped:
        result += "\nCheck the bot's Delete messages permission or try again after Telegram's rate limit ends."
    await send_private_admin_message(owner_id, result, context)


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Only Telegram's actual group owner may clear messages above a reply."""
    if not is_group(update) or not is_approved_group(update.effective_chat.id):
        return
    if not await is_group_owner(update, context) and not await delegated_command_allowed(update, context):
        return
    chat_id = update.effective_chat.id
    owner_id = update.effective_user.id
    message = update.effective_message
    boundary = message.reply_to_message
    if not boundary:
        await quietly_delete_message(message)
        await send_private_admin_message(
            owner_id, "Reply to the message you want to keep, then send /clear in the group.", context
        )
        return
    if chat_id in active_purges:
        await quietly_delete_message(message)
        await send_private_admin_message(owner_id, "A clear or purge is already running in this group.", context)
        return
    try:
        membership = await context.bot.get_chat_member(chat_id, context.bot.id)
        if membership.status != ChatMemberStatus.OWNER and not getattr(membership, "can_delete_messages", False):
            await send_private_admin_message(owner_id, "The bot needs Delete messages permission to use /clear.", context)
            return
        # Delete the command itself; no progress or completion message is posted in the group.
        await message.delete()
    except TelegramError:
        await send_private_admin_message(owner_id, "Clear could not start. Check the bot's Delete messages permission.", context)
        return
    active_purges.add(chat_id)
    try:
        context.application.create_task(
            finish_clear(chat_id, boundary.message_id, owner_id, context), update=update
        )
    except Exception:
        active_purges.discard(chat_id)
        raise


async def blockaz_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    term = command_argument(context)
    try:
        added = add_term(DB_PATH, update.effective_chat.id, term, update.effective_user.id)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await update.effective_message.reply_text(
        ("Banned word/phrase added: " if added else "Already blocked: ") + term +
        "\nMatching messages are deleted only. No notices, warnings or automatic mutes."
    )


async def enforce_blockaz(message, chat_id, user, context):
    term = match_term(DB_PATH, chat_id, message.text or message.caption or "")
    if not term:
        return False
    try:
        await message.delete()
    except TelegramError:
        logger.warning("Could not delete /blockaz message in %s; check Delete messages permission", chat_id)
        return True
    record_participation(chat_id, user.id, user.full_name, user.username, countable=False)
    return True


async def addword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    word = command_argument(context)
    if not word or len(word) > 100:
        await update.effective_message.reply_text("Usage: /addword <word or phrase up to 100 characters>")
    elif add_word(update.effective_chat.id, word):
        await update.effective_message.reply_text(f"Added “{word}” to this group's blocked words.")
    else:
        await update.effective_message.reply_text("That word or phrase is already blocked.")


async def removeword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    word = command_argument(context)
    if not word:
        await update.effective_message.reply_text("Usage: /removeword <word or phrase>")
    elif remove_word(update.effective_chat.id, word):
        await update.effective_message.reply_text(f"Removed “{word}” from this group's blocked words.")
    else:
        await update.effective_message.reply_text("That word or phrase is not on this group's list.")


async def words(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    words_for_group = blocked_words(update.effective_chat.id)
    if words_for_group:
        await update.effective_message.reply_text("Blocked words:\n• " + "\n• ".join(words_for_group))
    else:
        await update.effective_message.reply_text("No blocked words are configured for this group.")


async def filter_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    if len(context.args) != 1 or context.args[0].casefold() not in {"on", "off"}:
        await update.effective_message.reply_text("Usage: /filter on or /filter off")
        return
    enabled = context.args[0].casefold() == "on"
    save_filter_state(update.effective_chat.id, enabled)
    await update.effective_message.reply_text(
        f"Bad-word filtering is now {'on' if enabled else 'off'} for this group."
    )


async def promote_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat,user,message=update.effective_chat,update.effective_user,update.effective_message
    if not chat or chat.type not in GROUP_TYPES or not user or not message:return
    if not is_approved_group(chat.id) or not await command_allowed_for_user(chat.id,user.id,'promote',context):
        return
    import scheduled_promotions as promotions
    try:terms=promotions.parse(message.text)
    except ValueError as error:
        await message.reply_text(str(error),parse_mode=None);return
    if terms is None:
        stopped=promotions.stop(DB_PATH,chat.id)
        await message.reply_text('Promotion stopped for this group.' if stopped else 'No promotion is running in this group.')
    else:
        content,minutes=terms
        promotions.save(DB_PATH,chat.id,user.id,content,minutes)
        await message.reply_text(f'Promotion scheduled every {minutes} minute(s). First post in {minutes} minute(s). This replaces any previous promotion in this group.\nStop with /promote off.',parse_mode=None)


def broadcast_database():
    with database() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS broadcast_channels (group_id INTEGER PRIMARY KEY,channel_id INTEGER NOT NULL,configured_by INTEGER NOT NULL)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS shared_broadcast_requests "
            "(id TEXT PRIMARY KEY,group_id INTEGER,channel_id INTEGER,expires REAL,"
            "status TEXT NOT NULL,submitted_by INTEGER)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS shared_broadcast_prompts "
            "(user_id INTEGER,prompt_id INTEGER,request_id TEXT,PRIMARY KEY(user_id,prompt_id))"
        )

def remember_broadcast_delivery(group_id, channel_id, channel_message_id, group_message_id):
    with database() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS broadcast_deliveries "
            "(group_id INTEGER, channel_id INTEGER, channel_message_id INTEGER, group_message_id INTEGER, "
            "expires REAL, PRIMARY KEY(group_id,channel_id,channel_message_id))"
        )
        connection.execute("DELETE FROM broadcast_deliveries WHERE expires<=?", (time.time(),))
        connection.execute("INSERT OR REPLACE INTO broadcast_deliveries VALUES (?,?,?,?,?)",
                           (group_id,channel_id,channel_message_id,group_message_id,time.time()+86400))


async def deduplicate_broadcast_forward(update, context):
    message, chat = update.effective_message, update.effective_chat
    if not message or not chat or not getattr(message,"is_automatic_forward",False):
        return
    origin = getattr(message,"forward_origin",None)
    channel = getattr(origin,"chat",None)
    channel_message_id = getattr(origin,"message_id",None)
    if not channel or not channel_message_id:
        return
    with database() as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='broadcast_deliveries'").fetchone():
            return
        row = connection.execute(
            "SELECT group_message_id FROM broadcast_deliveries "
            "WHERE group_id=? AND channel_id=? AND channel_message_id=? AND expires>?",
            (chat.id,channel.id,channel_message_id,time.time()),
        ).fetchone()
    if not row:
        return
    try:
        if row[0] != message.message_id:
            await context.bot.delete_message(chat.id,row[0])
        with database() as connection:
            connection.execute("DELETE FROM broadcast_deliveries WHERE group_id=? AND channel_id=? AND channel_message_id=?",
                               (chat.id,channel.id,channel_message_id))
    except TelegramError:
        logger.warning("Could not remove duplicate broadcast in group %s",chat.id)
    raise ApplicationHandlerStop

async def broadcast_destinations(telegram_bot, group_id):
    broadcast_database()
    group = await telegram_bot.get_chat(group_id)
    with database() as connection:
        row=connection.execute("SELECT channel_id FROM broadcast_channels WHERE group_id=?",(group_id,)).fetchone()
    if group.type not in GROUP_TYPES or not row:
        raise ValueError("Choose a broadcast channel privately: /broadcastchannel GROUP_ID @channelusername (or channel ID). Telegram Discussion linking is not needed.")
    channel_id = row[0]
    channel = await telegram_bot.get_chat(channel_id)
    if channel.type != ChatType.CHANNEL:
        raise ValueError("The saved broadcast destination is not a channel. Nothing was posted.")
    if getattr(channel,"linked_chat_id",None) or getattr(group,"linked_chat_id",None):
        raise ValueError("Unlink Discussion in Telegram first so these announcements cannot be automatically forwarded between chats. Nothing was posted.")
    membership = await telegram_bot.get_chat_member(channel_id, telegram_bot.id)
    if membership.status != ChatMemberStatus.ADMINISTRATOR or not getattr(membership, "can_post_messages", False):
        raise ValueError("Make me an administrator in the broadcast channel with Post messages permission first.")
    return group, channel


async def broadcastchannel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat,user,message=update.effective_chat,update.effective_user,update.effective_message
    if not chat or chat.type!=ChatType.PRIVATE or not user or not message:
        if message:await quietly_delete_message(message)
        return
    args=getattr(context,"args",[]) or []
    if len(args)!=2 or not re.fullmatch(r"-\d+",args[0]) or not re.fullmatch(r"(?:-\d+|@[A-Za-z0-9_]{5,32}|off)",args[1]):
        await message.reply_text("Private setup: /broadcastchannel GROUP_ID @channelusername\nFor a private channel use its numeric ID. To remove it: /broadcastchannel GROUP_ID off")
        return
    group_id=int(args[0])
    if not is_approved_group(group_id) or not await is_owner_for_chat(group_id,user.id,context):
        await message.reply_text("Only the current group owner or developer can change its broadcast channel.")
        return
    broadcast_database()
    if args[1]=="off":
        with database() as connection:
            connection.execute("DELETE FROM broadcast_channels WHERE group_id=?",(group_id,))
            connection.execute("UPDATE shared_broadcast_requests SET status='cancelled' WHERE group_id=? AND status='open'",(group_id,))
        await message.reply_text("Broadcast channel removed. Open requests cancelled. Telegram settings were not changed.")
        return
    try:
        group=await context.bot.get_chat(group_id)
        channel=await context.bot.get_chat(int(args[1]) if args[1].startswith('-') else args[1])
        if group.type not in GROUP_TYPES or channel.type!=ChatType.CHANNEL:
            raise ValueError("Choose a group and a channel, not two groups.")
        if getattr(group,"linked_chat_id",None) or getattr(channel,"linked_chat_id",None):
            raise ValueError("Remove the Discussion link in Telegram first. No settings were changed.")
        if not is_developer(user.id):
            actor=await context.bot.get_chat_member(channel.id,user.id)
            if actor.status not in ADMIN_STATUSES:raise ValueError("You must also be an administrator or owner of that channel.")
        membership=await context.bot.get_chat_member(channel.id,context.bot.id)
        if membership.status!=ChatMemberStatus.ADMINISTRATOR or not getattr(membership,"can_post_messages",False):
            raise ValueError("Add the bot as a channel administrator with Post messages permission first.")
        with database() as connection:
            connection.execute("INSERT OR REPLACE INTO broadcast_channels VALUES(?,?,?)",(group_id,channel.id,user.id))
            connection.execute("UPDATE shared_broadcast_requests SET status='cancelled' WHERE group_id=? AND status='open'",(group_id,))
        await message.reply_text("Broadcast channel saved privately. No Discussion link was created. Send /broadcast in your group to begin. Open older requests were cancelled.")
    except (ValueError,TelegramError) as error:
        await message.reply_text(str(error) if isinstance(error,ValueError) else "Cannot verify channel access. Check the channel ID and bot administrator permissions. Nothing was changed.",parse_mode=None)


async def send_shared_broadcast_prompt(request_id, group, user_id, context):
    from telegram import ForceReply
    try:
        prompt = await context.bot.send_message(
            user_id,
            f"BROADCAST ANNOUNCEMENT\n\nGroup: {group.title or group.id}\n\n"
            "Reply to THIS request with one announcement. The bot posts separate copies in the group and its privately configured channel, without forwarding headers. "
            "Both the owner and developer are invited; the FIRST valid reply is used. "
            "The other request then closes. Text formatting and supported attachments are kept.\n\n"
            "Expires in 15 minutes. Reply /cancelbroadcast to cancel this request.",
            parse_mode=None,
            reply_markup=ForceReply(selective=True,input_field_placeholder="Announcement to send separately"),
        )
    except TelegramError:
        logger.warning("Private broadcast request could not reach recipient %s for group %s",user_id,group.id)
        return False
    with database() as connection:
        connection.execute("INSERT OR REPLACE INTO shared_broadcast_prompts VALUES(?,?,?)",
                           (user_id,prompt.message_id,request_id))
    return True


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or chat.type not in GROUP_TYPES or not message:
        return
    await quietly_delete_message(message)
    if not user or not is_approved_group(chat.id) or not await command_allowed_for_user(chat.id,user.id,"broadcast",context):
        return
    broadcast_database()
    request_id = secrets.token_urlsafe(18)
    with database() as connection:
        connection.execute("INSERT INTO shared_broadcast_requests VALUES(?,?,?,?,?,NULL)",
                           (request_id,chat.id,0,time.time()+900,"open"))
    recipients = {developer_id()}
    try:
        admins = await context.bot.get_chat_administrators(chat.id)
        recipients.update(entry.user.id for entry in admins if entry.status == ChatMemberStatus.OWNER and not entry.user.is_bot)
    except TelegramError:
        logger.warning("Could not find the group owner for broadcast in %s",chat.id)
        if await is_owner_for_chat(chat.id,user.id,context) and not is_developer(user.id):
            recipients.add(user.id)
    # Absolutely no group acknowledgements, fallback buttons or error notices.
    for recipient in sorted(recipients):
        await send_shared_broadcast_prompt(request_id,chat,recipient,context)
    try:
        _, channel = await broadcast_destinations(context.bot,chat.id)
        with database() as connection:
            connection.execute("UPDATE shared_broadcast_requests SET channel_id=? WHERE id=? AND status='open'",
                               (channel.id,request_id))
    except (ValueError,TelegramError) as error:
        notice = str(error) if isinstance(error,ValueError) else "Broadcast channel access could not be verified."
        for recipient in recipients:
            await send_private_admin_message(recipient,"Broadcast setup: "+notice+
                                             "\nFix setup, then reply to the private request. Nothing has been posted.",context)


async def broadcast_start_link(update, context) -> bool:
    args = getattr(context,"args",None) or []
    if update.effective_chat.type != ChatType.PRIVATE or not args or not args[0].startswith("broadcast_"):
        return False
    match = re.fullmatch(r"broadcast_(-\d+)",args[0])
    if not match:
        await update.effective_message.reply_text("Invalid broadcast link.")
        return True
    group_id = int(match.group(1))
    if not is_approved_group(group_id) or not await is_owner_for_chat(group_id,update.effective_user.id,context):
        await update.effective_message.reply_text("Only the current group owner or developer can supply this announcement.")
        return True
    broadcast_database()
    with database() as connection:
        request = connection.execute(
            "SELECT id FROM shared_broadcast_requests WHERE group_id=? AND status='open' AND expires>? ORDER BY expires DESC LIMIT 1",
            (group_id,time.time()),
        ).fetchone()
    if not request:
        await update.effective_message.reply_text("No active broadcast request. Ask staff to send /broadcast in the group.")
        return True
    try:
        group = await context.bot.get_chat(group_id)
        await send_shared_broadcast_prompt(request[0],group,update.effective_user.id,context)
    except TelegramError:
        await update.effective_message.reply_text("The group could not be verified. Please try again later.")
    return True


async def private_broadcast_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or chat.type != ChatType.PRIVATE or not user or not message or chat.id != user.id:
        return
    command = (message.text or "").split(" ",1)[0].split("@",1)[0].lower()
    replied = getattr(message,"reply_to_message",None)
    broadcast_database()
    with database() as connection:
        connection.row_factory = sqlite3.Row
        base = ("SELECT r.* FROM shared_broadcast_requests r JOIN shared_broadcast_prompts p ON p.request_id=r.id WHERE p.user_id=?")
        if replied:
            row = connection.execute(base+" AND p.prompt_id=?",(user.id,replied.message_id)).fetchone()
        elif command == "/cancelbroadcast":
            row = connection.execute(base+" AND r.status='open' ORDER BY r.expires DESC LIMIT 1",(user.id,)).fetchone()
        else:
            return
        request = dict(row) if row else None
    if not request:
        return
    if request["status"] != "open":
        await message.reply_text("This request is already handled or cancelled. No second announcement will be posted.")
        raise ApplicationHandlerStop
    if not is_approved_group(request["group_id"]) or not await is_owner_for_chat(request["group_id"],user.id,context):
        await message.reply_text("Only the current owner or developer can submit this announcement. Nothing was posted.")
        raise ApplicationHandlerStop
    if command == "/cancelbroadcast" or request["expires"] <= time.time():
        with database() as connection:
            connection.execute("UPDATE shared_broadcast_requests SET status='cancelled' WHERE id=? AND status='open'",(request["id"],))
        await message.reply_text("Broadcast cancelled or expired. Nothing was posted.")
        raise ApplicationHandlerStop
    if not any(getattr(message,name,None) for name in (
        "text","photo","video","animation","document","audio","voice","video_note","sticker","poll"
    )) or getattr(message,"media_group_id",None):
        await message.reply_text("Reply with one text message or supported attachment, not an album.")
        raise ApplicationHandlerStop
    group_id, channel_id = request["group_id"], request["channel_id"]
    try:
        _, channel = await broadcast_destinations(context.bot,group_id)
        if channel_id and channel_id != channel.id:
            raise ValueError("The broadcast channel changed. Ask staff to create a new /broadcast request.")
        channel_id = channel.id
    except (ValueError,TelegramError) as error:
        await message.reply_text(str(error) if isinstance(error,ValueError) else
                                 "Broadcast channel posting access could not be verified. Nothing was posted.",parse_mode=None)
        raise ApplicationHandlerStop
    # One shared atomic claim across BOTH recipients, duplicate updates and restarts.
    with database() as connection:
        claimed = connection.execute(
            "UPDATE shared_broadcast_requests SET status='sending',submitted_by=?,channel_id=? "
            "WHERE id=? AND status='open' AND expires>?",
            (user.id,channel_id,request["id"],time.time()),
        )
        won = claimed.rowcount == 1
    if not won:
        await message.reply_text("Another reply already claimed this request. No second announcement will be posted.")
        raise ApplicationHandlerStop
    delivered, results = {}, []
    for destination, label in ((group_id,"Group"),(channel_id,"Channel")):
        try:
            sent = await context.bot.copy_message(chat_id=destination,from_chat_id=chat.id,message_id=message.message_id)
            results.append(label+(": posted." if sent else ": NOT confirmed."))
            if sent:
                delivered[destination] = sent.message_id
        except TelegramError:
            logger.warning("Shared broadcast delivery failed to %s",destination)
            results.append(label+": FAILED. Check posting permissions.")
    if group_id in delivered and channel_id in delivered:
        remember_broadcast_delivery(group_id,channel_id,delivered[channel_id],delivered[group_id])
    with database() as connection:
        connection.execute("UPDATE shared_broadcast_requests SET status='done' WHERE id=?",(request["id"],))
        recipients = [row[0] for row in connection.execute(
            "SELECT DISTINCT user_id FROM shared_broadcast_prompts WHERE request_id=?",(request["id"],))]
    result_text = "BROADCAST RESULT\n\n"+"\n".join(results)+"\n\nRequest closed. No automatic retries or second announcement."
    await message.reply_text(result_text,parse_mode=None)
    for recipient in recipients:
        if recipient != user.id:
            await send_private_admin_message(recipient,result_text,context)
    raise ApplicationHandlerStop

def rules_edit_database():
    """Create durable private prompts without changing existing rules."""
    with database() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS pending_rules_edits "
            "(user_id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, prompt_id INTEGER NOT NULL, expires REAL NOT NULL)"
        )


async def setrules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from telegram import ForceReply
    chat, user = update.effective_chat, update.effective_user
    if not chat or chat.type not in GROUP_TYPES or not user or not is_approved_group(chat.id):
        await update.effective_message.reply_text("Send /setrules inside the group whose rules you want to replace.")
        return
    await quietly_delete_message(update.effective_message)
    if not await is_owner_for_chat(chat.id, user.id, context):
        await send_private_admin_message(user.id, "Only this group's owner or the developer can replace its rules.", context)
        return
    ensure_group(chat.id)
    rules_edit_database()
    try:
        prompt = await context.bot.send_message(
            user.id,
            f"UPDATE GROUP RULES\n\nGroup: {chat.title or chat.id}\nGroup ID: {chat.id}\n\n"
            "Reply to this message with the complete new rules (up to 3,500 characters). "
            "Your reply will replace all existing rules for this group, not append to them.\n\n"
            "This request expires in 15 minutes. Use /cancelrules to cancel.",
            reply_markup=ForceReply(selective=True, input_field_placeholder="Type the complete new group rules"),
            parse_mode=None,
        )
    except TelegramError:
        await context.bot.send_message(
            chat.id, "Owner/developer: open the bot privately, press Start, then send /setrules in this group again. Existing rules are unchanged."
        )
        return
    with database() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO pending_rules_edits VALUES (?,?,?,?)",
            (user.id, chat.id, prompt.message_id, time.time() + 900),
        )


async def private_rules_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or chat.type != ChatType.PRIVATE or not user or not message:
        return
    text = message.text or ""
    command = text.split(" ", 1)[0].split("@", 1)[0].lower()
    if command.startswith("/") and command != "/cancelrules":
        return
    rules_edit_database()
    with database() as connection:
        request = connection.execute(
            "SELECT chat_id,prompt_id,expires FROM pending_rules_edits WHERE user_id=?", (user.id,)
        ).fetchone()
    if not request:
        return
    group_id, prompt_id, expires = request
    if command == "/cancelrules" or expires <= time.time():
        with database() as connection:
            connection.execute("DELETE FROM pending_rules_edits WHERE user_id=?", (user.id,))
        await message.reply_text("Rules update cancelled. Existing rules are unchanged." if command == "/cancelrules" else
                                 "This request expired. Send /setrules in the group again. Existing rules are unchanged.")
        raise ApplicationHandlerStop
    replied = getattr(message, "reply_to_message", None)
    if not replied or replied.message_id != prompt_id:
        return
    if not is_approved_group(group_id) or not await is_owner_for_chat(group_id, user.id, context):
        with database() as connection:
            connection.execute("DELETE FROM pending_rules_edits WHERE user_id=?", (user.id,))
        await message.reply_text("You no longer have permission to update this group's rules. No rules were changed.")
        raise ApplicationHandlerStop
    rules = text.strip()
    if not rules or len(rules) > 3500:
        await message.reply_text("Reply to the original request with text containing 1–3,500 characters. Existing rules are unchanged.")
        raise ApplicationHandlerStop
    # Consume exactly this prompt and replace only its bound group's rules in one transaction.
    with database() as connection:
        claimed = connection.execute(
            "DELETE FROM pending_rules_edits WHERE user_id=? AND chat_id=? AND prompt_id=? AND expires>?",
            (user.id, group_id, prompt_id, time.time()),
        )
        if claimed.rowcount != 1:
            raise ApplicationHandlerStop
        connection.execute("UPDATE group_settings SET rules=? WHERE chat_id=?", (rules, group_id))
    await message.reply_text("✅ Rules replaced. Members will now see the new rules when they use /rules.", parse_mode=None)
    raise ApplicationHandlerStop

async def safety_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, feature: str, title: str, description: str
) -> None:
    if not await require_admin(update, context):
        return
    argument = context.args[0].casefold() if len(context.args) == 1 else "status"
    if argument not in {"on", "off", "status"}:
        await update.effective_message.reply_text(f"Use /{feature} on, /{feature} off, or /{feature} status.")
        return
    if argument in {"on", "off"}:
        save_safety_feature(update.effective_chat.id, feature, argument == "on")
    enabled = safety_feature_enabled(update.effective_chat.id, feature)
    await update.effective_message.reply_text(
        f"{title}: {'active' if enabled else 'paused'}.\n\n{description}"
    )


async def antiflood_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await safety_command(
        update,
        context,
        "antiflood",
        "Anti-flood",
        f"When active, excess non-admin messages over {FLOOD_MESSAGE_LIMIT} in {FLOOD_WINDOW_SECONDS} seconds are removed. It never auto-bans members.",
    )


async def antiraid_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await safety_command(
        update,
        context,
        "antiraid",
        "Anti-raid",
        f"When active, the bot alerts the group if more than {RAID_JOIN_LIMIT} accounts join within {RAID_WINDOW_SECONDS} seconds. It never auto-bans members.",
    )


async def cleanservice_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Enable service cleanup and remove only known recent service notices."""
    if not await require_admin(update, context):
        return
    chat_id = update.effective_chat.id
    argument = context.args[0].lower() if len(context.args) == 1 else ("on" if not context.args else "invalid")
    if argument not in {"on", "off", "status"}:
        await update.effective_message.reply_text("Use /cleanservice on, off, or status.")
        return
    if argument != "status":
        save_safety_feature(chat_id, "cleanservice", argument == "on")
    removed = 0
    if argument == "on":
        replied = update.effective_message.reply_to_message
        if replied and filters.StatusUpdate.ALL.filter(replied):
            with database() as connection:
                connection.execute("INSERT OR IGNORE INTO service_messages VALUES(?,?,?)", (chat_id, replied.message_id, int(replied.date.timestamp())))
        with database() as connection:
            records = connection.execute("SELECT message_id FROM service_messages WHERE chat_id=? AND sent_at>?", (chat_id, int(time.time()) - 48 * 3600)).fetchall()
        for (message_id,) in records:
            try:
                await context.bot.delete_message(chat_id, message_id)
            except TelegramError:
                continue
            with database() as connection:
                connection.execute("DELETE FROM service_messages WHERE chat_id=? AND message_id=?", (chat_id, message_id))
            removed += 1
    enabled = safety_feature_enabled(chat_id, "cleanservice")
    await update.effective_message.reply_text(f"Service cleanup: {'active' if enabled else 'paused'}. Removed {removed} notice(s). Only service notices received by the bot or replied to can be cleaned; Telegram limits deletion to 48 hours.")


async def clean_new_service_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat = update.effective_message, update.effective_chat
    if not message or not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return
    with database() as connection:
        connection.execute("DELETE FROM service_messages WHERE sent_at<=?", (int(time.time()) - 48 * 3600,))
        connection.execute("INSERT OR IGNORE INTO service_messages VALUES(?,?,?)", (chat.id, message.message_id, int(message.date.timestamp())))
    if safety_feature_enabled(chat.id, "cleanservice"):
        try:
            await message.delete()
        except TelegramError:
            logger.debug("Unable to delete service notice in %s", chat.id)
        else:
            with database() as connection:
                connection.execute("DELETE FROM service_messages WHERE chat_id=? AND message_id=?", (chat.id, message.message_id))


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    chat_id = update.effective_chat.id
    await update.effective_message.reply_text(
        f"Bad-word filter: {'on' if filter_enabled(chat_id) else 'off'}\n"
        f"Blocked words/phrases: {len(blocked_words(chat_id))}\n"
        f"AI assistant & review: {'on' if ai_enabled(chat_id) else 'off'}\n"
        f"Member-visible rules: {'custom' if group_rules(chat_id) != DEFAULT_GROUP_RULES else 'default'}"
    )


async def edit_panel(query, text: str, keyboard: InlineKeyboardMarkup) -> None:
    try:
        await query.edit_message_text(text, reply_markup=keyboard)
    except BadRequest as error:
        if "Message is not modified" not in str(error):
            raise


async def panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not isinstance(query.data, str):
        return
    if not is_group(update):
        await query.answer("Panels can only be used in a group.", show_alert=True)
        return

    data = query.data
    admin = await is_admin(update, context)
    admin_actions = {
        "panel:admin",
        "panel:filter_status",
        "panel:filter_toggle",
        "panel:words",
        "panel:admin_commands",
        "panel:transfer_help",
        "panel:ai_controls",
    }
    if data in admin_actions and not admin:
        await query.answer("This panel is for group administrators only.", show_alert=True)
        return
    await query.answer()

    chat_id = update.effective_chat.id
    if data == "panel:home":
        text = "Select a workspace.\n\nMembers can view their profile, rewards, activity, rules, and rankings."
        if admin:
            text += "\nYou can also open moderation controls."
        text += "\n\n" + _visible_command_summary(chat_id, "admin" if admin else "member")
        await edit_panel(query, text, home_keyboard(admin, chat_id))
    elif data == "panel:member":
        await edit_panel(
            query,
            "MEMBER PANEL\n\nProfile, balance, rating, and activity\nDaily points, duels, and jackpot\nRules, safe reporting, and rankings\n\n"
            + _visible_command_summary(chat_id, "member"),
            member_keyboard(chat_id),
        )
    elif data == "panel:profile":
        user = update.effective_user
        await edit_panel(query, profile_text(user, member_summary(chat_id, user.id)), member_keyboard(chat_id))
    elif data == "panel:activity":
        stats = member_summary(chat_id, update.effective_user.id)
        rating_name, rating_score = activity_rating(stats)
        await edit_panel(
            query,
            f"📈 Your group activity\n\nMessages counted: {stats['message_count']:,}\n"
            f"Games played: {stats['games_played']:,}\n"
            f"Activity rating: {rating_name} ({rating_score:,})",
            member_keyboard(chat_id),
        )
    elif data == "panel:rules":
        await edit_panel(query, f"📜 Group rules\n\n{group_rules(chat_id)}", member_keyboard(chat_id))
    elif data == "panel:filters":
        await edit_panel(
            query,
            f"🛡 Content filter: {'active' if filter_enabled(chat_id) else 'paused'}\n\n"
            "The detailed blocked-word list is visible only to group administrators.",
            member_keyboard(chat_id),
        )
    elif data == "panel:info":
        await edit_panel(query, await group_information_text(update, context), member_keyboard(chat_id))
    elif data == "panel:count":
        try:
            count = await context.bot.get_chat_member_count(chat_id)
            text = f"👥 Member count\n\nThis group currently has {count:,} members."
        except TelegramError:
            text = "👥 Member count\n\nI could not retrieve the member count right now."
        await edit_panel(query, text, member_keyboard(chat_id))
    elif data == "panel:daily":
        user = update.effective_user
        if not await is_reward_eligible_user(chat_id, user.id, context, "claims"):
            await edit_panel(
                query,
                "Administrators manage the group but do not participate in member rewards.",
                member_keyboard(chat_id),
            )
            return
        claimed, points = claim_daily(chat_id, user.id, user.full_name, user.username,
                                      supporter=await verified_supporter(context.bot, user.id, user.full_name))
        if claimed:
            await qualify_referral(chat_id, user.id, context)
        if claimed:
            text = f"🎁 Daily reward claimed\n\n+{daily_reward_amount(chat_id, user.id):,} points\nBalance: {points:,} points"
        else:
            text = f"🎁 Daily reward\n\nAlready claimed today.\nBalance: {points:,} points"
        await edit_panel(query, text, member_keyboard(chat_id))
    elif data == "panel:leaders":
        await edit_panel(
            query,
            "🏆 Leaderboards\n\nChoose a ranking to view the group’s leaders.",
            leaderboard_keyboard(chat_id),
        )
    elif data.startswith("panel:leader:"):
        category = data.rsplit(":", maxsplit=1)[-1]
        labels = {"chatters": "💬 Top chatters", "points": "💰 Rich list", "gamblers": "🎲 Top gamblers"}
        if category not in labels:
            await edit_panel(query, "🏆 Leaderboards\n\nChoose a ranking to view the group’s leaders.", leaderboard_keyboard(chat_id))
            return
        entries = leaderboard(chat_id, category, limit=10, excluded_ids=await ranking_excluded_admins(chat_id, context))
        await mark_ranking_supporters(context.bot, entries)
        if entries:
            column = {"chatters": "message_count", "points": "points", "gamblers": "total_wagered"}[category]
            lines = [labels[category]]
            for position, entry in enumerate(entries, start=1):
                badge = " ★" if entry.get("supporter") else ""
                lines.append(f"{position}. {entry['display_name']}{badge} — {entry[column]:,}")
            text = "\n".join(lines)
        else:
            text = f"{labels[category]}\n\nNo entries yet. Start chatting to earn points!"
        await edit_panel(query, text, leaderboard_keyboard(chat_id))
    elif data == "panel:admin":
        await edit_panel(
            query,
            "ADMIN PANEL\n\nManage filtering, review moderation reports, and grant points to members.",
            admin_keyboard(filter_enabled(chat_id)),
        )
    elif data == "panel:filter_status":
        enabled = filter_enabled(chat_id)
        await edit_panel(
            query,
            f"⚙️ Filter status\n\nBad-word filtering is currently {'on' if enabled else 'off'}.\n"
            f"Blocked words/phrases: {len(blocked_words(chat_id))}",
            admin_keyboard(enabled),
        )
    elif data == "panel:filter_toggle":
        enabled = not filter_enabled(chat_id)
        save_filter_state(chat_id, enabled)
        await edit_panel(
            query,
            f"⚙️ Filter updated\n\nBad-word filtering is now {'on' if enabled else 'off'}.",
            admin_keyboard(enabled),
        )
    elif data == "panel:words":
        words_for_group = blocked_words(chat_id)
        text = "📝 Blocked words\n\n"
        text += "• " + "\n• ".join(words_for_group) if words_for_group else "No blocked words are configured."
        await edit_panel(query, text, admin_keyboard(filter_enabled(chat_id)))
    elif data == "panel:admin_commands":
        visible_admin_commands = visible_commands_for_scope(chat_id, "admin")
        command_lines = "\n".join(
            f"/{command.command} — {command.description}" for command in visible_admin_commands
        ) or "No administrator commands are currently visible."
        await edit_panel(
            query,
            "🛡 Admin commands\n\n" + command_lines,
            admin_keyboard(filter_enabled(chat_id)),
        )
    elif data == "panel:transfer_help":
        await edit_panel(
            query,
            "💸 Transfer points\n\nReply to a member’s message, then send:\n/give <points>\n\n"
            "Example: /give 250\nOnly group admins can grant points.",
            admin_keyboard(filter_enabled(chat_id)),
        )
    elif data == "panel:ai_controls":
        status = "on" if ai_enabled(chat_id) else "off"
        key_status = "configured" if ai_is_configured() else "missing"
        await edit_panel(
            query,
            f"🤖 AI controls\n\nAI moderation: {status}\nAPI key: {key_status}\n\n"
            "Use /ai on to enable member /ask requests and AI moderation reports.\n"
            "Use /summary for a recent group summary, and /reports to view flagged messages.",
            admin_keyboard(filter_enabled(chat_id)),
        )


async def review_with_ai(message, chat_id: int, user_id: int, text: str, context, expected_epoch=None) -> None:
    """Record AI flags for humans to review; the AI never bans or mutes members."""
    expected_epoch = record_reset_epochs[chat_id] if expected_epoch is None else expected_epoch
    try:
        categories = await review_message(text)
    except RuntimeError:
        logger.warning("AI moderation review was unavailable in chat %s", chat_id)
        return
    if record_reset_epochs[chat_id] != expected_epoch or not categories:
        return
    report_id = create_ai_report(chat_id, message.message_id, user_id, categories)
    if report_id is not None:
        try:
            administrators = await context.bot.get_chat_administrators(chat_id)
        except TelegramError:
            logger.warning("Could not retrieve administrators for AI report in chat %s", chat_id)
            return
        if record_reset_epochs[chat_id] != expected_epoch:
            return
        location = telegram_message_link(chat_id, message.message_id) or f"Message ID: {message.message_id}"
        notice = (
            f"AI REPORT NEEDS ADMIN REVIEW\nGroup ID: {chat_id}\n"
            f"AI report: #{report_id}\nMember ID: {user_id}\n"
            f"Flags: {', '.join(categories)}\nMessage: {location}\n\n"
            "Run /reports in the group; the inbox is delivered privately."
        )
        for administrator in administrators:
            if not administrator.user.is_bot:
                await send_private_admin_message(administrator.user.id, notice, context)


async def enforce_shared_value_policy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Allow only administrator-approved links and wallet addresses for ordinary members."""
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return False
    text = message.text or message.caption
    if not text:
        return False
    # Report reasons may legitimately quote links or wallet addresses as evidence.
    # Let the private moderation handlers process those commands without a public
    # restricted-share warning appearing before the report is handled.
    tokens = text.split(maxsplit=1)
    command_token = tokens[0].casefold() if tokens else ""
    command_name, _, command_bot = command_token.partition("@")
    if (
        command_name in {"/report", "/reports", "/dismissreport"}
        and (not command_bot or command_bot == context.bot.username.casefold())
    ):
        return False
    links, wallets = shared_values_in_message(message, text)
    if not links and not wallets:
        return False
    anonymous_admin = bool(message.sender_chat and message.sender_chat.id == chat.id)
    if anonymous_admin:
        remember_approved_shared_values(chat.id, 0, links, wallets)
        return False
    if not user or user.is_bot:
        return False
    if await is_admin(update, context):
        remember_approved_shared_values(chat.id, user.id, links, wallets)
        return False
    if not has_unapproved_shared_value(chat.id, links, wallets):
        return False
    # This is a different moderation event, so it breaks any text-only spam burst.
    text_spam_windows.pop((chat.id, user.id), None)
    record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
    await asyncio.sleep(RESTRICTED_SHARE_DELETE_DELAY_SECONDS)
    try:
        await message.delete()
    except Forbidden:
        logger.warning("Missing delete-message permission for restricted share in chat %s", chat.id)
    except TelegramError:
        logger.exception("Could not delete a restricted share in chat %s", chat.id)
    if first_restricted_share_notice(chat.id, user.id):
        notice = (
            f"{user.mention_html()}, links and wallet addresses must first be shared by an administrator. "
            "This was removed. Another unapproved share will record a warning."
        )
    else:
        warning_id = create_warning(
            chat.id,
            user.id,
            0,
            "Automatic warning: attempted to share an unapproved link or wallet address.",
        )
        warning_count = active_warning_count(chat.id, user.id)
        escalation = await apply_warning_escalation(
            chat.id, user, warning_count, context, warning_created=warning_id is not None
        )
        warning_count = active_warning_count(chat.id, user.id)
        notice = (
            f"{user.mention_html()}, an unapproved link or wallet address was removed and "
            f"{warning_record_notice(warning_id)}. Active warnings: {warning_count}/{AUTO_WARNING_THRESHOLD}. {escalation}"
        )
    try:
        await context.bot.send_message(chat.id, notice, parse_mode="HTML")
    except TelegramError:
        logger.warning("Could not post restricted-share notice in chat %s", chat.id)
    return True


async def restricted_share_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run before commands so command text cannot bypass link and wallet controls."""
    if await enforce_shared_value_policy(update, context):
        raise ApplicationHandlerStop


async def outside_mention_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or chat.type not in GROUP_TYPES or not user or not message or not is_approved_group(chat.id):
        return
    try:
        remove = await group_restrictions.should_delete(DB_PATH, chat, user, message, context.bot)
    except TelegramError:
        logger.warning('Could not verify mention membership in chat %s; leaving message unchanged', chat.id)
        return
    if remove:
        try:
            await message.delete()
        except TelegramError:
            logger.warning('Could not delete outside mention in chat %s', chat.id)
        raise ApplicationHandlerStop


async def enforce_low_value_spam(
    message,
    chat_id: int,
    user,
    content_kind: str,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    """Warn on a short burst of emoji-only messages, stickers, or GIFs."""
    now = time.monotonic()
    key = (chat_id, user.id)
    window = low_value_spam_windows[key]
    window.append(now)
    while window and now - window[0] > LOW_VALUE_SPAM_WINDOW_SECONDS:
        window.popleft()
    if len(window) < LOW_VALUE_SPAM_LIMIT:
        return False
    window.clear()
    deleted = False
    try:
        await message.delete()
        deleted = True
    except Forbidden:
        logger.warning("Missing delete-message permission for low-value spam in chat %s", chat_id)
    except TelegramError:
        logger.exception("Could not delete low-value spam in chat %s", chat_id)
    if now - low_value_spam_warnings.get(key, 0) < LOW_VALUE_SPAM_WARNING_COOLDOWN_SECONDS:
        return True
    low_value_spam_warnings[key] = now
    warning_id = create_warning(
        chat_id,
        user.id,
        0,
        "Automatic warning: repeated emoji-only messages, stickers, or GIFs.",
    )
    warning_count = active_warning_count(chat_id, user.id)
    escalation = await apply_warning_escalation(
        chat_id, user, warning_count, context, warning_created=warning_id is not None
    )
    warning_count = active_warning_count(chat_id, user.id)
    action = "was removed" if deleted else "was detected"
    try:
        await context.bot.send_message(
            chat_id,
            f"{user.mention_html()}, your {content_kind} spam {action} and {warning_record_notice(warning_id)}. "
            f"Active warnings: {warning_count}/{AUTO_WARNING_THRESHOLD}. {escalation}",
            parse_mode="HTML",
        )
    except TelegramError:
        logger.warning("Could not post low-value spam warning in chat %s", chat_id)
    return True


async def enforce_text_spam(
    chat_id: int,
    user,
    spam_level: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    """Mute after clear spam or a longer burst of short random-letter messages."""
    now = time.monotonic()
    key = (chat_id, user.id)
    if spam_level == TEXT_SPAM_NONE:
        # The member returned to normal chat, so their next suspicious message starts fresh.
        text_spam_windows.pop(key, None)
        return False
    window = text_spam_windows[key]
    window.append((now, spam_level))
    while window and now - window[0][0] > TEXT_SPAM_WINDOW_SECONDS:
        window.popleft()
    required_messages = (
        TEXT_SPAM_MESSAGE_LIMIT
        if any(level == TEXT_SPAM_OBVIOUS for _, level in window)
        else SHORT_TEXT_SPAM_MESSAGE_LIMIT
    )
    if len(window) < required_messages:
        return False

    # Fail safely if Telegram cannot confirm the member still is not an administrator.
    try:
        membership = await context.bot.get_chat_member(chat_id, user.id)
    except TelegramError:
        logger.warning("Could not confirm member status before repeated text-spam action in chat %s", chat_id)
        window.clear()
        return True
    if membership.status in ADMIN_STATUSES:
        window.clear()
        return False

    # A new burst must be built after an action, even if Telegram rejects the restriction.
    window.clear()
    try:
        await context.bot.restrict_chat_member(
            chat_id,
            user.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=datetime.now(timezone.utc) + timedelta(minutes=TEXT_SPAM_MUTE_MINUTES),
        )
    except Forbidden:
        logger.warning("Missing restrict-members permission for repeated text spam in chat %s", chat_id)
        notice = (
            f"{user.mention_html()} triggered the repeated text-spam rule, but I could not apply the "
            f"{TEXT_SPAM_MUTE_MINUTES}-minute mute. Please give me Restrict members permission."
        )
    except TelegramError:
        logger.exception("Could not apply repeated text-spam mute in chat %s", chat_id)
        notice = (
            f"{user.mention_html()} triggered the repeated text-spam rule, but the "
            f"{TEXT_SPAM_MUTE_MINUTES}-minute mute could not be applied. Administrators should review them."
        )
    else:
        notice = (
            f"{user.mention_html()} was automatically muted for {TEXT_SPAM_MUTE_MINUTES} minutes "
            "after repeated spam-like text was detected within two minutes."
        )
    try:
        await context.bot.send_message(chat_id, notice, parse_mode="HTML")
    except TelegramError:
        logger.warning("Could not post repeated text-spam notice in chat %s", chat_id)
    return True


async def minute_spam_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Warn members at ten new messages in a rolling minute, at most once per minute."""
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if (not message or not chat or not user or user.is_bot
            or chat.type not in GROUP_TYPES or not is_approved_group(chat.id)
            or update.edited_message or message.sender_chat):
        return
    if is_developer(user.id) or await is_admin(update, context):
        return
    now = time.monotonic()
    key = (chat.id, user.id)
    window = minute_spam_windows[key]
    while window and now - window[0] >= 60:
        window.popleft()
    window.append(now)
    # Limit memory even during a sustained flood.
    while len(window) > 10:
        window.popleft()
    if len(window) < 10 or now - minute_spam_notices.get(key, float('-inf')) < 60:
        return
    minute_spam_notices[key] = now
    warning_id = create_warning(chat.id, user.id, 0,
                                'Automatic warning: 10 or more messages within 60 seconds.')
    count = active_warning_count(chat.id, user.id)
    escalation = await apply_warning_escalation(
        chat.id, user, count, context, warning_created=warning_id is not None)
    count = active_warning_count(chat.id, user.id)
    try:
        await context.bot.send_message(
            chat.id,
            f'{user.mention_html()}, please stop spamming. You sent 10 or more messages '
            f'within one minute; slow down and combine your thoughts into fewer messages. '
            f'{warning_record_notice(warning_id)}. Active warnings: '
            f'{count}/{AUTO_WARNING_THRESHOLD}. {escalation}', parse_mode='HTML')
    except TelegramError:
        logger.warning('Could not post minute-spam warning in chat %s', chat.id)


async def enforce_antiflood(message, chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Delete excess messages only; administrators retain the final moderation decision."""
    if not safety_feature_enabled(chat_id, "antiflood"):
        return False
    now = time.monotonic()
    key = (chat_id, user_id)
    window = message_windows[key]
    window.append(now)
    while window and now - window[0] > FLOOD_WINDOW_SECONDS:
        window.popleft()
    if len(window) <= FLOOD_MESSAGE_LIMIT:
        return False
    try:
        await message.delete()
    except TelegramError:
        logger.warning("Could not remove an anti-flood message in chat %s", chat_id)
        return False
    if now - flood_notices.get(key, 0) > FLOOD_WINDOW_SECONDS:
        flood_notices[key] = now
        try:
            await context.bot.send_message(
                chat_id,
                "Anti-flood removed an excessive message. Administrators can change this with /antiflood.",
            )
        except TelegramError:
            logger.warning("Could not post anti-flood notice in chat %s", chat_id)
    return True


def clear_admin_reward_balance(chat_id, user_id):
    """Set only existing spendable coins to zero, leaving all other data intact."""
    with database() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT points,fraction_cents FROM member_stats WHERE chat_id=? AND user_id=?', (chat_id, user_id)).fetchone()
        connection.execute(
            "UPDATE member_stats SET points = 0,fraction_cents=0 WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        if row and (row[0] or row[1]):
            cents=-(row[0]*100+row[1])
            connection.execute("INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,amount_cents,reason,created_at) VALUES(?,?,NULL,?,?,'promotion_balance_clear',?)", (chat_id,user_id,cents/100,cents,int(time.time())))


def set_member_coin_balance(chat_id, user_id, amount, display_name, username, actor_id=None):
    """Set spendable coins for one member, creating only the missing member row."""
    with database() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute(
            """
            INSERT OR IGNORE INTO member_stats(chat_id, user_id, display_name, username, points)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, user_id, (display_name or "Member")[:128], username[:64] if username else None, 0),
        )
        row = connection.execute('SELECT points,fraction_cents FROM member_stats WHERE chat_id=? AND user_id=?', (chat_id,user_id)).fetchone()
        previous=row[0]*100+row[1]
        connection.execute(
            "UPDATE member_stats SET points = ?,fraction_cents=0 WHERE chat_id = ? AND user_id = ?",
            (amount, chat_id, user_id),
        )
        delta=amount*100-previous
        connection.execute("INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,amount_cents,reason,created_at) VALUES(?,?,?,?,?, 'set_balance',?)", (chat_id,user_id,actor_id,delta/100,delta,int(time.time())))


async def clear_rewards_when_promoted(update, context):
    membership = update.chat_member
    chat = update.effective_chat
    if not membership or not chat or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        return
    if membership.new_chat_member.status in ADMIN_STATUSES and membership.old_chat_member.status not in ADMIN_STATUSES and not any(
        permission_enabled(chat.id, membership.new_chat_member.user.id, "benefit:" + key, False) for key, _ in BENEFIT_OPTIONS if key != "rankings"
    ):
        clear_admin_reward_balance(chat.id, membership.new_chat_member.user.id)


async def track_referral_join(update, context):
    membership = update.chat_member
    chat = update.effective_chat
    if not membership or not chat or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        return
    user = membership.new_chat_member.user
    if user.is_bot:
        return
    outside = {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}
    old_status = membership.old_chat_member.status
    new_status = membership.new_chat_member.status
    if old_status not in outside or new_status in outside:
        return
    record_join(DB_PATH, chat.id, user.id, int(membership.date.timestamp()))
    silent_return = getattr(getattr(membership, "invite_link", None), "name", "") or ""
    if not silent_return.startswith("return-"):
        mention = f"@{user.username}" if user.username else user.mention_html()
        try:
            greeting = f"Hi there 👋 {mention}, welcome! Use /start to explore this group’s bot tools." if not subscriptions.legacy(chat.id) else f"Hi there 👋 {mention},welcome to ban command chat ,glad to have you here.First of all,hit /start to know what's going on here :)"
            await context.bot.send_message(chat.id, greeting, parse_mode="HTML")
        except TelegramError:
            logger.warning("Could not welcome new member in %s", chat.id)
    if await is_reward_eligible_user(chat.id, user.id, context, "welcome"):
        award_join_bonus(chat.id, user)
    invite = membership.invite_link
    invite_url = invite.invite_link if invite else ""
    referrer = referral_link_owner(chat.id, invite_url) if invite_url else None
    if (
        referrer
        and referrer[0] != user.id
        and await is_reward_eligible_user(chat.id, referrer[0], context, "referrals")
    ):
        referrer_id, referrer_name = referrer
        create_referral(chat.id, referrer_id, referrer_name, user.id, user.full_name)
    if await is_reward_eligible_user(chat.id, user.id, context, "referrals"):
        await ensure_referral_invite_link(chat, user, context)


async def track_raid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Alert the group about a rapid wave of joins without automatically restricting anyone."""
    membership = update.chat_member
    chat = update.effective_chat
    if not membership or not chat or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        log_unapproved_group(chat)
        return
    user = membership.new_chat_member.user
    if user.is_bot or not safety_feature_enabled(chat.id, "antiraid"):
        return
    old_status = membership.old_chat_member.status
    new_status = membership.new_chat_member.status
    outside = {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}
    if old_status not in outside or new_status in outside:
        return
    now = time.monotonic()
    window = join_windows[chat.id]
    window.append(now)
    while window and now - window[0] > RAID_WINDOW_SECONDS:
        window.popleft()
    if len(window) <= RAID_JOIN_LIMIT or now - raid_notices.get(chat.id, 0) <= RAID_WINDOW_SECONDS:
        return
    raid_notices[chat.id] = now
    try:
        await context.bot.send_message(
            chat.id,
            f"Anti-raid alert: {len(window)} accounts joined in the last {RAID_WINDOW_SECONDS} seconds. "
            "No one has been restricted automatically; administrators should review the joins.",
        )
    except TelegramError:
        logger.warning("Could not post anti-raid alert in chat %s", chat.id)


async def notify_admins_for_warning_review(
    chat_id: int, member, warning_count: int, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Ask admins to review a member only after a post-mute warning."""
    try:
        administrators = await context.bot.get_chat_administrators(chat_id)
    except TelegramError:
        logger.warning("Could not retrieve admins for warning review in chat %s", chat_id)
        return 0
    notice = (
        f"ADMIN REVIEW REQUIRED\nGroup ID: {chat_id}\n"
        f"Member: {report_member_label(member)}\nActive warnings: {warning_count}\n"
        f"Another violation was detected at the {AUTO_WARNING_THRESHOLD}-warning limit. No extra warning is added.\n"
        "Review the member's restrictions and decide whether a ban or a longer restriction is appropriate."
    )
    delivered = 0
    for administrator in administrators:
        if not administrator.user.is_bot:
            delivered += await send_private_admin_message(administrator.user.id, notice, context)
    return delivered


async def apply_warning_escalation(
    chat_id: int,
    member,
    warning_count: int,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    notify_admin_review: bool = True,
    warning_created: bool = True,
) -> str:
    """Mute at three warnings, then reset them only after a successful restriction."""
    if is_developer(member.id):
        return 'The developer account is protected.'
    if warning_count == AUTO_WARNING_THRESHOLD and warning_created:
        try:
            current_member = await context.bot.get_chat_member(chat_id, member.id)
            if current_member.status in ADMIN_STATUSES:
                return "Automatic mute skipped because the member is a group administrator."
            minutes = auto_mute_minutes()
            applied = await context.bot.restrict_chat_member(
                chat_id,
                member.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=datetime.now(timezone.utc) + timedelta(minutes=minutes),
            )
            if not applied:
                return "Automatic mute was not confirmed; warnings were kept for administrator review."
            reset_warnings_after_mute(chat_id, member.id)
            return f"Automatic mute applied for 24 hours after warning #{AUTO_WARNING_THRESHOLD}. Warnings reset to 0/3."
        except Forbidden:
            logger.warning("Missing restrict-members permission for automatic warning mute in %s", chat_id)
            return "Automatic mute could not be applied because the bot lacks Restrict members permission."
        except TelegramError:
            logger.exception("Could not apply automatic warning mute in chat %s", chat_id)
            return "Automatic mute could not be applied; administrators should check the bot permissions."
    if warning_count >= AUTO_WARNING_THRESHOLD:
        if not notify_admin_review:
            return "This further warning requires administrator review."
        try:
            delivered = await notify_admins_for_warning_review(chat_id, member, warning_count, context)
            return (
                "Administrators have been notified privately for review."
                if delivered else "Administrator review is required."
            )
        except TelegramError:
            logger.warning("Could not notify admins for a post-mute warning review in %s", chat_id)
            return "The administrator review notice could not be delivered."
    return ""


async def enforce_media_controls(message, chat_id):
    """Apply explicit owner media blocks before credit or normal spam handling."""
    rules = media_controls.categories(DB_PATH, chat_id)
    text = getattr(message, 'text', None) or getattr(message, 'caption', None) or ''
    sticker = getattr(message, 'sticker', None)
    blocked = (rules['stickers'] and bool(sticker)) or (rules['gifs'] and bool(getattr(message, 'animation', None)))
    if rules['emoji']:
        blocked = blocked or bool(custom_emoji_ids_in_message(message)) or bool(sticker and getattr(sticker, 'custom_emoji_id', None)) or any(_is_emoji_base(ord(char)) for char in text) or bool(re.search(r'[0-9#*]\ufe0f?\u20e3', text))
    if not blocked:
        return False
    try:
        await message.delete()
    except TelegramError:
        logger.warning('Could not delete media blocked by owner settings in %s', chat_id)
    return True


other_bot_notices: dict[tuple[int, int], float] = {}


async def remove_other_bot(chat_id, user, telegram_bot) -> bool:
    """Ban only verified bot identities; never touch this bot or a human."""
    if not user.is_bot or user.id == telegram_bot.id or is_developer(user.id):
        return False
    try:
        confirmed = await telegram_bot.ban_chat_member(chat_id, user.id, revoke_messages=True)
        if confirmed:
            return True
    except TelegramError:
        logger.warning("Could not remove other bot %s from group %s", user.id, chat_id)
    key = (chat_id, user.id)
    now = time.monotonic()
    if now - other_bot_notices.get(key, -3600) >= 3600:
        other_bot_notices[key] = now
        try:
            await telegram_bot.send_message(
                chat_id,
                f"Bot protection: I could not ban bot ID {user.id}. "
                "If it is an administrator, the owner must remove its admin rights first. "
                "Also check that I have Ban users permission. No admin rights were changed.",
            )
        except TelegramError:
            logger.warning("Could not deliver other-bot protection notice in %s", chat_id)
    return False


async def other_bot_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return
    message = update.effective_message
    candidates = {}
    message_from_other_bot = False
    if message:
        author = getattr(message, "from_user", None)
        if author and author.is_bot and author.id != context.bot.id:
            candidates[author.id] = author
            message_from_other_bot = True
        for joined in getattr(message, "new_chat_members", ()) or ():
            if joined.is_bot and joined.id != context.bot.id:
                candidates[joined.id] = joined
        # A human reply exposes an existing bot without deleting the human's message.
        replied = getattr(message, "reply_to_message", None)
        author = getattr(replied, "from_user", None)
        if author and author.is_bot and author.id != context.bot.id:
            candidates[author.id] = author
    membership = getattr(update, "chat_member", None)
    if membership:
        current = membership.new_chat_member
        if current.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
            candidates[current.user.id] = current.user
    removed = False
    for candidate in candidates.values():
        if candidate.is_bot:
            removed = await remove_other_bot(chat.id, candidate, context.bot) or removed
    if message and (message_from_other_bot or (removed and getattr(message, "new_chat_members", None))):
        try:
            await message.delete()
        except TelegramError:
            logger.warning("Could not delete other-bot message in %s", chat.id)
    if message_from_other_bot:
        raise ApplicationHandlerStop


async def scan_other_bot_admins(telegram_bot, chat_id) -> int:
    """return_bots is sent through api_kwargs for compatibility with the installed SDK."""
    count = 0
    try:
        admins = await telegram_bot.get_chat_administrators(
            chat_id, api_kwargs={"return_bots": True}
        )
        for entry in admins:
            if entry.user.is_bot and entry.user.id != telegram_bot.id:
                count += int(await remove_other_bot(chat_id, entry.user, telegram_bot))
    except TelegramError:
        logger.warning("Could not scan existing bot administrators in %s", chat_id)
    return count


async def scan_existing_other_bots(telegram_bot) -> None:
    for chat_id in set(registered_group_ids()) | approved_group_ids():
        if is_approved_group(chat_id):
            await scan_other_bot_admins(telegram_bot, chat_id)


async def removebots_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    chat_id = update.effective_chat.id
    if context.args:
        if len(context.args) != 1 or not context.args[0].isdigit():
            await update.effective_message.reply_text("Use /removebots <numeric bot ID>, or reply to a bot's message.")
            return
        try:
            target = (await context.bot.get_chat_member(chat_id, int(context.args[0]))).user
        except TelegramError:
            await update.effective_message.reply_text("I could not verify that bot ID in this group.")
            return
    else:
        target = replied_user(update)
    if target:
        if not target.is_bot or target.id == context.bot.id or is_developer(target.id):
            await update.effective_message.reply_text("Only other bots can be removed; people and this bot are protected.")
            return
        removed = await remove_other_bot(chat_id, target, context.bot)
        await update.effective_message.reply_text(
            "Other bot banned." if removed else
            "Bot was not banned. Demote it if it is an admin, and check my Ban users permission."
        )
    else:
        removed = await scan_other_bot_admins(context.bot, chat_id)
        await update.effective_message.reply_text(
            f"Bot-admin scan finished. Banned: {removed}. "
            "For other existing bots, reply to their message with /removebots or use /removebots <numeric bot ID>. "
            "Active bot admins must be demoted first."
        )

BLOCKED_MESSAGE_SCRIPTS = (
    "CJK", "HIRAGANA", "KATAKANA", "HANGUL", "BOPOMOFO",
    "ARABIC", "HEBREW", "CYRILLIC", "DEVANAGARI", "BENGALI",
    "GURMUKHI", "GUJARATI", "ORIYA", "TAMIL", "TELUGU", "KANNADA",
    "MALAYALAM", "SINHALA", "THAI", "LAO", "TIBETAN", "MYANMAR",
    "KHMER", "MONGOLIAN", "ARMENIAN", "GEORGIAN", "SYRIAC", "THAANA",
    "LIMBU", "TAI", "BALINESE", "JAVANESE",
    "SUNDANESE", "BUGINESE", "BATAK", "CHAM", "LEPCHA", "MEETEI",
    "OL CHIKI", "SAURASHTRA", "KAITHI", "BRAHMI", "CHAKMA", "SHARADA",
    "KHOJKI", "KHUDAWADI", "GRANTHA", "NEWA", "TIRHUTA", "SIDDHAM",
    "MODI", "TAKRI", "AHOM", "DOGRA", "NANDINAGARI", "MASARAM GONDI",
    "GUNJALA GONDI", "MAKASAR", "KAWI", "NAG MUNDARI",
)


def has_blocked_message_script(text: str) -> bool:
    """Detect selected writing systems, not ethnicity or reliable language identity."""
    import unicodedata
    for character in text:
        if unicodedata.category(character)[0] not in {"L", "M"}:
            continue
        name = unicodedata.name(character, "")
        if any(name.startswith(script + " ") for script in BLOCKED_MESSAGE_SCRIPTS):
            return True
    return False


async def language_script_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or chat.type not in GROUP_TYPES:
        return
    if user and (user.is_bot or is_developer(user.id)):
        return
    if not is_approved_group(chat.id):
        return
    text = message.text or message.caption or ""
    if not has_blocked_message_script(text):
        return
    try:
        await message.delete()
    except Forbidden:
        logger.warning("Missing delete-message permission for script filter in chat %s", chat.id)
    except TelegramError:
        logger.warning("Could not delete script-filtered message in chat %s", chat.id)
    # Do not run commands, award activity, or issue warnings for a rejected message,
    # even if Telegram could not delete it. No message contents are logged.
    raise ApplicationHandlerStop

async def moderate_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user or user.is_bot or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        log_unapproved_group(chat)
        return
    ensure_group(chat.id)
    message_from_admin = await is_admin(update, context)
    if not message_from_admin and await enforce_media_controls(message, chat.id):
        return
    text = message.text or message.caption
    if not text:
        return
    if not message_from_admin:
        # This is deliberately separate from activity rewards: deleted or low-value
        # text can still matter when a later spam report needs recent context.
        remember_member_message_text(chat.id, user.id, message.message_id, text)
    emoji_only = emoji_only_text(text)
    if not message_from_admin and message_has_blocked_custom_emoji(chat.id, message):
        if not message_from_admin:
            text_spam_windows.pop((chat.id, user.id), None)
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
            if emoji_only and await enforce_low_value_spam(
                message, chat.id, user, "emoji-only message", context
            ):
                return
        try:
            await message.delete()
        except Forbidden:
            logger.warning("Missing delete-message permission for blocked custom emoji in chat %s", chat.id)
        except TelegramError:
            logger.exception("Could not delete a blocked custom-emoji message in chat %s", chat.id)
        return
    if not message_from_admin and message_has_blocked_unicode_emoji(chat.id, text):
        if not message_from_admin:
            text_spam_windows.pop((chat.id, user.id), None)
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
            if emoji_only and await enforce_low_value_spam(
                message, chat.id, user, "emoji-only message", context
            ):
                return
        try:
            await message.delete()
        except Forbidden:
            logger.warning("Missing delete-message permission for blocked emoji in chat %s", chat.id)
        except TelegramError:
            logger.exception("Could not delete a blocked-emoji message in chat %s", chat.id)
        return
    if not message_from_admin and emoji_only:
        text_spam_windows.pop((chat.id, user.id), None)
        record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
        await enforce_low_value_spam(message, chat.id, user, "emoji-only message", context)
        return
    if not message_from_admin and await enforce_blockaz(message, chat.id, user, context):
        return
    if filter_enabled(chat.id) and not message_from_admin:
        matched_word = match_blocked_word(text, blocked_words(chat.id))
        if matched_word:
            text_spam_windows.pop((chat.id, user.id), None)
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
            try:
                await message.delete()
            except Forbidden:
                logger.warning("Missing delete-message permission in chat %s", chat.id)
            except TelegramError:
                logger.exception("Could not delete blocked message in chat %s", chat.id)
            return
    if not message_from_admin:
        spam_level = text_spam_level(text)
        if await enforce_text_spam(chat.id, user, spam_level, context):
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
            return
        if spam_level != TEXT_SPAM_NONE:
            # One odd message is allowed, but obvious gibberish does not earn activity credit.
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
            return
    if not message_from_admin and await enforce_antiflood(message, chat.id, user.id, context):
        record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
        return
    if not message_from_admin and not has_countable_words(text):
        record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
        return
    remember_message(chat.id, user.full_name, text)
    if ai_enabled(chat.id) and ai_is_configured() and not message_from_admin:
        context.application.create_task(
            review_with_ai(message, chat.id, user.id, text, context, expected_epoch=record_reset_epochs[chat.id]),
            update=update,
        )
    if not message_from_admin or permission_enabled(chat.id, user.id, "benefit:activity", False):
        counted = record_participation(chat.id, user.id, user.full_name, user.username,
                                       countable=subscriptions.feature(chat.id, 'economy') and has_countable_words(text) and text_spam_level(text) == TEXT_SPAM_NONE)
        if counted:
            await qualify_referral(chat.id, user.id, context)


async def moderate_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Keep stickers out of activity totals and warn only when they are spammed."""
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user or user.is_bot or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        log_unapproved_group(chat)
        return
    ensure_group(chat.id)
    admin = await is_admin(update, context)
    if not admin and await enforce_media_controls(message, chat.id):
        return
    if admin and permission_enabled(chat.id, user.id, "benefit:activity", False):
        record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
    if admin:
        return
    if not admin:
        text_spam_windows.pop((chat.id, user.id), None)
        record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
        if await enforce_low_value_spam(message, chat.id, user, "sticker", context):
            return
    sticker = message.sticker
    set_name = sticker.set_name if sticker else None
    custom_emoji_id = sticker.custom_emoji_id if sticker else None
    blocked = (
        bool(set_name and sticker_pack_is_blocked(chat.id, set_name))
        or bool(custom_emoji_id and custom_emoji_is_blocked(chat.id, custom_emoji_id))
    )
    if not blocked:
        return
    try:
        await message.delete()
    except Forbidden:
        logger.warning("Missing delete-message permission for blocked stickers in chat %s", chat.id)
    except TelegramError:
        logger.exception("Could not delete a blocked sticker in chat %s", chat.id)


async def moderate_animation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Treat a GIF with no caption as non-countable and stop repeated GIF spam."""
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user or user.is_bot or chat.type not in GROUP_TYPES:
        return
    if not is_approved_group(chat.id):
        log_unapproved_group(chat)
        return
    if await is_admin(update, context):
        if permission_enabled(chat.id, user.id, "benefit:activity", False):
            record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
        return
    if await enforce_media_controls(message, chat.id):
        return
    text_spam_windows.pop((chat.id, user.id), None)
    record_participation(chat.id, user.id, user.full_name, user.username, countable=False)
    await enforce_low_value_spam(message, chat.id, user, "GIF", context)


async def register_non_countable_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Let non-text media reset the activity interval without earning activity credit."""
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user or user.is_bot or chat.type not in GROUP_TYPES:
        return
    if message.new_chat_members or message.left_chat_member or message.pinned_message:
        return
    if not is_approved_group(chat.id):
        log_unapproved_group(chat)
        return
    if await is_admin(update, context) and not permission_enabled(chat.id, user.id, "benefit:activity", False):
        return
    text_spam_windows.pop((chat.id, user.id), None)
    record_participation(chat.id, user.id, user.full_name, user.username, countable=False)


async def remember_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Index every received item so an owner can later purge tracked history by message ID."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return
    if requested_command(update) == "reset":
        return
    if message.new_chat_members and any(
        consume_silent_rejoin(chat.id, member.id) for member in message.new_chat_members
    ):
        await quietly_delete_message(message)
        return
    track_group_message(chat.id, message.message_id)
    if chat.id not in owner_command_menu_cache:
        await configure_owner_command_menu(context.bot, chat.id)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Unhandled exception while processing update", exc_info=context.error)


MEMBER_MENU_COMMANDS = [
    BotCommand("cashout", "Request a private withdrawal"),
    BotCommand("start", "Open Group Pulse"),
    BotCommand("claim", "Claim daily points"),
    BotCommand("streak", "View top daily-claim streaks"),
    BotCommand("refer", "View your referral link"),
    BotCommand("app", "Open the GC mini app"),
    BotCommand("guide", "View available commands"),
    BotCommand("rules", "Read group rules"),
    BotCommand("topchatters", "View activity ranking"),
    BotCommand("chatters", "Compare today's and monthly chatters"),
    BotCommand("leaderboard", "View the top 10 richest members"),
    BotCommand("toprefers", "View referral ranking"),
    BotCommand("report", "Report a replied message with a reason"),
    BotCommand("dev", "Report a problem to the developer"),
    BotCommand("me", "View your group profile"),
    BotCommand("balance", "View your profile and coin balance"),
    BotCommand("activity", "View your activity"),
    BotCommand("supporter", "View your supporter tier"),
    BotCommand("mywarns", "View your warnings"),
    BotCommand("myrace", "View your activity rank"),
    BotCommand("quotex_po", "Open Quotex & PO"),
]

ADMIN_MENU_COMMANDS = MEMBER_MENU_COMMANDS + [
    BotCommand('promote', 'Repeat content at a minute interval; off to stop'),
    BotCommand('broadcast', 'Announce to this group and its linked channel'),
    BotCommand("blockaz", "Delete messages containing a blocked word or phrase"),
    BotCommand("info", "Look up a member by reply, username or ID"),
    BotCommand("warn", "Warn a replied member; optional reason"),
    BotCommand("unwarn", "Clear all warnings for a replied member"),
    BotCommand("mute", "Mute a replied member"),
    BotCommand("unmute", "Unmute a replied member"),
    BotCommand("ban", "Ban a replied member"),
    BotCommand('removebots', 'Remove other bots; reply or give bot ID'),
    BotCommand("unban", "Unban by @username"),
    BotCommand("antiflood", "Control flood protection"),
    BotCommand("antiraid", "Control raid alerts"),
    BotCommand("cleanservice", "Clean group service notices"),
    BotCommand("blocksticker", "Block the replied sticker or emoji"),
    BotCommand("reports", "Review moderation reports"),
    BotCommand("dismissreport", "Dismiss a reviewed report"),
    BotCommand("erase", "Owner only: reset a replied member"),
    BotCommand("purge", "Owner only: delete tracked messages below a reply"),
]

OWNER_MENU_COMMANDS = ADMIN_MENU_COMMANDS + [
    BotCommand('setrules', 'Owner/developer: replace rules privately'),
    BotCommand("setbal", "Owner only: set a replied member's coins"),
    BotCommand("cashouts", "Owner: review pending withdrawals privately"),
    BotCommand("clear", "Clear messages above a reply; keep the replied message"),
    BotCommand("grant", "Grant points to a replied member"),
    BotCommand("banned", "Open your banned-members dashboard"),
    BotCommand("permissions", "Owner: manage admin access and rewards privately"),
    BotCommand("hidecom", "Owner: control visible slash commands"),
    BotCommand("reset", "Owner only: silently start fresh group records"),
]


OWNER_CAPABILITIES = {"setrules", "grant", "erase", "purge", "clear", "banned", "permissions", "reset", "cashouts", "setbal", "hidecom"}
NON_DELEGATABLE_OWNER_COMMANDS = {"setrules", "permissions", "reset", "cashouts", "setbal", "hidecom"}
BENEFIT_OPTIONS = [
    ("claims", "Daily claims and streaks"),
    ("referrals", "Referral links and earnings"),
    ("activity", "Message activity and chatter rankings (no coin rewards)"),
    ("grants", "Receive granted points"),
    ("welcome", "Joining bonus"),
    ("rankings", "Appear in ranking panels"),
    ("cashout", "Request cashouts from own balance"),
]
PERMISSION_COMMANDS = [command.command for command in OWNER_MENU_COMMANDS if command.command not in NON_DELEGATABLE_OWNER_COMMANDS]


def permission_enabled(chat_id, user_id, capability, default):
    with database() as connection:
        row = connection.execute(
            "SELECT enabled FROM admin_permissions WHERE chat_id=? AND user_id=? AND capability=?",
            (chat_id, user_id, capability),
        ).fetchone()
    return bool(row[0]) if row else default


VISIBILITY_SCOPES = {
    "global_member": "All members",
    "global_admin": "All administrators",
    "group_member": "This group members",
    "group_admin": "This group administrators",
}


def _visibility_commands(role: str) -> list[str]:
    """Return the command names that can be exposed through /hidecom."""
    source = MEMBER_MENU_COMMANDS if role == "member" else ADMIN_MENU_COMMANDS
    return [command.command for command in source]


def command_visibility_enabled(chat_id: int | None, role: str, command: str) -> bool:
    """Read group override first, then global override, then the normal default."""
    if role not in {"member", "admin"} or command not in set(_visibility_commands(role)):
        return False
    global_scope = "global_" + role
    group_scope = "group_" + role
    try:
        with database() as connection:
            if chat_id is not None:
                row = connection.execute(
                    "SELECT enabled FROM command_visibility WHERE scope=? AND chat_id=? AND command=?",
                    (group_scope, chat_id, command),
                ).fetchone()
                if row is not None:
                    return bool(row[0])
            row = connection.execute(
                "SELECT enabled FROM command_visibility WHERE scope=? AND chat_id=0 AND command=?",
                (global_scope, command),
            ).fetchone()
    except sqlite3.OperationalError as error:
        # Older test fixtures/databases are valid until the next normal startup migration.
        if "no such table" in str(error).lower() and "command_visibility" in str(error).lower():
            return True
        raise
    return bool(row[0]) if row is not None else True


def save_command_visibility(scope: str, chat_id: int, command: str, enabled: bool, owner_id: int) -> None:
    """Persist one owner-controlled menu visibility override."""
    if scope not in VISIBILITY_SCOPES:
        raise ValueError("Unknown visibility scope.")
    role = "admin" if scope.endswith("admin") else "member"
    if command not in set(_visibility_commands(role)):
        raise ValueError("Unknown command.")
    storage_chat_id = 0 if scope.startswith("global_") else chat_id
    with database() as connection:
        connection.execute(
            """
            INSERT INTO command_visibility(scope, chat_id, command, enabled, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope, chat_id, command) DO UPDATE SET
                enabled=excluded.enabled, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (scope, storage_chat_id, command, int(enabled), owner_id, int(time.time())),
        )


def visible_commands_for_scope(chat_id: int | None, role: str) -> list[BotCommand]:
    source = MEMBER_MENU_COMMANDS if role == "member" else ADMIN_MENU_COMMANDS
    return [command for command in source if command_visibility_enabled(chat_id, role, command.command)]


def save_permission(chat_id, user_id, capability, enabled, owner_id):
    if capability not in {"command:" + name for name in PERMISSION_COMMANDS} | {"benefit:" + key for key, _ in BENEFIT_OPTIONS}:
        raise ValueError("Unknown permission")
    with database() as connection:
        connection.execute(
            "INSERT INTO admin_permissions VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id, user_id, capability) DO UPDATE SET "
            "enabled=excluded.enabled, updated_by=excluded.updated_by, updated_at=excluded.updated_at",
            (chat_id, user_id, capability, int(enabled), owner_id, int(time.time())),
        )


def requested_command(update):
    text = (getattr(update.effective_message, "text", None) or "").strip()
    command = text.split()[0].split("@")[0].lstrip("/").lower() if text else ""
    return {"supportgc": "supporter", "topchatter": "topchatters"}.get(command, command)


async def command_allowed_for_user(chat_id, user_id, command, context):
    if is_developer(user_id) and is_approved_group(chat_id):
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except TelegramError:
        return False
    if member.status == ChatMemberStatus.OWNER:
        return True
    if member.status != ChatMemberStatus.ADMINISTRATOR or command in NON_DELEGATABLE_OWNER_COMMANDS:
        return False
    return permission_enabled(chat_id, user_id, "command:" + command, command not in OWNER_CAPABILITIES)


async def update_command_allowed(update, context):
    return await command_allowed_for_user(update.effective_chat.id, update.effective_user.id, requested_command(update), context)


async def delegated_command_allowed(update, context):
    command = requested_command(update)
    return command in OWNER_CAPABILITIES - NON_DELEGATABLE_OWNER_COMMANDS and await update_command_allowed(update, context)


async def admin_permission_guard(update, context):
    if not is_group(update) or not update.effective_user or not is_approved_group(update.effective_chat.id):
        return
    token = (update.effective_message.text or "").split()[0]
    if "@" in token and token.split("@", 1)[1].lower() != context.bot.username.lower():
        return
    command = requested_command(update)
    if command not in PERMISSION_COMMANDS and command not in NON_DELEGATABLE_OWNER_COMMANDS:
        return
    if await is_admin(update, context) and not await update_command_allowed(update, context):
        await quietly_delete_message(update.effective_message)
        await send_private_admin_message(update.effective_user.id, "The group owner has not enabled /" + command + " for you.", context)
        raise ApplicationHandlerStop


async def sync_admin_permission_menu(bot, chat_id, member):
    if member.status == ChatMemberStatus.OWNER or is_developer(member.user.id):
        commands = OWNER_MENU_COMMANDS
    else:
        commands = [command for command in OWNER_MENU_COMMANDS if command.command not in NON_DELEGATABLE_OWNER_COMMANDS and permission_enabled(
            chat_id, member.user.id, "command:" + command.command, command.command not in OWNER_CAPABILITIES
        ) and (command.command not in set(_visibility_commands("admin"))
               or command_visibility_enabled(chat_id, "admin", command.command))]
    # Telegram falls back to broader scopes for an empty list. A harmless entry
    # keeps that fallback from exposing commands; runtime checks remain authoritative.
    await bot.set_my_commands(commands or [BotCommand("start", "Contact the owner for command access")],
                              scope=BotCommandScopeChatMember(chat_id, member.user.id))


async def permission_panel(bot, chat_id, target_id=0, tab="c", page=0):
    administrators = [member for member in await bot.get_chat_administrators(chat_id) if not member.user.is_bot]
    chat = await bot.get_chat(chat_id)
    prefix = f"perm:{chat_id}:"
    if not target_id:
        pages = max(1, (len(administrators) + 7) // 8)
        page = min(max(page, 0), pages - 1)
        rows = [[InlineKeyboardButton(
            ("Owner · " if member.status == ChatMemberStatus.OWNER else "Admin · ") + member.user.full_name[:40],
            callback_data=prefix + f"{member.user.id}:c:0")]
            for member in administrators[page * 8:(page + 1) * 8]]
        if pages > 1:
            rows.append([InlineKeyboardButton("Previous", callback_data=prefix + f"0:c:{max(0,page-1)}"),
                         InlineKeyboardButton("Next", callback_data=prefix + f"0:c:{min(pages-1,page+1)}")])
        return f"PERMISSIONS\n{escape(chat.title or 'Group')}\n\nSelect an administrator or yourself.\nOnly the current group owner can change these settings.", InlineKeyboardMarkup(rows)
    target = next((member for member in administrators if member.user.id == target_id), None)
    if not target:
        return await permission_panel(bot, chat_id)
    owner = target.status == ChatMemberStatus.OWNER
    options = [(name, "/" + name) for name in PERMISSION_COMMANDS] if tab == "c" else BENEFIT_OPTIONS
    pages = max(1, (len(options) + 7) // 8)
    page = min(max(page, 0), pages - 1)
    rows = [[InlineKeyboardButton("Commands", callback_data=prefix + f"{target_id}:c:0"),
             InlineKeyboardButton("Benefits", callback_data=prefix + f"{target_id}:b:0")]]
    for index in range(page * 8, min(len(options), (page + 1) * 8)):
        key, label = options[index]
        default = tab == "c" and key not in OWNER_CAPABILITIES
        enabled = (owner and tab == "c") or permission_enabled(chat_id, target_id, ("command:" if tab == "c" else "benefit:") + key, default)
        rows.append([InlineKeyboardButton(("ON · " if enabled else "OFF · ") + label,
            callback_data=prefix + f"{target_id}:{tab}:{page}:{index}:{int(not enabled)}")])
    if pages > 1:
        rows.append([InlineKeyboardButton("Previous", callback_data=prefix + f"{target_id}:{tab}:{max(0,page-1)}"),
                     InlineKeyboardButton("Next", callback_data=prefix + f"{target_id}:{tab}:{min(pages-1,page+1)}")])
    rows.append([InlineKeyboardButton("All administrators", callback_data=prefix + "0:c:0")])
    return (f"PERMISSIONS · {escape(chat.title or 'Group')}\n{escape(target.user.full_name)} · ID {target_id}\n\n"
            + ("Commands" if tab == "c" else "Benefits") + f" · Page {page+1}/{pages}\nTap a switch to save immediately.\n"
            "The owner always retains command access. Admin rewards stay OFF unless enabled.\n"
            "Activity enables activity rankings; points determine supporter tiers.\n"
            "Turning a benefit off stops future earnings; it does not erase existing records."), InlineKeyboardMarkup(rows)


async def permissions_command(update, context):
    if not is_group(update) or not is_approved_group(update.effective_chat.id) or not await is_group_owner(update, context):
        return
    await quietly_delete_message(update.effective_message)
    text, markup = await permission_panel(context.bot, update.effective_chat.id)
    try:
        await context.bot.send_message(update.effective_user.id, text, parse_mode="HTML", reply_markup=markup)
    except (Forbidden, BadRequest):
        # Telegram cannot deliver unsolicited private messages. No settings are
        # disclosed publicly; only a personal Start link is shown when necessary.
        await context.bot.send_message(update.effective_chat.id, "Owner: open the bot privately, press Start, then use /permissions again.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Open bot", url=f"https://t.me/{context.bot.username}?start=permissions")]]))


async def permissions_callback(update, context):
    query = update.callback_query
    try:
        parts = query.data.split(":")
        if len(parts) not in {5, 7} or parts[0] != "perm":
            raise ValueError
        chat_id, target_id, tab, page = int(parts[1]), int(parts[2]), parts[3], int(parts[4])
        if tab not in {"c", "b"} or not update.effective_chat or update.effective_chat.type != ChatType.PRIVATE:
            raise ValueError
        if update.effective_chat.id != update.effective_user.id or not is_approved_group(chat_id) or not await is_owner_for_chat(chat_id, update.effective_user.id, context):
            await query.answer("Only the current group owner can use this panel.", show_alert=True)
            return
        if len(parts) == 7:
            member = await context.bot.get_chat_member(chat_id, target_id)
            if member.status not in ADMIN_STATUSES or member.user.is_bot:
                raise ValueError
            index, enabled = int(parts[5]), int(parts[6])
            options = [(name, name) for name in PERMISSION_COMMANDS] if tab == "c" else BENEFIT_OPTIONS
            if not 0 <= index < len(options) or enabled not in {0, 1}:
                raise ValueError
            if tab == "c" and member.status == ChatMemberStatus.OWNER:
                await query.answer("The owner always retains all command rights.", show_alert=True)
                return
            save_permission(chat_id, target_id, ("command:" if tab == "c" else "benefit:") + options[index][0], enabled, update.effective_user.id)
            try:
                await sync_admin_permission_menu(context.bot, chat_id, member)
            except TelegramError:
                logger.warning("Permission saved, but menu sync failed in %s", chat_id)
        await query.answer("Saved" if len(parts) == 7 else None)
        text, markup = await permission_panel(context.bot, chat_id, target_id, tab, page)
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest as error:
            if "message is not modified" not in str(error).lower():
                raise
    except (ValueError, IndexError):
        await query.answer("This panel control is no longer valid.", show_alert=True)


def _hidecom_options() -> list[BotCommand]:
    seen = set()
    options = []
    for command in MEMBER_MENU_COMMANDS + ADMIN_MENU_COMMANDS:
        if command.command not in seen:
            options.append(command)
            seen.add(command.command)
    return options


def _hidecom_button(chat_id: int, page: int, scope: str, command: str, enabled: bool) -> InlineKeyboardButton:
    state = "ON" if enabled else "OFF"
    return InlineKeyboardButton(
        f"{VISIBILITY_SCOPES[scope]}: {state}",
        callback_data=f"hcom:{chat_id}:{page}:{scope}:{command}:{int(not enabled)}",
    )


def hidecom_panel(chat_id: int, page: int = 0):
    """Build the owner-only visibility dashboard for one approved group."""
    options = _hidecom_options()
    page_size = 5
    pages = max(1, (len(options) + page_size - 1) // page_size)
    page = min(max(page, 0), pages - 1)
    rows = []
    for command in options[page * page_size:(page + 1) * page_size]:
        rows.append([InlineKeyboardButton(f"/{command.command} · {command.description[:25]}", callback_data=f"hcomnoop:{chat_id}:{page}")])
        member_visible = command.command in {item.command for item in MEMBER_MENU_COMMANDS}
        rows.append([
            (_hidecom_button(chat_id, page, "global_member", command.command,
                             command_visibility_enabled(None, "member", command.command))
             if member_visible else InlineKeyboardButton("All members: N/A", callback_data=f"hcomnoop:{chat_id}:{page}")),
            _hidecom_button(chat_id, page, "global_admin", command.command,
                            command_visibility_enabled(None, "admin", command.command)),
        ])
        rows.append([
            (_hidecom_button(chat_id, page, "group_member", command.command,
                             command_visibility_enabled(chat_id, "member", command.command))
             if member_visible else InlineKeyboardButton("This group members: N/A", callback_data=f"hcomnoop:{chat_id}:{page}")),
            _hidecom_button(chat_id, page, "group_admin", command.command,
                            command_visibility_enabled(chat_id, "admin", command.command)),
        ])
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton("Previous", callback_data=f"hcomnav:{chat_id}:{page - 1}"))
    if page + 1 < pages:
        navigation.append(InlineKeyboardButton("Next", callback_data=f"hcomnav:{chat_id}:{page + 1}"))
    if navigation:
        rows.append(navigation)
    return (
        f"COMMAND VISIBILITY\n{escape(str(chat_id))}\n\n"
        "Choose which slash commands appear in each menu.\n"
        "All members/admins changes the default menu. This group changes only this approved group.\n"
        "This controls menu visibility; typed commands still follow their normal permission checks.\n\n"
        f"Page {page + 1}/{pages}",
        InlineKeyboardMarkup(rows),
    )


async def sync_command_visibility_menus(bot, chat_id: int) -> None:
    """Apply global/group visibility to Telegram's menu scopes and admin member menus."""
    await bot.set_my_commands(
        visible_commands_for_scope(chat_id, "member"),
        scope=BotCommandScopeChat(chat_id),
    )
    await bot.set_my_commands(
        visible_commands_for_scope(chat_id, "admin"),
        scope=BotCommandScopeChatAdministrators(chat_id),
    )
    try:
        administrators = await bot.get_chat_administrators(chat_id)
    except TelegramError:
        return
    for administrator in administrators:
        if administrator.status == ChatMemberStatus.ADMINISTRATOR and not administrator.user.is_bot:
            await sync_admin_permission_menu(bot, chat_id, administrator)


async def refresh_all_visibility_menus(bot) -> None:
    """Refresh global scopes and every approved group's specific override."""
    await bot.set_my_commands(
        visible_commands_for_scope(None, "member"),
        scope=BotCommandScopeAllGroupChats(),
    )
    await bot.set_my_commands(
        visible_commands_for_scope(None, "admin"),
        scope=BotCommandScopeAllChatAdministrators(),
    )
    for chat_id in registered_group_ids():
        if is_approved_group(chat_id):
            try:
                await sync_command_visibility_menus(bot, chat_id)
            except TelegramError:
                logger.warning("Could not refresh command visibility for group %s", chat_id)


async def hidecom_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Open the private owner dashboard for command menu visibility."""
    if not is_group(update) or not is_approved_group(update.effective_chat.id) or not await is_group_owner(update, context):
        return
    await quietly_delete_message(update.effective_message)
    text, markup = hidecom_panel(update.effective_chat.id)
    try:
        await context.bot.send_message(update.effective_user.id, text, reply_markup=markup)
    except (Forbidden, BadRequest):
        await context.bot.send_message(
            update.effective_chat.id,
            "Owner: open the bot privately, press Start, then send /hidecom again. The visibility dashboard was not posted here.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Open bot", url=f"https://t.me/{context.bot.username}?start=hidecom")]
            ]),
        )


async def hidecom_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    parts = (query.data or "").split(":")
    if not update.effective_user or not update.effective_chat or update.effective_chat.type != ChatType.PRIVATE \
            or update.effective_chat.id != update.effective_user.id:
        await query.answer("Use this dashboard in the owner's private chat.", show_alert=True)
        return
    try:
        if parts[0] == "hcomnoop" and len(parts) == 3:
            chat_id = int(parts[1])
            if not is_approved_group(chat_id) or not await is_owner_for_chat(chat_id, update.effective_user.id, context):
                raise ValueError
            await query.answer()
            return
        if parts[0] == "hcomnav" and len(parts) == 3:
            chat_id, page = int(parts[1]), int(parts[2])
            if not is_approved_group(chat_id) or not await is_owner_for_chat(chat_id, update.effective_user.id, context):
                raise ValueError
            await query.answer()
            text, markup = hidecom_panel(chat_id, page)
            await query.edit_message_text(text, reply_markup=markup)
            return
        if parts[0] != "hcom" or len(parts) != 6:
            raise ValueError
        chat_id, page, scope, command, enabled = int(parts[1]), int(parts[2]), parts[3], parts[4], int(parts[5])
        if (scope not in VISIBILITY_SCOPES or enabled not in {0, 1}
                or not is_approved_group(chat_id)
                or not await is_owner_for_chat(chat_id, update.effective_user.id, context)):
            raise ValueError
        valid_commands = _visibility_commands("admin" if scope.endswith("admin") else "member")
        if command not in valid_commands:
            raise ValueError
        save_command_visibility(scope, chat_id, command, bool(enabled), update.effective_user.id)
        if scope.startswith("global_"):
            await refresh_all_visibility_menus(context.bot)
        else:
            await sync_command_visibility_menus(context.bot, chat_id)
        await query.answer("Saved")
        text, markup = hidecom_panel(chat_id, page)
        await query.edit_message_text(text, reply_markup=markup)
    except (ValueError, IndexError, TelegramError):
        await query.answer("This visibility control is no longer valid.", show_alert=True)


async def configure_owner_command_menu(bot, chat_id: int, force: bool = False) -> None:
    """Give only the actual owner the owner-only command menu for one group."""
    if not is_approved_group(chat_id):
        return
    try:
        administrators = await bot.get_chat_administrators(chat_id)
    except TelegramError:
        logger.warning("Could not retrieve the group owner to configure commands in chat %s", chat_id)
        return
    owner = next(
        (administrator.user for administrator in administrators if administrator.status == ChatMemberStatus.OWNER),
        None,
    )
    if not owner:
        logger.warning("No group owner was returned while configuring commands in chat %s", chat_id)
        return
    if not force and owner_command_menu_cache.get(chat_id) == owner.id:
        return
    try:
        developer = await bot.get_chat_member(chat_id, developer_id())
        if developer.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
            await bot.set_my_commands(OWNER_MENU_COMMANDS, scope=BotCommandScopeChatMember(chat_id, developer_id()))
    except TelegramError:
        logger.warning("Could not configure the developer command menu in chat %s", chat_id)
    previous_owner_id = owner_command_scope_owner(chat_id)
    if previous_owner_id and previous_owner_id != owner.id:
        try:
            await bot.delete_my_commands(
                scope=BotCommandScopeChatMember(chat_id, previous_owner_id)
            )
        except TelegramError:
            logger.warning("Could not clear the former owner's command menu in chat %s", chat_id)
    try:
        await bot.set_my_commands(
            OWNER_MENU_COMMANDS, scope=BotCommandScopeChatMember(chat_id, owner.id)
        )
    except TelegramError:
        logger.warning("Could not configure the owner command menu in chat %s", chat_id)
        return
    save_owner_command_scope(chat_id, owner.id)
    owner_command_menu_cache[chat_id] = owner.id
    logger.info("Configured owner-only command menu in chat %s", chat_id)
    for administrator in administrators:
        if administrator.status == ChatMemberStatus.ADMINISTRATOR and not administrator.user.is_bot:
            try:
                await sync_admin_permission_menu(bot, chat_id, administrator)
            except TelegramError:
                logger.warning("Could not refresh admin permissions menu in %s", chat_id)


async def refresh_owner_command_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Refresh an owner menu when the bot joins or Telegram reports an ownership change."""
    membership = update.chat_member or update.my_chat_member
    chat = update.effective_chat
    if not membership or not chat or chat.type not in GROUP_TYPES or not is_approved_group(chat.id):
        return
    if update.chat_member and membership.new_chat_member.status not in ADMIN_STATUSES:
        if membership.old_chat_member.status in ADMIN_STATUSES:
            with database() as connection:
                connection.execute("DELETE FROM admin_permissions WHERE chat_id=? AND user_id=?", (chat.id, membership.new_chat_member.user.id))
        try:
            await context.bot.delete_my_commands(scope=BotCommandScopeChatMember(chat.id, membership.new_chat_member.user.id))
        except TelegramError:
            logger.warning("Could not clear a former administrator's menu")
    if update.my_chat_member or update.chat_member:
        owner_command_menu_cache.pop(chat.id, None)
        await configure_owner_command_menu(context.bot, chat.id)


async def configure_command_menu(application: Application) -> None:
    """Clear prior menus, then show only the approved member/admin command lists."""
    try:
        # Each scope is reset first, so removed commands cannot remain in Telegram's / menu.
        await application.bot.delete_my_commands(scope=BotCommandScopeDefault())
        await application.bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
        await application.bot.delete_my_commands(scope=BotCommandScopeAllGroupChats())
        await application.bot.delete_my_commands(scope=BotCommandScopeAllChatAdministrators())
        await application.bot.set_my_commands(
            visible_commands_for_scope(None, "member"), scope=BotCommandScopeAllGroupChats()
        )
        # Telegram uses the more-specific admin scope first, so admins receive this full list.
        await application.bot.set_my_commands(
            visible_commands_for_scope(None, "admin"), scope=BotCommandScopeAllChatAdministrators()
        )
        for chat_id in registered_group_ids():
            await configure_owner_command_menu(application.bot, chat_id, force=True)
            await sync_command_visibility_menus(application.bot, chat_id)
        logger.info("Cleared old menus and configured member/admin command menus")
    except TelegramError:
        logger.exception("Could not configure Telegram command menus")


RANKING_POST_INTERVAL = 2 * 60 * 60


def claim_ranking_post(chat_id, kind, now):
    with database() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS ranking_post_schedule "
            "(chat_id INTEGER, kind TEXT, next_due REAL NOT NULL, PRIMARY KEY(chat_id,kind))"
        )
        connection.execute(
            "INSERT OR IGNORE INTO ranking_post_schedule VALUES (?,?,?)",
            (chat_id, kind, now + RANKING_POST_INTERVAL),
        )
        result = connection.execute(
            "UPDATE ranking_post_schedule SET next_due=? WHERE chat_id=? AND kind=? AND next_due<=?",
            (now + 300, chat_id, kind, now),
        )
        return result.rowcount == 1


def finish_ranking_post(chat_id, kind, now):
    with database() as connection:
        connection.execute(
            "UPDATE ranking_post_schedule SET next_due=? WHERE chat_id=? AND kind=?",
            (now + RANKING_POST_INTERVAL, chat_id, kind),
        )


async def publish_scheduled_ranking(telegram_bot, chat_id, kind):
    from types import SimpleNamespace
    chat = await telegram_bot.get_chat(chat_id)
    if chat.type not in GROUP_TYPES:
        return
    excluded = await ranking_excluded_admins(chat_id, SimpleNamespace(bot=telegram_bot))
    if kind == "leaderboard":
        entries = leaderboard(chat_id, "points", limit=10, excluded_ids=excluded)
        await mark_ranking_supporters(telegram_bot, entries)
        avatars = await member_avatars(telegram_bot, entries)
        panel = await asyncio.to_thread(
            leaderboard_card, "Points leaderboard", chat.title or "Group ranking",
            entries, "points", "points", None, animated=False, avatars=avatars,
        )
    else:
        today = chatter_period_leaderboard(chat_id, "today", limit=3, excluded_ids=excluded)
        month = chatter_period_leaderboard(chat_id, "month", limit=3, excluded_ids=excluded)
        await mark_ranking_supporters(telegram_bot, today + month)
        avatars = await member_avatars(telegram_bot, today + month)
        panel = await asyncio.to_thread(
            chat_race_update_card, chat.title or "Group activity",
            today, month, avatars=avatars,
        )
    sent = await telegram_bot.send_photo(
        chat_id, photo=panel,
        caption="Chatters · Two-hour update" if kind == "chatters" else "🏆 Leaderboard · Two-hour update",
    )
    if not sent:
        raise RuntimeError("Ranking delivery was not confirmed")


async def scheduled_ranking_tick(telegram_bot):
    groups = set(registered_group_ids()) | approved_group_ids()
    for chat_id in sorted(groups):
        if not is_approved_group(chat_id) or not subscriptions.feature(chat_id, "economy"):
            continue
        for kind in ("chatters",):
            if not claim_ranking_post(chat_id, kind, time.time()):
                continue
            try:
                await publish_scheduled_ranking(telegram_bot, chat_id, kind)
                finish_ranking_post(chat_id, kind, time.time())
            except Exception:
                # Each panel retries after five minutes; failure cannot stop other groups.
                logger.warning("Scheduled %s delivery failed in group %s", kind, chat_id)


async def scheduled_ranking_loop(telegram_bot):
    while True:
        try:
            await scheduled_ranking_tick(telegram_bot)
        except Exception:
            logger.warning("Scheduled ranking cycle failed; retrying next minute")
        await asyncio.sleep(60)

async def start_bot_services(application: Application) -> None:
    """Catch up missed midnight resets and start the daily reset service."""
    reset_expired_warnings()
    enforce_warning_cap()
    application.bot_data["warning_reset_task"] = asyncio.create_task(daily_warning_reset_loop())
    await configure_command_menu(application)
    await configure_private_app(application.bot)
    await scan_existing_other_bots(application.bot)
    application.bot_data['ranking_post_task'] = asyncio.create_task(scheduled_ranking_loop(application.bot))
    import scheduled_promotions
    from types import SimpleNamespace
    promotion_context=SimpleNamespace(bot=application.bot)
    async def promotion_allowed(chat_id,user_id):
        return await command_allowed_for_user(chat_id,user_id,'promote',promotion_context)
    application.bot_data['promotion_task']=asyncio.create_task(scheduled_promotions.run(DB_PATH,application.bot,is_approved_group,promotion_allowed))
    if subscription_launch.available():
        application.bot_data['subscription_reminders'] = asyncio.create_task(subscription_reminder_loop(application.bot))


async def configure_private_app(bot):
    """Set Telegram's before-Start description and persistent private app button."""
    try:
        await bot.set_my_description(
            "Welcome to BANNER — the BAN command chat bot.\n\n"
            "Your profile and coin balance\n"
            "Daily claims, activity and streaks\n"
            "Referral invitations and group rankings\n"
            "Cashout requests\n"
            "Permission-based staff dashboards\n\n"
            "Press Start, then Open Mini App. You must belong to an approved group to access its dashboard."
        )
        await bot.set_my_short_description("BAN command chat: claims, activity, referrals, rankings and your member dashboard.")
        url = os.getenv("MINI_APP_URL", "").strip()
        if url.startswith("https://"):
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Open Mini App", web_app=WebAppInfo(url=url)))
    except TelegramError:
        logger.exception("Could not configure the private Mini App welcome and menu")


async def stop_bot_services(application: Application) -> None:
    promotion_task=application.bot_data.pop('promotion_task',None)
    if promotion_task is not None:
        promotion_task.cancel()
        await asyncio.gather(promotion_task,return_exceptions=True)
    ranking_task = application.bot_data.pop('ranking_post_task', None)
    if ranking_task is not None:
        ranking_task.cancel()
        await asyncio.gather(ranking_task, return_exceptions=True)
    reminder_task = application.bot_data.pop('subscription_reminders', None)
    if reminder_task is not None:
        reminder_task.cancel()
        await asyncio.gather(reminder_task, return_exceptions=True)
    task = application.bot_data.pop("warning_reset_task", None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def plans_keyboard():
    url = os.getenv('MINI_APP_URL', '').strip().rstrip('/') + '/plans'
    return InlineKeyboardMarkup([[InlineKeyboardButton('Plans & one-hour trial', web_app=WebAppInfo(url=url))]])


async def group_id_command(update, context):
    if not is_group(update):
        await update.effective_message.reply_text('Send /groupid inside the group you want to connect, not in this private chat.')
        raise ApplicationHandlerStop
    if not subscription_launch.available():
        await update.effective_message.reply_text(f'Your group ID: {update.effective_chat.id}', parse_mode=None)
        raise ApplicationHandlerStop
    await update.effective_message.reply_text(
        f'📋 <b>Your group ID</b>\n\n<code>{update.effective_chat.id}</code>\n\n'
        'Copy the entire number, including the minus sign. Return to Plans, paste it into the group-ID field, then start your trial or connect your paid plan. Only the group owner can connect it.',
        parse_mode='HTML')
    raise ApplicationHandlerStop


async def plans_command(update, context):
    if not subscription_launch.available():
        await update.effective_message.reply_text(subscription_launch.UNAVAILABLE)
        return
    if is_group(update):
        await update.effective_message.reply_text('Choose your plan privately.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Open Plans', url=f'https://t.me/{context.bot.username}?start=plans')]]))
        return
    subscriptions.reminders(update.effective_user.id, subscriptions.status(update.effective_user.id)['reminders'])
    await update.effective_message.reply_text(
        '✨ <b>GC PLANS</b>\nYour community. Your tools. Your choice.\n\n'
        '<b>🌱 Hobby · 1 group</b>\nModeration &amp; basic dashboard\n⭐ <b>250</b> / 30 days · ⭐ <b>1,450</b> / 6 months\n\n'
        '<b>🚀 Plus · 1 group</b>\nHobby + claims, referrals &amp; rankings\n⭐ <b>500</b> / 30 days · ⭐ <b>2,950</b> / 6 months\n\n'
        '<b>👑 Pro · 2 groups</b>\nPlus + advanced reviews &amp; admin controls\n⭐ <b>1,500</b> / 30 days · ⭐ <b>8,950</b> / 6 months\n\n'
        '🎁 <b>Try it free for 1 hour</b>\nExplore all customer-facing Pro tools in one group.\n\n'
        '💫 Save ⭐ <b>50</b> on every six-month purchase.\nPrepaid access · No automatic renewal\n\n'
        '👇 Choose a plan or start your trial below.\n/stopreminders — stop daily upgrade suggestions',
        parse_mode='HTML', reply_markup=plans_keyboard())


async def stop_reminders_command(update, context):
    subscriptions.reminders(update.effective_user.id, False)
    await update.effective_message.reply_text('Upgrade reminders stopped. You can still open /plans anytime.')


async def payment_support_command(update, context):
    user = update.effective_user
    if not context.args:
        await update.effective_message.reply_text('Send /paysupport followed by your payment issue and receipt reference. Never send passwords or bot tokens.')
        return
    text = ' '.join(context.args)[:1500]
    try:
        await context.bot.send_message(developer_id(), f'Payment support · user {user.id}\n{text}')
    except TelegramError:
        await update.effective_message.reply_text('Support delivery failed. Please retry later; your payment receipt remains available in Telegram.')
        return
    await update.effective_message.reply_text('Your payment issue has been sent for review.')


async def stars_checkout(update, context):
    query = update.pre_checkout_query
    if not subscription_launch.available():
        await query.answer(ok=False, error_message=subscription_launch.UNAVAILABLE)
        return
    valid = subscriptions.valid_order(query.invoice_payload, query.from_user.id, query.currency, query.total_amount)
    if valid:
        with subscriptions.db() as con:
            deal=con.execute('SELECT chat_id FROM peer_deals WHERE payload=?',(query.invoice_payload,)).fetchone()
        if deal:
            try:
                member,own=await asyncio.wait_for(asyncio.gather(context.bot.get_chat_member(deal['chat_id'],query.from_user.id),context.bot.get_chat_member(deal['chat_id'],context.bot.id)),timeout=7)
                valid=member.status==ChatMemberStatus.OWNER and own.status==ChatMemberStatus.ADMINISTRATOR
            except (TelegramError,TimeoutError):
                valid=False
    await query.answer(ok=valid, error_message=None if valid else 'This order is invalid or expired. Please reopen Plans.')


async def refund_cancelled_payment(update,context,payment):
    state=peer_deals.begin_cancel_refund(payment.telegram_payment_charge_id,update.effective_user.id,payment.invoice_payload)
    refunded=state=='refunded'
    if state=='new':
        try:
            refunded=bool(await context.bot.refund_star_payment(user_id=update.effective_user.id,telegram_payment_charge_id=payment.telegram_payment_charge_id))
        except TelegramError:
            logger.exception('Late payment for cancelled request requires refund review')
            refunded=False
        peer_deals.finish_cancel_refund(payment.telegram_payment_charge_id,refunded)
    message='Your payment arrived after the request was cancelled. The Stars payment has been refunded; no new access was activated.' if refunded else 'Your payment arrived after the request was cancelled. No new access was activated, and the refund needs review. Please use /paysupport with your receipt; do not pay again.'
    await update.effective_message.reply_text(message)


async def stars_payment(update, context):
    payment = update.effective_message.successful_payment
    if not subscription_launch.available():
        with subscriptions.db() as con:
            previously_recorded = con.execute('SELECT 1 FROM star_orders WHERE charge=? AND user_id=? AND paid=1', (payment.telegram_payment_charge_id, update.effective_user.id)).fetchone()
        if previously_recorded:
            await update.effective_message.reply_text('Your previous payment is already recorded. New subscriptions are unavailable.')
            return
        state = peer_deals.begin_cancel_refund(payment.telegram_payment_charge_id, update.effective_user.id, payment.invoice_payload)
        refunded = state == 'refunded'
        if state == 'new':
            try:
                refunded = bool(await context.bot.refund_star_payment(user_id=update.effective_user.id, telegram_payment_charge_id=payment.telegram_payment_charge_id))
            except TelegramError:
                logger.exception('Payment received while subscriptions are paused needs refund review')
            peer_deals.finish_cancel_refund(payment.telegram_payment_charge_id, refunded)
        await update.effective_message.reply_text('Subscriptions are unavailable. Your Stars payment was refunded; no subscription was activated.' if refunded else 'Subscriptions are unavailable. No subscription was activated. Your payment needs refund review; use /paysupport with your receipt and do not pay again.')
        return
    try:
        subscriptions.fulfil(payment.invoice_payload, update.effective_user.id, payment.currency, payment.total_amount, payment.telegram_payment_charge_id)
    except (ValueError, sqlite3.IntegrityError):
        if peer_deals.cancelled_payment(payment.invoice_payload,update.effective_user.id,payment.currency,payment.total_amount):
            await refund_cancelled_payment(update,context,payment)
            return
        logger.exception('Payment requires manual reconciliation')
        await update.effective_message.reply_text('Your payment needs review. Please use /paysupport with your receipt. Do not pay again.')
        return
    current=subscriptions.status(update.effective_user.id)
    message='🤝 Custom payment confirmed. Your agreed access is active and your requested group is connected. Open Plans → Peer-to-Peer to view the deal.' if current.get('custom') else 'Payment confirmed. Open Plans to attach your group. Existing group connections remain active within your plan limit.'
    await update.effective_message.reply_text(message, reply_markup=plans_keyboard())


async def subscription_guard(update, context):
    if not subscription_launch.available():
        return
    chat = update.effective_chat
    if not chat or chat.type not in GROUP_TYPES or subscriptions.legacy(chat.id):
        return
    if not subscriptions.group_plan(chat.id):
        await send_unapproved_group_notice(chat, context)
        if update.callback_query:
            await update.callback_query.answer('An active group plan is required.', show_alert=True)
        raise ApplicationHandlerStop
    message = update.effective_message
    if message and (message.text or '').startswith('/'):
        command = message.text.split()[0].split('@')[0][1:].lower()
        if not subscriptions.command_enabled(chat.id, requested_command(update)):
            await message.reply_text('Your plan does not include this command. Use /plans to upgrade.')
            raise ApplicationHandlerStop
    if update.callback_query and not subscriptions.feature(chat.id, 'economy'):
        await update.callback_query.answer('Upgrade to Plus to use interactive rewards and group tools.', show_alert=True)
        raise ApplicationHandlerStop


def countdown_panel(account, now=None):
    now = int(time.time()) if now is None else int(now)
    remaining = max(0,account['expires']-now)
    minutes = (remaining+59)//60
    days, minutes = divmod(minutes,1440)
    hours, minutes = divmod(minutes,60)
    time_left = ' · '.join(text for amount,text in [(days,f'{days}d'),(hours,f'{hours}h'),(minutes,f'{minutes}m')] if amount) or 'Less than a minute'
    total = max(1,account['expires']-account['started'])
    segments = min(10,max(0,(remaining*10+total-1)//total))
    progress = '🟪'*segments+'⬜'*(10-segments)
    trial = account['plan'] == 'trial'
    title = '🎁 YOUR GC TRIAL' if trial else '⏳ YOUR GC MEMBERSHIP'
    if account['urgent']:
        title = '⏰ FINAL 5 MINUTES · GC TRIAL' if trial else '⏰ RENEWAL COUNTDOWN · GC'
    message = f'<b>{title}</b>\n━━━━━━━━━━━━━━━━\n\n<b>{"Trial" if trial else account["plan"].title()} access</b>\n⏱ <b>{time_left} remaining</b>\n{progress}\n\n'
    if trial:
        message += 'You’re exploring the bot on a <b>free trial</b>. Keep your community’s tools running by choosing the plan that fits your group.\n\n🌱 <b>Hobby</b> · moderation &amp; basic dashboard\n⭐ <b>250</b> / 30 days\n\n🚀 <b>Plus</b> · claims, referrals &amp; rankings\n⭐ <b>500</b> / 30 days\n\n👑 <b>Pro</b> · advanced reviews &amp; 2 groups\n⭐ <b>1,500</b> / 30 days\n\n'
        if account['urgent']:
            message += '<b>Your trial ends in five minutes or less.</b> Choose a plan before it ends to avoid a pause in group access.\n\n'
    else:
        plan = account['plan']
        if account.get('custom'):
            message += '🤝 <b>You’re on a negotiated Peer-to-Peer deal.</b> Open Plans → Peer-to-Peer to discuss another duration, feature bundle or renewal with the owner. Standard plans are also available below.\n\n'
        message += f'Keep your group connected with <b>{plan.title()}</b>.\n⭐ <b>{subscriptions.price(plan,1):,}</b> / 30 days\n⭐ <b>{subscriptions.price(plan,6):,}</b> / 6 months\n\n'
        if account['urgent']:
            message += '<b>Renew before expiry to keep your group’s tools available.</b> Your group records are retained if access pauses.\n\n'
        if plan == 'hobby':
            message += '🚀 <b>Ready for Plus?</b> Add daily claims, streaks, referrals and activity rankings.\n⭐ <b>500</b> / 30 days · ⭐ <b>2,950</b> / 6 months\n\n👑 Pro adds advanced reviews and <b>2 groups</b>.\n⭐ <b>1,500</b> / 30 days · ⭐ <b>8,950</b> / 6 months\n\n'
        elif plan == 'plus':
            message += '👑 <b>Grow with Pro</b> Manage two groups, explore referral sequences and use advanced account-evidence reviews and admin controls.\n⭐ <b>1,500</b> / 30 days · ⭐ <b>8,950</b> / 6 months\n\n'
        else:
            message += '👑 <b>You already have our highest plan.</b> Renew Pro to keep advanced tools and two-group access.\n\n'
        message += '✨ Renewals and upgrades keep your remaining paid days.\n\n'
    return message+'💫 Save ⭐ <b>50</b> with a six-month plan.\nPrepaid access · No automatic renewal\n\n👇 Open /plans to continue\n/stopreminders — stop promotional countdowns'


async def send_countdown_panels(bot):
    if not subscription_launch.available():
        return
    for account in subscriptions.countdown_due():
        if not subscriptions.claim_countdown(account):
            continue
        try:
            await bot.send_message(account['user_id'], countdown_panel(account), parse_mode='HTML', reply_markup=plans_keyboard())
            subscriptions.reminder_sent(account['user_id'])
        except Forbidden:
            subscriptions.reminders(account['user_id'],False)
        except TelegramError:
            subscriptions.retry_countdown(account)
            logger.warning('Countdown delivery will retry for %s',account['user_id'])
        await asyncio.sleep(.1)


async def subscription_reminder_loop(bot):
    if not subscription_launch.available():
        return
    while True:
        await send_countdown_panels(bot)
        for account in subscriptions.expired_accounts():
            subscriptions.expiry_notified(account['user_id'], account['expires'])
            if subscriptions.status(account['user_id'])['active']:
                continue
            try:
                await bot.send_message(account['user_id'], 'Your GC trial or plan has expired. Bot access is paused for your connected groups. Open Plans to purchase or renew access. Your existing group records are kept.', reply_markup=plans_keyboard())
                subscriptions.reminder_sent(account['user_id'])
            except Forbidden:
                subscriptions.reminders(account['user_id'], False)
            except TelegramError:
                logger.warning('Could not deliver expiry notice to %s', account['user_id'])
        for account in subscriptions.reminder_recipients():
            user_id = account['user_id']
            subscriptions.reminder_sent(user_id)
            if account['expires'] > time.time() and account['plan'] == 'plus':
                advertisement = '👑 <b>TAKE YOUR GROUP TO PRO</b>\n\nManage <b>2 groups</b>, explore referral sequences and review account evidence with advanced admin controls.\n\n⭐ <b>1,500</b> / 30 days\n⭐ <b>8,950</b> / 6 months · Save ⭐ <b>50</b>\n\n✨ Your remaining paid days are kept when you upgrade.'
            elif account['expires'] > time.time() and account['plan'] == 'hobby':
                advertisement = '🚀 <b>UNLOCK MORE WITH PLUS</b>\n\nAdd daily claims, streaks, referrals and activity rankings to your group.\n⭐ <b>500</b> / 30 days · ⭐ <b>2,950</b> / 6 months\n\n👑 <b>Need even more?</b>\nPro adds advanced reviews and <b>2 groups</b>.\n⭐ <b>1,500</b> / 30 days · ⭐ <b>8,950</b> / 6 months\n\n💫 Six-month plans save ⭐ <b>50</b>. Upgrades keep your remaining paid days.'
            else:
                advertisement = '✨ <b>BUILD A BETTER COMMUNITY WITH GC</b>\n\n🌱 <b>Hobby</b> — moderation &amp; basic dashboard\n⭐ <b>250</b> / 30 days · 1 group\n\n🚀 <b>Plus</b> — claims, referrals &amp; rankings\n⭐ <b>500</b> / 30 days · 1 group\n\n👑 <b>Pro</b> — advanced reviews &amp; admin controls\n⭐ <b>1,500</b> / 30 days · 2 groups\n\n💫 Choose six months and save ⭐ <b>50</b>.'
            try:
                await bot.send_message(user_id, advertisement+'\n\n👇 Explore /plans\n/stopreminders — stop daily suggestions', parse_mode='HTML', reply_markup=plans_keyboard())
                subscriptions.reminder_sent(user_id)
            except Forbidden:
                subscriptions.reminders(user_id, False)
            except TelegramError:
                logger.warning('Could not deliver subscription reminder to %s', user_id)
            await asyncio.sleep(.1)
        await asyncio.sleep(60)


def main() -> None:
    load_environment_file()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing. Set it in your environment before starting the bot."
        )
    initialise_database()
    initialize_cashouts(DB_PATH)
    app = (
        Application.builder().bot(CurrencyBot(token=token))
        .post_init(start_bot_services)
        .post_stop(stop_bot_services)
        .post_shutdown(stop_bot_services)
        .build()
    )
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.IS_AUTOMATIC_FORWARD, deduplicate_broadcast_forward), group=-14)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, other_bot_guard), group=-13)
    app.add_handler(ChatMemberHandler(other_bot_guard, ChatMemberHandler.CHAT_MEMBER), group=-13)
    app.add_handler(CommandHandler("removebots", removebots_command))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & (filters.TEXT | filters.CAPTION), language_script_guard), group=-12)
    app.add_handler(CommandHandler('groupid', group_id_command), group=-11)
    app.add_handler(MessageHandler(filters.ALL, subscription_guard), group=-10)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE, private_broadcast_reply), group=-9)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE, private_rules_reply), group=-8)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
                                   minute_spam_guard), group=-7)
    app.add_handler(CallbackQueryHandler(subscription_guard), group=-10)
    app.add_handler(PreCheckoutQueryHandler(stars_checkout), group=-10)
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, stars_payment), group=-5)
    app.add_handler(CommandHandler('plans', plans_command))
    app.add_handler(CommandHandler('paysupport', payment_support_command))
    app.add_handler(CommandHandler('stopreminders', stop_reminders_command))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & (filters.TEXT | filters.CAPTION), outside_mention_guard), group=-6)
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & (filters.TEXT | filters.CAPTION), restricted_share_guard
        ),
        group=-3,
    )
    # This runs before every group command and normal-message handler. Unapproved
    # groups are deliberately silent and receive no stored settings or activity.
    app.add_handler(MessageHandler(filters.ALL, approved_group_guard), group=-2)
    app.add_handler(
        ChatMemberHandler(approved_group_guard, ChatMemberHandler.MY_CHAT_MEMBER), group=-2
    )
    app.add_handler(
        ChatMemberHandler(approved_group_guard, ChatMemberHandler.CHAT_MEMBER), group=-2
    )
    app.add_handler(MessageHandler(filters.ALL, private_chat_guard), group=-1)
    app.add_handler(MessageHandler(filters.COMMAND, admin_permission_guard), group=-4)
    app.add_handler(CommandHandler("permissions", permissions_command))
    app.add_handler(CommandHandler("hidecom", hidecom_command))
    app.add_handler(CommandHandler("cashout", cashout_command))
    app.add_handler(CommandHandler("cashouts", cashout_inbox_command))
    app.add_handler(CommandHandler("cancel", cashout_cancel_command))
    app.add_handler(CallbackQueryHandler(cashout_callback, pattern=r"^co:"))
    app.add_handler(CallbackQueryHandler(cashout_review_callback, pattern=r"^co-review:"))
    app.add_handler(CallbackQueryHandler(cashout_inbox_callback, pattern=r"^co-inbox:"))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, cashout_private_message))
    app.add_handler(CommandHandler("reset", reset_command))
    app.add_handler(CallbackQueryHandler(permissions_callback, pattern=r"^perm:"))
    app.add_handler(CallbackQueryHandler(hidecom_callback, pattern=r"^hcom"))
    app.add_handler(CallbackQueryHandler(reset_callback, pattern=r"^reset:"))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("guide", guide_command))
    app.add_handler(CommandHandler("rules", rules_command))
    app.add_handler(CommandHandler("setrules", setrules_command))
    app.add_handler(CommandHandler('broadcast', broadcast_command))
    app.add_handler(CommandHandler('promote', promote_command))
    app.add_handler(CommandHandler('broadcastchannel', broadcastchannel_command))
    app.add_handler(CommandHandler(["supporter", "supportgc"], supporter_command))
    app.add_handler(CommandHandler("activity", activity_command))
    app.add_handler(CommandHandler("claim", daily))
    app.add_handler(CommandHandler("streak", streak_command))
    app.add_handler(CommandHandler("topchatters", topchat_command))
    app.add_handler(CommandHandler("chatters", chatters_command))
    app.add_handler(CommandHandler("leaderboard", leaderboard_command))
    app.add_handler(CommandHandler("toprefers", toprefers_command))
    app.add_handler(CommandHandler("me", me_command))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("myrace", myrace_command))
    app.add_handler(CommandHandler("mywarns", mywarns_command))
    app.add_handler(CommandHandler("refer", refer_command))
    app.add_handler(CommandHandler("app", app_command))
    app.add_handler(CommandHandler("report", report_command))
    app.add_handler(CommandHandler("reports", reports_command))
    app.add_handler(CommandHandler("dismissreport", dismiss_report_command))
    app.add_handler(CommandHandler("dev", dev_command))
    app.add_handler(CommandHandler("quotex_po", quotex_po_command))
    app.add_handler(CommandHandler("grant", give_points))
    app.add_handler(CommandHandler("setbal", setbal_command))
    app.add_handler(CommandHandler("ban", ban))
    app.add_handler(CommandHandler("warn", warn_command))
    app.add_handler(CommandHandler("info", info_command))
    app.add_handler(CommandHandler("blockaz", blockaz_command))
    app.add_handler(CommandHandler("unwarn", unwarn_command))
    app.add_handler(CommandHandler("mute", mute))
    app.add_handler(CommandHandler("unmute", unmute))
    app.add_handler(CommandHandler("unban", unban))
    app.add_handler(CommandHandler("banned", banned_command))
    app.add_handler(CommandHandler("erase", erase_command))
    app.add_handler(CommandHandler("purge", purge_command))
    app.add_handler(CommandHandler("clear", clear_command))
    app.add_handler(CommandHandler("antiflood", antiflood_command))
    app.add_handler(CommandHandler("antiraid", antiraid_command))
    app.add_handler(CommandHandler("cleanservice", cleanservice_command))
    app.add_handler(MessageHandler(filters.StatusUpdate.ALL, clean_new_service_message), group=4)
    app.add_handler(CommandHandler("blocksticker", blocksticker_command))
    app.add_handler(CallbackQueryHandler(banned_dashboard_callback, pattern=r"^banned:"))
    app.add_handler(ChatJoinRequestHandler(approve_silent_rejoin))
    app.add_handler(ChatMemberHandler(clear_rewards_when_promoted, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(track_referral_join, ChatMemberHandler.CHAT_MEMBER), group=2)
    app.add_handler(ChatMemberHandler(track_raid, ChatMemberHandler.CHAT_MEMBER), group=3)
    app.add_handler(
        MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, moderate_message)
    )
    app.add_handler(MessageHandler(filters.Sticker.ALL, moderate_sticker))
    app.add_handler(MessageHandler(filters.ANIMATION, moderate_animation))
    app.add_handler(MessageHandler(filters.ALL, register_non_countable_message))
    app.add_handler(MessageHandler(filters.ALL, remember_group_message), group=1)
    app.add_handler(
        ChatMemberHandler(refresh_owner_command_menu, ChatMemberHandler.MY_CHAT_MEMBER), group=1
    )
    app.add_handler(
        ChatMemberHandler(refresh_owner_command_menu, ChatMemberHandler.CHAT_MEMBER), group=1
    )
    app.add_error_handler(error_handler)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
