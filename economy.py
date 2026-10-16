"""Persistent virtual-point economy and leaderboard helpers for the bot."""

import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


DATA_DIR = Path(__import__("os").getenv("BOT_DATA_DIR", "data"))
DATABASE_PATH = DATA_DIR / "moderator.db"
DAILY_REWARD_POINTS = 20
MESSAGE_COUNT_INTERVAL_SECONDS = 10
JACKPOT_WIN_PERCENT = 5
JACKPOT_MULTIPLIER = 10
DUEL_EXPIRY_SECONDS = 5 * 60


def connection() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(DATABASE_PATH, timeout=10)
    database.row_factory = sqlite3.Row
    database.execute("PRAGMA journal_mode=WAL")
    return database


def initialise_economy() -> None:
    with connection() as database:
        database.executescript(
            """
            CREATE TABLE IF NOT EXISTS member_stats (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL,
                username TEXT,
                points INTEGER NOT NULL DEFAULT 0,
                message_count INTEGER NOT NULL DEFAULT 0,
                total_wagered INTEGER NOT NULL DEFAULT 0,
                games_played INTEGER NOT NULL DEFAULT 0,
                last_message_reward_at INTEGER NOT NULL DEFAULT 0,
                last_activity_message_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS member_message_days (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                activity_date TEXT NOT NULL,
                message_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id, activity_date)
            );

            CREATE INDEX IF NOT EXISTS idx_member_message_days_period
            ON member_message_days(chat_id, activity_date, user_id);

            CREATE TABLE IF NOT EXISTS daily_claims (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                claimed_on TEXT NOT NULL,
                PRIMARY KEY (chat_id, user_id, claimed_on)
            );

            CREATE TABLE IF NOT EXISTS point_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                actor_user_id INTEGER,
                amount INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS duels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                challenger_id INTEGER NOT NULL,
                challenger_name TEXT NOT NULL,
                challenged_id INTEGER NOT NULL,
                challenged_name TEXT NOT NULL,
                wager INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                winner_id INTEGER
            );
            """
        )
        columns = {row[1] for row in database.execute("PRAGMA table_info(member_stats)")}
        if "fraction_cents" not in columns:
            database.execute("ALTER TABLE member_stats ADD COLUMN fraction_cents INTEGER NOT NULL DEFAULT 0")
        if "amount_cents" not in {row[1] for row in database.execute("PRAGMA table_info(point_ledger)")}:
            database.execute("ALTER TABLE point_ledger ADD COLUMN amount_cents INTEGER")
        if "last_activity_message_at" not in columns:
            database.execute(
                "ALTER TABLE member_stats ADD COLUMN last_activity_message_at INTEGER NOT NULL DEFAULT 0"
            )


def _now() -> int:
    return int(time.time())


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _upsert_member(
    database: sqlite3.Connection,
    chat_id: int,
    user_id: int,
    display_name: str,
    username: str | None,
) -> None:
    database.execute(
        """
        INSERT INTO member_stats(chat_id, user_id, display_name, username)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(chat_id, user_id) DO UPDATE SET
            display_name = excluded.display_name,
            username = excluded.username
        """,
        (chat_id, user_id, display_name[:128] or "Member", username[:64] if username else None),
    )


def register_member(chat_id: int, user_id: int, display_name: str, username: str | None) -> None:
    with connection() as database:
        _upsert_member(database, chat_id, user_id, display_name, username)


