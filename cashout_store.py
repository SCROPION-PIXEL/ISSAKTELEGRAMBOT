"""Durable, atomic reservations for owner-reviewed manual cashouts.

Initialise the existing economy tables before calling ``initialize_cashouts``.
No function in this module sends money or contacts a payment provider. The caller
must verify current group ownership before binding an owner or reviewing a request.
"""

from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re
import secrets
import sqlite3
import time


MIN_CASHOUT_COINS = 10_000
MAX_CASHOUT_COINS = 50_000
COINS_PER_USD = 250
CASHOUT_METHODS = (
    "BTC", "GRAM", "USDT/BEP20", "USDT/TRON20", "SOL", "LITECOIN",
    "USDC/TRC20", "USDT/GRAM", "BNB", "TRON",
)
OPEN_CASHOUT_STATUSES = ("preparing", "pending", "approved")


class CashoutError(ValueError):
    """An expected, safe-to-handle cashout validation or state failure."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _connection(path) -> sqlite3.Connection:
    database = sqlite3.connect(Path(path), timeout=10)
    database.row_factory = sqlite3.Row
    database.execute("PRAGMA busy_timeout = 10000")
    return database


def initialize_cashouts(path) -> None:
    """Create cashout storage without modifying balances or other records."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(_connection(path)) as database, database:
        database.execute("PRAGMA journal_mode = WAL")
        database.executescript(
            """
            CREATE TABLE IF NOT EXISTS cashout_requests (
                id TEXT PRIMARY KEY,
                confirmation_token TEXT NOT NULL UNIQUE,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL,
                username TEXT,
                coins INTEGER NOT NULL CHECK(coins BETWEEN 10000 AND 50000),
                usd_cents INTEGER NOT NULL CHECK(usd_cents > 0),
                method TEXT NOT NULL,
                address TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                    ('preparing', 'pending', 'approved', 'rejected', 'paid')),
                owner_id INTEGER,
                notified_at INTEGER,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                reviewed_at INTEGER,
                reviewed_by INTEGER,
                paid_at INTEGER,
                rejection_reason TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_cashout_group_status
                ON cashout_requests(chat_id, status, created_at);
            CREATE INDEX IF NOT EXISTS idx_cashout_member_status
                ON cashout_requests(chat_id, user_id, status);
            """
        )


def cashout_usd_cents(coins: int) -> int:
    """Convert whole coins at 250/$1, rounding the final cent half upward."""
    return int((Decimal(coins) * 100 / COINS_PER_USD).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    ))


