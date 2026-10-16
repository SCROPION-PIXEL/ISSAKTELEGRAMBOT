"""Recoverable, group-scoped record resets; no Telegram messages or settings changed."""
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

RESET_TABLES = (
    "member_message_days", "daily_claims", "point_ledger", "duels",
    "report_warnings", "warnings", "ai_reports", "member_reports",
    "member_message_history", "referrals", "bug_reports",
    "restricted_share_notices", "welcome_bonuses", "tracked_group_messages",
    "member_stats",
)


class PendingCashoutsError(ValueError):
    """A reset cannot discard a balance while coins are reserved for withdrawal."""


def _reset_predicate(connection, table):
    if table == "point_ledger":
        columns = {row[1] for row in connection.execute("PRAGMA table_info(point_ledger)")}
        if "reason" in columns:
            return "chat_id = ? AND (reason IS NULL OR reason NOT IN ('cashout_hold', 'cashout_refund'))"
    return "chat_id = ?"


def reset_group_records(database_path, chat_id, owner_id):
    """Snapshot deleted records under a write lock, preserving financial audit.

    Open withdrawals block reset. Resolved cashout requests and their hold/refund
    ledger entries are retained permanently; all other economy records reset.
    """
    database_path = Path(database_path)
    backup_dir = database_path.parent / "reset-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"group-{chat_id}-{time.time_ns()}-{secrets.token_hex(4)}.json"
    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            from prediction_reserve import block_reset
            block_reset(connection,chat_id)
            has_cashouts = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cashout_requests'"
            ).fetchone()
            if has_cashouts and connection.execute(
                "SELECT 1 FROM cashout_requests WHERE chat_id = ? "
                "AND status IN ('preparing', 'pending', 'approved') LIMIT 1", (chat_id,)
            ).fetchone():
                raise PendingCashoutsError(
                    "Resolve this group's pending or approved cashouts before resetting its records."
                )
            snapshot = {"version": 1, "chat_id": chat_id, "requested_by": owner_id,
                        "created_at": int(time.time()), "tables": {},
                        "preserved_cashout_audit": True}
            for table in RESET_TABLES:
                predicate = _reset_predicate(connection, table)
                cursor = connection.execute(f"SELECT * FROM {table} WHERE {predicate}", (chat_id,))
                snapshot["tables"][table] = {"columns": [column[0] for column in cursor.description],
                                             "rows": cursor.fetchall()}
            # A backup failure aborts the transaction before any data is removed.
            with backup_path.open("x", encoding="utf-8") as backup:
                json.dump(snapshot, backup, ensure_ascii=False)
                backup.flush()
                os.fsync(backup.fileno())
            count = 0
            for table in RESET_TABLES:
                predicate = _reset_predicate(connection, table)
                count += connection.execute(f"DELETE FROM {table} WHERE {predicate}", (chat_id,)).rowcount
    return count, backup_path