def record_participation(
    chat_id: int,
    user_id: int,
    display_name: str,
    username: str | None,
    countable: bool = True,
) -> bool:
    """Count accepted activity for rankings/referrals; never award message coins."""
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        _upsert_member(database, chat_id, user_id, display_name, username)
        row = database.execute(
            "SELECT last_activity_message_at "
            "FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
        interval_elapsed = now - row["last_activity_message_at"] >= MESSAGE_COUNT_INTERVAL_SECONDS
        database.execute(
            "UPDATE member_stats SET last_activity_message_at = ? WHERE chat_id = ? AND user_id = ?",
            (now, chat_id, user_id),
        )
        if not countable or not interval_elapsed:
            return False
        database.execute(
            "UPDATE member_stats SET message_count = message_count + 1 WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        database.execute(
            """
            INSERT INTO member_message_days(chat_id, user_id, activity_date, message_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(chat_id, user_id, activity_date) DO UPDATE SET
                message_count = member_message_days.message_count + 1
            """,
            (chat_id, user_id, _today()),
        )
    return True


def claim_loyalty_bonus(claim_dates, today):
    """Preserve earned tiers across short gaps, reset after seven missed days."""
    dates = sorted({datetime.fromisoformat(value).date() for value in claim_dates if value < today.isoformat()})
    if not dates or (today - dates[-1]).days >= 8:
        return 0
    run = best = 0
    previous = None
    for day in dates:
        if previous is not None and (day - previous).days >= 8:
            best = 0
        run = run + 1 if previous is not None and (day - previous).days == 1 else 1
        best = max(best, run)
        previous = day
    return 60 if best >= 28 else 25 if best >= 14 else 0


def pending_referrer(chat_id, referee_id):
    with connection() as database:
        if not database.execute("SELECT 1 FROM sqlite_master WHERE name='referrals'").fetchone():
            return None
        row = database.execute("SELECT referrer_id FROM referrals WHERE chat_id=? AND referee_id=? AND qualified_at IS NULL", (chat_id, referee_id)).fetchone()
    return row[0] if row else None


def daily_reward_amount(chat_id, user_id):
    with connection() as database:
        dates = [row[0] for row in database.execute("SELECT claimed_on FROM daily_claims WHERE chat_id=? AND user_id=?", (chat_id, user_id))]
    return DAILY_REWARD_POINTS + claim_loyalty_bonus(dates, datetime.fromisoformat(_today()).date())


def referral_progress(database, chat_id, referral):
    """Read-only progress using the exact claim dates and payment message windows."""
    joined = datetime.fromtimestamp(referral["created_at"], timezone.utc).date().isoformat()
    dates = [r[0] for r in database.execute("SELECT claimed_on FROM daily_claims WHERE chat_id=? AND user_id=? AND claimed_on>=? ORDER BY claimed_on", (chat_id, referral["referee_id"], joined))]
    # Only pending referrals lose progress. History and confirmed rewards are never erased.
    reset = False
    if not referral.get("qualified_at"):
        today = datetime.fromisoformat(_today()).date()
        dates = [day for day in dates if datetime.fromisoformat(day).date() <= today]
        if dates and (today - datetime.fromisoformat(dates[-1]).date()).days > 1:
            dates = []
            reset = True
        elif dates:
            start_index = len(dates) - 1
            while start_index > 0 and (
                datetime.fromisoformat(dates[start_index]).date() -
                datetime.fromisoformat(dates[start_index - 1]).date()
            ).days == 1:
                start_index -= 1
            reset = start_index > 0
            dates = dates[start_index:]
    current_streak = len(dates)
    windows = []
    for index, day in enumerate(dates):
        run = [day]
        for previous in reversed(dates[max(0, index-2):index]):
            if (datetime.fromisoformat(run[0]).date()-datetime.fromisoformat(previous).date()).days != 1:
                break
            run.insert(0, previous)
        count = database.execute("SELECT COALESCE(SUM(message_count),0) FROM member_message_days WHERE chat_id=? AND user_id=? AND activity_date BETWEEN ? AND ?", (chat_id, referral["referee_id"], run[0], run[-1])).fetchone()[0]
        windows.append((len(run), count, run[0], run[-1]))
    days, messages, start, end = max(windows, key=lambda w: (w[0],w[1],w[3]), default=(0,0,None,None))
    met = days == 3 and messages >= 30
    reason = ("Confirmed; reward recorded." if referral.get("qualified_at") else
              "No three consecutive claim days yet. Needs 30 accepted messages within the same three-day window." if days < 3 else
              "No completed three-consecutive-claim-day window has 30 accepted messages." if messages < 30 else
              "Activity requirements met; awaiting the next eligible claim/message confirmation.")
    if reset and not referral.get("qualified_at"):
        reason = "A missed UTC claim day reset the pending referral streak to zero. " + (
            "The next claim starts day 1." if not dates else
            f"Current streak: {current_streak} day(s). " + reason
        )
    return dict(claim_days=days,window_messages=messages,window_start=start,window_end=end,
                activity_met=met,reason=reason,streak_days=current_streak,streak_reset=reset)

def qualify_referral_record(chat_id, referee_id, reward, actor_id=None):
    """Atomically qualify and pay once after an eligible three-day activity run."""
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        referral = database.execute("SELECT * FROM referrals WHERE chat_id=? AND referee_id=? AND qualified_at IS NULL", (chat_id, referee_id)).fetchone()
        if not referral:
            return False
        # Share the exact active-streak check used by the progress display.
        if not referral_progress(database, chat_id, dict(referral))["activity_met"]:
            return False
        database.execute("UPDATE referrals SET qualified_at=? WHERE chat_id=? AND referee_id=? AND qualified_at IS NULL", (_now(), chat_id, referee_id))
        _upsert_member(database, chat_id, referral['referrer_id'], referral['referrer_name'], None)
        database.execute("UPDATE member_stats SET points=points+? WHERE chat_id=? AND user_id=?", (reward, chat_id, referral['referrer_id']))
        database.execute("INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,reason,created_at) VALUES(?,?,?,?,'referral_reward',?)", (chat_id, referral['referrer_id'], actor_id, reward, _now()))
        if actor_id is not None:
            database.execute(
                "CREATE TABLE IF NOT EXISTS referral_manual_approvals "
                "(chat_id INTEGER,referee_id INTEGER,referrer_id INTEGER,actor_id INTEGER,reward INTEGER,approved_at INTEGER,"
                "PRIMARY KEY(chat_id,referee_id))"
            )
            database.execute("INSERT INTO referral_manual_approvals VALUES(?,?,?,?,?,?)",
                             (chat_id,referee_id,referral["referrer_id"],actor_id,reward,_now()))
        return True


def claim_daily(chat_id: int, user_id: int, display_name: str, username: str | None, supporter: bool = False) -> tuple[bool, int]:
    """Claim the UTC daily reward. Returns (claimed, current_balance)."""
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        _upsert_member(database, chat_id, user_id, display_name, username)
        history = [row[0] for row in database.execute("SELECT claimed_on FROM daily_claims WHERE chat_id=? AND user_id=?", (chat_id, user_id))]
        loyalty = claim_loyalty_bonus(history, datetime.fromisoformat(_today()).date())
        claimed = database.execute(
            "INSERT OR IGNORE INTO daily_claims(chat_id, user_id, claimed_on) VALUES (?, ?, ?)",
            (chat_id, user_id, _today()),
        ).rowcount == 1
        if claimed:
            database.execute(
                "UPDATE member_stats SET points = points + ? WHERE chat_id = ? AND user_id = ?",
                (DAILY_REWARD_POINTS + loyalty + int(bool(supporter)), chat_id, user_id),
            )
            database.execute(
                """
                INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
                VALUES (?, ?, NULL, ?, 'daily_reward', ?)
                """,
                (chat_id, user_id, DAILY_REWARD_POINTS, now),
            )
            if supporter:
                database.execute(
                    "INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,reason,created_at) VALUES(?,?,NULL,1,'supporter_bonus',?)",
                    (chat_id, user_id, now),
                )
            if loyalty:
                database.execute("INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,reason,created_at) VALUES(?,?,NULL,?,'claim_loyalty_bonus',?)", (chat_id, user_id, loyalty, now))
        balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()["points"]
    return claimed, balance


def transfer_points(
    chat_id: int,
    recipient_id: int,
    recipient_name: str,
    recipient_username: str | None,
    amount: int,
    actor_user_id: int,
) -> int:
    if amount <= 0:
        raise ValueError("Points must be greater than zero.")
    if amount > 1_000_000_000:
        raise ValueError("A single transfer cannot exceed 1,000,000,000 points.")
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        _upsert_member(database, chat_id, recipient_id, recipient_name, recipient_username)
        database.execute(
            "UPDATE member_stats SET points = points + ? WHERE chat_id = ? AND user_id = ?",
            (amount, chat_id, recipient_id),
        )
        database.execute(
            """
            INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
            VALUES (?, ?, ?, ?, 'admin_transfer', ?)
            """,
            (chat_id, recipient_id, actor_user_id, amount, now),
        )
        balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, recipient_id),
        ).fetchone()["points"]
    return balance


