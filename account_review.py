"""Evidence-only multiple-account flags; never punish or merge accounts."""
from contextlib import closing
from itertools import combinations
import sqlite3
import time


def possible_multiple_accounts(path, chat_id):
    with closing(sqlite3.connect(path)) as database:
        database.row_factory = sqlite3.Row
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        people = {row["user_id"]: dict(row) for row in database.execute("SELECT user_id,display_name,username FROM member_stats WHERE chat_id=?", (chat_id,))}
        cases = {}
        def evidence(a, b, item):
            pair = tuple(sorted((a, b)))
            cases.setdefault(pair, []).append(item)
        if "cashout_requests" in tables:
            wallets = {}
            for row in database.execute("SELECT user_id,method,address FROM cashout_requests WHERE chat_id=? AND status IN ('pending','approved','paid')", (chat_id,)):
                wallets.setdefault((row["method"], row["address"]), set()).add(row["user_id"])
            for (method, address), users in wallets.items():
                for a, b in combinations(sorted(users), 2):
                    evidence(a,b,{"type":"shared_wallet", "description":f"Both accounts submitted the same {method} payout address.", "address":address})
        if "point_ledger" in tables:
            for row in database.execute("SELECT a.user_id AS first_id,b.user_id AS second_id,COUNT(DISTINCT date(a.created_at,'unixepoch')) AS days FROM point_ledger a JOIN point_ledger b ON a.chat_id=b.chat_id AND a.user_id<b.user_id AND b.reason='daily_reward' AND b.created_at BETWEEN a.created_at-5 AND a.created_at+5 WHERE a.chat_id=? AND a.reason='daily_reward' AND a.created_at>=? GROUP BY a.user_id,b.user_id HAVING days>=3", (chat_id,int(time.time())-30*86400)):
                evidence(row["first_id"],row["second_id"],{"type":"close_claims", "description":f"Claims occurred within 5 seconds on {row['days']} separate days during the last 30 days. Shared habits can explain this."})
        if "referrals" in tables:
            for row in database.execute("SELECT referrer_id,referee_id,created_at,qualified_at FROM referrals WHERE chat_id=?", (chat_id,)):
                pair = tuple(sorted((row["referrer_id"],row["referee_id"])))
                if pair in cases:
                    evidence(*pair,{"type":"referral_connection", "description":f"Account {row['referrer_id']} invited account {row['referee_id']}. This connection alone is normal and is not a flag."})
        return [{"accounts":[people.get(uid,{"user_id":uid,"display_name":"Member","username":None}) for uid in pair], "evidence":items,"status":"Needs review", "strength":"Multiple signals" if len({i['type'] for i in items if i['type']!='referral_connection'})>1 else "Single signal"} for pair,items in sorted(cases.items())]