def _validate_request(coins, method, address, confirmation_token) -> None:
    if type(coins) is not int or not MIN_CASHOUT_COINS <= coins <= MAX_CASHOUT_COINS:
        raise CashoutError("invalid_amount", "Withdraw between 10,000 and 50,000 whole coins.")
    if method not in CASHOUT_METHODS:
        raise CashoutError("invalid_method", "Choose a supported payment method.")
    if (not isinstance(address, str) or not 10 <= len(address) <= 160
            or any(not 33 <= ord(character) <= 126 for character in address)
            or any(term in address.casefold() for term in (
                "seedphrase", "privatekey", "recoveryphrase", "mnemonic"
            ))):
        raise CashoutError("invalid_address", "Provide a public wallet address, not a secret or phrase.")
    if (not isinstance(confirmation_token, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{12,128}", confirmation_token) is None):
        raise CashoutError("invalid_token", "The checkout confirmation is invalid.")


def _get_request(database, request_id) -> dict | None:
    row = database.execute(
        "SELECT * FROM cashout_requests WHERE id = ?", (request_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def get_cashout(path, request_id: str) -> dict | None:
    with closing(_connection(path)) as database:
        return _get_request(database, request_id)


def reserve_cashout(path, chat_id: int, user_id: int, display_name: str,
                    username: str | None, coins: int, method: str, address: str,
                    confirmation_token: str) -> dict:
    """Deduct spendable coins once and persist their pending manual checkout.

    Replaying the same confirmation returns its original request, including after
    rejection or payment. Reusing a token with different checkout data is rejected.
    """
    _validate_request(coins, method, address, confirmation_token)
    now = int(time.time())
    with closing(_connection(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        existing = database.execute(
            "SELECT * FROM cashout_requests WHERE confirmation_token = ?",
            (confirmation_token,),
        ).fetchone()
        if existing is not None:
            if (existing["chat_id"], existing["user_id"], existing["coins"],
                    existing["method"], existing["address"]) != (
                    chat_id, user_id, coins, method, address):
                raise CashoutError("token_conflict", "This checkout confirmation was already used.")
            return dict(existing)
        cursor = database.execute(
            "UPDATE member_stats SET points = points - ?, display_name = ?, username = ? "
            "WHERE chat_id = ? AND user_id = ? AND points >= ?",
            (coins, display_name[:128] or "Member", username[:64] if username else None,
             chat_id, user_id, coins),
        )
        if cursor.rowcount != 1:
            raise CashoutError("insufficient_balance", "Your available balance is too low for this cashout.")
        request_id = secrets.token_hex(10)
        database.execute(
            "INSERT INTO cashout_requests (id, confirmation_token, chat_id, user_id, "
            "display_name, username, coins, usd_cents, method, address, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (request_id, confirmation_token, chat_id, user_id, display_name[:128] or "Member",
             username[:64] if username else None, coins, cashout_usd_cents(coins), method,
             address, now, now),
        )
        database.execute(
            "INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at) "
            "VALUES (?, ?, ?, ?, 'cashout_hold', ?)",
            (chat_id, user_id, user_id, -coins, now),
        )
        return _get_request(database, request_id)


def list_open_cashouts(path, chat_id: int, user_id: int | None = None) -> list[dict]:
    """Reservations that must block resets/erasure until resolved."""
    query = ("SELECT * FROM cashout_requests WHERE chat_id = ? "
             "AND status IN ('preparing', 'pending', 'approved')")
    params = [chat_id]
    if user_id is not None:
        query += " AND user_id = ?"
        params.append(user_id)
    query += " ORDER BY created_at, id"
    with closing(_connection(path)) as database:
        return [dict(row) for row in database.execute(query, params)]


def list_pending_cashouts(path, chat_id: int) -> list[dict]:
    """Return the review inbox, including approvals awaiting manual payment."""
    return list_open_cashouts(path, chat_id)


def mark_cashout_notified(path, request_id: str, owner_id: int) -> dict:
    """Bind an independently verified current owner, permitting ownership changes."""
    if type(owner_id) is not int or owner_id <= 0:
        raise CashoutError("not_authorized", "A verified group owner is required.")
    with closing(_connection(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        request = _get_request(database, request_id)
        if request is None:
            raise CashoutError("not_found", "Cashout request not found.")
        if request["status"] not in OPEN_CASHOUT_STATUSES:
            return request
        now = int(time.time())
        database.execute(
            "UPDATE cashout_requests SET owner_id = ?, notified_at = ?, updated_at = ?, "
            "status = CASE WHEN status = 'preparing' THEN 'pending' ELSE status END WHERE id = ?",
            (owner_id, now, now, request_id),
        )
        return _get_request(database, request_id)


def _refund(database, request: dict, actor_user_id: int | None, now: int) -> None:
    # An erased row is restored defensively so a held balance can never disappear.
    database.execute(
        "INSERT INTO member_stats(chat_id, user_id, display_name, username, points) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(chat_id, user_id) "
        "DO UPDATE SET points = member_stats.points + excluded.points",
        (request["chat_id"], request["user_id"], request["display_name"],
         request["username"], request["coins"]),
    )
    database.execute(
        "INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at) "
        "VALUES (?, ?, ?, ?, 'cashout_refund', ?)",
        (request["chat_id"], request["user_id"], actor_user_id, request["coins"], now),
    )


def review_cashout(path, request_id: str, owner_id: int, action: str) -> tuple[dict, bool]:
    """Record a manual owner decision once; approval never sends a payment."""
    if action not in {"approve", "reject", "paid"}:
        raise CashoutError("invalid_action", "Unsupported cashout review action.")
    with closing(_connection(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        request = _get_request(database, request_id)
        if request is None:
            raise CashoutError("not_found", "Cashout request not found.")
        if (type(owner_id) is not int or owner_id <= 0
                or request["owner_id"] != owner_id):
            raise CashoutError("not_authorized", "Only the verified group owner may review this cashout.")
        target_status = {"approve": "approved", "reject": "rejected", "paid": "paid"}[action]
        if request["status"] == target_status:
            return request, False
        permitted_from = {"approve": {"pending"}, "reject": {"pending", "approved"},
                          "paid": {"approved"}}[action]
        if request["status"] not in permitted_from:
            raise CashoutError("invalid_transition", "This cashout has already been resolved or is not approved.")
        now = int(time.time())
        if action == "reject":
            _refund(database, request, owner_id, now)
        database.execute(
            "UPDATE cashout_requests SET status = ?, updated_at = ?, reviewed_at = ?, "
            "reviewed_by = ?, paid_at = ?, rejection_reason = ? WHERE id = ?",
            (target_status, now, now, owner_id, now if action == "paid" else None,
             "owner_rejected" if action == "reject" else None, request_id),
        )
        return _get_request(database, request_id), True


def release_undelivered_cashout(path, request_id: str) -> tuple[dict, bool]:
    """Refund an initial reservation when its owner notification cannot be delivered."""
    with closing(_connection(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        request = _get_request(database, request_id)
        if request is None:
            raise CashoutError("not_found", "Cashout request not found.")
        if request["status"] not in {"preparing", "pending"}:
            return request, False
        now = int(time.time())
        _refund(database, request, None, now)
        database.execute(
            "UPDATE cashout_requests SET status = 'rejected', updated_at = ?, reviewed_at = ?, "
            "rejection_reason = 'owner_notification_failed' WHERE id = ?",
            (now, now, request_id),
        )
        return _get_request(database, request_id), True