def gamble(
    chat_id: int, user_id: int, display_name: str, username: str | None, wager: int
) -> tuple[bool, int, int]:
    """Play a virtual 45%-win point wager. Returns (won, balance, change)."""
    if wager <= 0:
        raise ValueError("Your wager must be greater than zero.")
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        _upsert_member(database, chat_id, user_id, display_name, username)
        balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()["points"]
        if wager > balance:
            raise ValueError("You do not have enough points for that wager.")
        won = secrets.randbelow(100) < 45
        change = wager if won else -wager
        database.execute(
            """
            UPDATE member_stats
            SET points = points + ?, total_wagered = total_wagered + ?, games_played = games_played + 1
            WHERE chat_id = ? AND user_id = ?
            """,
            (change, wager, chat_id, user_id),
        )
        database.execute(
            """
            INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
            VALUES (?, ?, ?, ?, 'gamble', ?)
            """,
            (chat_id, user_id, user_id, change, now),
        )
        balance += change
    return won, balance, change


def play_jackpot(
    chat_id: int, user_id: int, display_name: str, username: str | None, wager: int
) -> tuple[bool, int, int]:
    """Play a virtual 5% jackpot that pays ten times the wager including the stake."""
    if wager <= 0:
        raise ValueError("Your wager must be greater than zero.")
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        _upsert_member(database, chat_id, user_id, display_name, username)
        balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()["points"]
        if wager > balance:
            raise ValueError("You do not have enough points for that wager.")
        won = secrets.randbelow(100) < JACKPOT_WIN_PERCENT
        # A 10x return includes the stake, so the net gain is nine times the wager.
        change = wager * (JACKPOT_MULTIPLIER - 1) if won else -wager
        database.execute(
            """
            UPDATE member_stats
            SET points = points + ?, total_wagered = total_wagered + ?, games_played = games_played + 1
            WHERE chat_id = ? AND user_id = ?
            """,
            (change, wager, chat_id, user_id),
        )
        database.execute(
            """
            INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
            VALUES (?, ?, ?, ?, 'jackpot', ?)
            """,
            (chat_id, user_id, user_id, change, now),
        )
        balance += change
    return won, balance, change


def create_duel(
    chat_id: int,
    challenger_id: int,
    challenger_name: str,
    challenger_username: str | None,
    challenged_id: int,
    challenged_name: str,
    challenged_username: str | None,
    wager: int,
) -> tuple[int, int]:
    """Create a virtual-point duel. Points are only moved if it is accepted."""
    if challenger_id == challenged_id:
        raise ValueError("Choose another member for the duel.")
    if wager <= 0:
        raise ValueError("The duel wager must be greater than zero.")
    if wager > 1_000_000_000:
        raise ValueError("A duel wager cannot exceed 1,000,000,000 points.")
    now = _now()
    expires_at = now + DUEL_EXPIRY_SECONDS
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        database.execute(
            "UPDATE duels SET status = 'expired' WHERE chat_id = ? AND status = 'pending' AND expires_at <= ?",
            (chat_id, now),
        )
        _upsert_member(database, chat_id, challenger_id, challenger_name, challenger_username)
        _upsert_member(database, chat_id, challenged_id, challenged_name, challenged_username)
        balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, challenger_id),
        ).fetchone()["points"]
        if wager > balance:
            raise ValueError("You do not have enough points for that wager.")
        existing = database.execute(
            """
            SELECT id FROM duels
            WHERE chat_id = ? AND status = 'pending'
              AND (challenger_id IN (?, ?) OR challenged_id IN (?, ?))
            LIMIT 1
            """,
            (chat_id, challenger_id, challenged_id, challenger_id, challenged_id),
        ).fetchone()
        if existing:
            raise ValueError("One of these members already has a pending duel.")
        result = database.execute(
            """
            INSERT INTO duels(
                chat_id, challenger_id, challenger_name, challenged_id, challenged_name,
                wager, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                challenger_id,
                challenger_name[:128] or "Member",
                challenged_id,
                challenged_name[:128] or "Member",
                wager,
                now,
                expires_at,
            ),
        )
    return int(result.lastrowid), expires_at


def resolve_duel(chat_id: int, duel_id: int, actor_user_id: int) -> dict:
    """Accept a duel for its challenged member and settle the virtual-point pot."""
    now = _now()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        duel = database.execute(
            "SELECT * FROM duels WHERE id = ? AND chat_id = ?", (duel_id, chat_id)
        ).fetchone()
        if not duel:
            raise ValueError("This duel no longer exists.")
        if duel["status"] != "pending":
            raise ValueError("This duel is no longer pending.")
        if duel["expires_at"] <= now:
            database.execute("UPDATE duels SET status = 'expired' WHERE id = ?", (duel_id,))
            raise ValueError("This duel has expired.")
        if duel["challenged_id"] != actor_user_id:
            raise ValueError("Only the challenged member can accept this duel.")
        challenger_balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, duel["challenger_id"]),
        ).fetchone()["points"]
        challenged_balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, duel["challenged_id"]),
        ).fetchone()["points"]
        if challenger_balance < duel["wager"] or challenged_balance < duel["wager"]:
            database.execute("UPDATE duels SET status = 'cancelled' WHERE id = ?", (duel_id,))
            raise ValueError("The duel was cancelled because one member no longer has enough points.")
        winner_id = (
            duel["challenger_id"] if secrets.randbelow(2) == 0 else duel["challenged_id"]
        )
        database.execute(
            "UPDATE member_stats SET points = points - ? WHERE chat_id = ? AND user_id IN (?, ?)",
            (duel["wager"], chat_id, duel["challenger_id"], duel["challenged_id"]),
        )
        database.execute(
            "UPDATE member_stats SET points = points + ? WHERE chat_id = ? AND user_id = ?",
            (duel["wager"] * 2, chat_id, winner_id),
        )
        for user_id in (duel["challenger_id"], duel["challenged_id"]):
            database.execute(
                """
                INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
                VALUES (?, ?, ?, ?, 'duel_stake', ?)
                """,
                (chat_id, user_id, actor_user_id, -duel["wager"], now),
            )
        database.execute(
            """
            INSERT INTO point_ledger(chat_id, user_id, actor_user_id, amount, reason, created_at)
            VALUES (?, ?, ?, ?, 'duel_prize', ?)
            """,
            (chat_id, winner_id, actor_user_id, duel["wager"] * 2, now),
        )
        database.execute(
            "UPDATE duels SET status = 'accepted', winner_id = ? WHERE id = ?",
            (winner_id, duel_id),
        )
        winner_balance = database.execute(
            "SELECT points FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, winner_id),
        ).fetchone()["points"]
    winner_name = (
        duel["challenger_name"] if winner_id == duel["challenger_id"] else duel["challenged_name"]
    )
    return {
        "winner_id": winner_id,
        "winner_name": winner_name,
        "wager": duel["wager"],
        "winner_balance": winner_balance,
    }


def decline_duel(chat_id: int, duel_id: int, actor_user_id: int) -> str:
    """Allow the challenged member to decline, or the challenger to cancel, a pending duel."""
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        duel = database.execute(
            "SELECT challenger_id, challenged_id, status FROM duels WHERE id = ? AND chat_id = ?",
            (duel_id, chat_id),
        ).fetchone()
        if not duel or duel["status"] != "pending":
            raise ValueError("This duel is no longer pending.")
        if actor_user_id == duel["challenger_id"]:
            status = "cancelled"
        elif actor_user_id == duel["challenged_id"]:
            status = "declined"
        else:
            raise ValueError("Only a member of this duel can decline it.")
        database.execute("UPDATE duels SET status = ? WHERE id = ?", (status, duel_id))
    return status


def member_summary(chat_id: int, user_id: int) -> dict[str, int]:
    with connection() as database:
        row = database.execute(
            """
            SELECT points + fraction_cents / 100.0 AS points, message_count, total_wagered, games_played
            FROM member_stats WHERE chat_id = ? AND user_id = ?
            """,
            (chat_id, user_id),
        ).fetchone()
    if not row:
        return {"points": 0, "message_count": 0, "total_wagered": 0, "games_played": 0}
    return dict(row)


def member_message_periods(chat_id: int, user_id: int) -> dict[str, int]:
    """Return a member's accepted-message totals for the UTC day and month."""
    with connection() as database:
        row = database.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN activity_date = ? THEN message_count ELSE 0 END), 0) AS today_messages,
                COALESCE(SUM(CASE WHEN substr(activity_date, 1, 7) = ? THEN message_count ELSE 0 END), 0) AS month_messages
            FROM member_message_days
            WHERE chat_id = ? AND user_id = ?
            """,
            (_today(), _month(), chat_id, user_id),
        ).fetchone()
    return {"today_messages": int(row["today_messages"]), "month_messages": int(row["month_messages"])}


def _claim_streaks(chat_id: int) -> list[dict]:
    """Build active daily-claim runs from the durable claim history."""
    with connection() as database:
        rows = database.execute(
            """
            SELECT claims.user_id, stats.display_name, stats.username, claims.claimed_on
            FROM daily_claims AS claims
            INNER JOIN member_stats AS stats
                ON stats.chat_id = claims.chat_id AND stats.user_id = claims.user_id
            WHERE claims.chat_id = ?
            ORDER BY claims.user_id ASC, claims.claimed_on DESC
            """,
            (chat_id,),
        ).fetchall()

    members: dict[int, dict] = {}
    for row in rows:
        user_id = int(row["user_id"])
        member = members.setdefault(
            user_id,
            {
                "user_id": user_id,
                "display_name": row["display_name"],
                "username": row["username"],
                "claim_dates": set(),
            },
        )
        member["claim_dates"].add(datetime.fromisoformat(row["claimed_on"]).date())

    today = datetime.now(timezone.utc).date()
    results: list[dict] = []
    for member in members.values():
        claim_dates: set = member.pop("claim_dates")
        # A run remains active until the end of the UTC day after its latest
        # claim. This lets a member claim later today without losing yesterday's run.
        endpoint = today if today in claim_dates else today - timedelta(days=1)
        current_streak = 0
        while endpoint in claim_dates:
            current_streak += 1
            endpoint -= timedelta(days=1)
        member["current_streak"] = current_streak
        member["total_claims"] = len(claim_dates)
        results.append(member)
    return sorted(
        results,
        key=lambda entry: (-entry["current_streak"], -entry["total_claims"], entry["user_id"]),
    )


def claim_streak_leaderboard(chat_id: int, limit: int = 10, excluded_ids=()) -> list[dict]:
    """Return active claim streaks, longest first, for the requested group."""
    active = [entry for entry in _claim_streaks(chat_id) if entry["current_streak"] > 0 and entry["user_id"] not in excluded_ids]
    return active[: min(max(limit, 1), 100)]


def member_claim_streak(chat_id: int, user_id: int, excluded_ids=()) -> dict[str, int | None]:
    """Return the requester's active run, lifetime claims, and active-run position."""
    entries = _claim_streaks(chat_id)
    active_entries = [entry for entry in entries if entry["current_streak"] > 0 and entry["user_id"] not in excluded_ids]
    target = next((entry for entry in entries if entry["user_id"] == user_id), None)
    if not target:
        return {"current_streak": 0, "total_claims": 0, "rank": None}
    rank = next(
        (index for index, entry in enumerate(active_entries, start=1) if entry["user_id"] == user_id),
        None,
    )
    return {
        "current_streak": int(target["current_streak"]),
        "total_claims": int(target["total_claims"]),
        "rank": rank,
    }


def ranking_exclusion_sql(excluded_ids, column="user_id"):
    ids = tuple(sorted(set(excluded_ids)))
    return (f" AND {column} NOT IN ({','.join('?' for _ in ids)})" if ids else ""), ids


def chatter_period_leaderboard(chat_id: int, period: str, limit: int = 10, excluded_ids=()) -> list[dict]:
    """Return the top accepted-message totals for the current UTC day or month."""
    if period == "today":
        condition = "activity_date = ?"
        period_value = _today()
    elif period == "month":
        condition = "substr(activity_date, 1, 7) = ?"
        period_value = _month()
    else:
        raise ValueError("Unknown chatter period.")
    exclusion, ids = ranking_exclusion_sql(excluded_ids, "stats.user_id")
    with connection() as database:
        rows = database.execute(
            f"""
            SELECT stats.user_id, stats.display_name, stats.username,
                   SUM(days.message_count) AS message_count
            FROM member_message_days AS days
            INNER JOIN member_stats AS stats
                ON stats.chat_id = days.chat_id AND stats.user_id = days.user_id
            WHERE days.chat_id = ? AND {condition}{exclusion}
            GROUP BY stats.user_id, stats.display_name, stats.username
            HAVING SUM(days.message_count) > 0
            ORDER BY message_count DESC, stats.user_id ASC
            LIMIT ?
            """,
            (chat_id, period_value, *ids, min(max(limit, 1), 100)),
        ).fetchall()
    return [dict(row) for row in rows]


def chatter_period_rank(chat_id: int, user_id: int, period: str, excluded_ids=()) -> int | None:
    """Return the one-based position for a member in today's or this month's chatters."""
    if user_id in excluded_ids:
        return None
    exclusion, ids = ranking_exclusion_sql(excluded_ids)
    if period == "today":
        condition = "activity_date = ?"
        period_value = _today()
    elif period == "month":
        condition = "substr(activity_date, 1, 7) = ?"
        period_value = _month()
    else:
        raise ValueError("Unknown chatter period.")
    with connection() as database:
        row = database.execute(
            f"""
            WITH totals AS (
                SELECT user_id, SUM(message_count) AS messages
                FROM member_message_days
                WHERE chat_id = ? AND {condition}{exclusion}
                GROUP BY user_id
                HAVING SUM(message_count) > 0
            ), target AS (
                SELECT messages FROM totals WHERE user_id = ?
            )
            SELECT (
                SELECT COUNT(*) FROM totals
                WHERE messages > target.messages
                   OR (messages = target.messages AND user_id < ?)
            ) AS ahead
            FROM target
            """,
            (chat_id, period_value, *ids, user_id, user_id),
        ).fetchone()
    return int(row["ahead"]) + 1 if row else None


def leaderboard(chat_id: int, category: str, limit: int = 20, excluded_ids=()) -> list[dict]:
    columns = {
        "chatters": "message_count",
        "points": "(member_stats.points * 100 + fraction_cents)",
        "gamblers": "total_wagered",
    }
    if category not in columns:
        raise ValueError("Unknown leaderboard category.")
    column = columns[category]
    exclusion, ids = ranking_exclusion_sql(excluded_ids)
    with connection() as database:
        rows = database.execute(
            f"""
            SELECT user_id, display_name, username, points + fraction_cents / 100.0 AS points, message_count, total_wagered, games_played
            FROM member_stats WHERE chat_id = ? AND {column} > 0{exclusion}
            ORDER BY {column} DESC, user_id ASC LIMIT ?
            """,
            (chat_id, *ids, min(max(limit, 1), 100)),
        ).fetchall()
    return [dict(row) for row in rows]


def member_rank(chat_id: int, user_id: int, category: str, excluded_ids=()) -> int | None:
    """Return a one-based rank using the same ordering as the leaderboard."""
    columns = {
        "chatters": "message_count",
        "points": "(member_stats.points * 100 + fraction_cents)",
        "gamblers": "total_wagered",
    }
    if category not in columns:
        raise ValueError("Unknown leaderboard category.")
    column = columns[category]
    if user_id in excluded_ids:
        return None
    exclusion, ids = ranking_exclusion_sql(excluded_ids)
    with connection() as database:
        member = database.execute(
            f"SELECT {column} AS value FROM member_stats WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
        if not member or member["value"] <= 0:
            return None
        ahead = database.execute(
            f"""
            SELECT COUNT(*) AS total FROM member_stats
            WHERE chat_id = ? AND {column} > 0{exclusion}
              AND ({column} > ? OR ({column} = ? AND user_id < ?))
            """,
            (chat_id, *ids, member["value"], member["value"], user_id),
        ).fetchone()["total"]
    return int(ahead) + 1


def all_leaderboards(chat_id: int, limit: int = 20, excluded_ids=()) -> dict[str, list[dict]]:
    return {name: leaderboard(chat_id, name, limit, excluded_ids) for name in ("chatters", "points", "gamblers")}
