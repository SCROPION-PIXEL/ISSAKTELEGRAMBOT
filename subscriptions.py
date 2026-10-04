"""Server-owned Stars orders and group entitlements; no customer secrets stored."""
import os
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager, closing
from pathlib import Path
import subscription_launch

PLANS = {
    'hobby': {'price': 250, 'groups': 1, 'features': ['Moderation, warnings, mute and ban', 'Banned words, rules and member information', 'Basic member dashboard']},
    'plus': {'price': 500, 'groups': 1, 'features': ['Everything in Hobby', 'Coins, daily claims and streaks', 'Referrals, activity rankings and group-funded cashout requests']},
    'pro': {'price': 1500, 'groups': 2, 'features': ['Everything in Plus', 'Detailed referral sequences and suspicious-account evidence', 'Advanced administrator access controls']},
}
BASIC_COMMANDS = {'start','app','plans','guide','rules','setrules','info','warn','unwarn','mute','unmute','ban','unban','blockaz','antiflood','antiraid','cleanservice','blocksticker','report','reports','dismissreport','bugreport','me','mywarns','banned','clear','purge','erase','reset','hidecom'}
ADVANCED_COMMANDS = {'permissions'}

def command_enabled(chat_id, command):
    if command == 'dev':
        return feature(chat_id, 'basic')
    return feature(chat_id, 'advanced' if command in ADVANCED_COMMANDS else 'basic' if command in BASIC_COMMANDS else 'economy')

@contextmanager
def db():
    path = Path(os.getenv('BOT_DATA_DIR', 'data')) / 'moderator.db'
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as con, con:
        con.row_factory = sqlite3.Row
        con.executescript('''
        CREATE TABLE IF NOT EXISTS customer_access(user_id INTEGER PRIMARY KEY,plan TEXT,expires INTEGER NOT NULL DEFAULT 0,trial_used INTEGER NOT NULL DEFAULT 0,reminders INTEGER NOT NULL DEFAULT 1,last_reminder INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS customer_groups(chat_id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS star_orders(payload TEXT PRIMARY KEY,user_id INTEGER NOT NULL,plan TEXT NOT NULL,months INTEGER NOT NULL,amount INTEGER NOT NULL,created INTEGER NOT NULL,charge TEXT UNIQUE,paid INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS customer_expiry_notices(user_id INTEGER PRIMARY KEY,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS countdown_cycles(user_id INTEGER PRIMARY KEY,started INTEGER NOT NULL,months INTEGER NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS countdown_deliveries(user_id INTEGER NOT NULL,expires INTEGER NOT NULL,slot TEXT NOT NULL,sent_at INTEGER NOT NULL,PRIMARY KEY(user_id,expires,slot));
        CREATE TABLE IF NOT EXISTS group_trial_history(chat_id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,started INTEGER NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS subscription_migrations(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS peer_deals(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,name TEXT NOT NULL,username TEXT NOT NULL,chat_id INTEGER NOT NULL,requested_days INTEGER NOT NULL,notes TEXT NOT NULL,created INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'requested',plan TEXT,days INTEGER,group_limit INTEGER,features TEXT,amount INTEGER,payload TEXT UNIQUE,owner_id INTEGER,updated INTEGER);
        CREATE TABLE IF NOT EXISTS peer_entitlements(user_id INTEGER PRIMARY KEY,deal_id TEXT NOT NULL,group_limit INTEGER NOT NULL,features TEXT NOT NULL,expires INTEGER NOT NULL,days INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS peer_cancellations(deal_id TEXT PRIMARY KEY,actor_id INTEGER NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS peer_cancel_refunds(charge TEXT PRIMARY KEY,user_id INTEGER NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,created INTEGER NOT NULL);
        INSERT OR IGNORE INTO group_trial_history(chat_id,user_id,started,expires)
        SELECT g.chat_id,g.user_id,CASE WHEN a.plan='trial' THEN a.expires-3600 ELSE 0 END,CASE WHEN a.plan='trial' THEN a.expires ELSE 0 END
        FROM customer_groups g JOIN customer_access a USING(user_id)
        WHERE a.trial_used=1 AND NOT EXISTS(SELECT 1 FROM subscription_migrations WHERE name='group_trial_history_v1');
        INSERT OR IGNORE INTO subscription_migrations VALUES('group_trial_history_v1');
        ''')
        yield con

def legacy(chat_id):
    return str(chat_id) in {v.strip() for v in os.getenv('APPROVED_GROUP_IDS', '').split(',')}

def status(user_id):
    with db() as con:
        row = con.execute('SELECT * FROM customer_access WHERE user_id=?', (user_id,)).fetchone()
        groups = [r[0] for r in con.execute('SELECT chat_id FROM customer_groups WHERE user_id=?', (user_id,))]
        custom = con.execute('SELECT * FROM peer_entitlements WHERE user_id=?', (user_id,)).fetchone()
    result = dict(row) if row else {'user_id': user_id, 'plan': None, 'expires': 0, 'trial_used': 0, 'reminders': 1}
    result.update(groups=groups, active=result['expires'] > int(time.time()))
    result['custom'] = dict(custom) if custom and custom['expires'] == result['expires'] else None
    return result

def group_limit(con, row):
    custom = con.execute('SELECT group_limit FROM peer_entitlements WHERE user_id=? AND expires=?', (row['user_id'],row['expires'])).fetchone()
    return custom[0] if custom else 1 if row['plan'] == 'trial' else PLANS[row['plan']]['groups']

def group_plan(chat_id):
    if legacy(chat_id):
        return 'legacy'
    if not subscription_launch.available():
        with db() as con:
            connected = con.execute('SELECT 1 FROM customer_groups WHERE chat_id=?', (chat_id,)).fetchone()
        return 'community' if connected else None
    with db() as con:
        row = con.execute('SELECT a.plan,a.expires,a.user_id FROM customer_groups g JOIN customer_access a USING(user_id) WHERE g.chat_id=?', (chat_id,)).fetchone()
        if not row or row['expires'] <= time.time():
            return None
        limit = group_limit(con,row)
        eligible = [r[0] for r in con.execute('SELECT chat_id FROM customer_groups WHERE user_id=? ORDER BY chat_id LIMIT ?', (row['user_id'],limit))]
    return row['plan'] if chat_id in eligible else None

def active_groups():
    if not subscription_launch.available():
        with db() as con:
            return [row[0] for row in con.execute('SELECT chat_id FROM customer_groups')]
    with db() as con:
        candidates = [r[0] for r in con.execute('SELECT chat_id FROM customer_groups JOIN customer_access USING(user_id) WHERE expires>?', (int(time.time()),))]
    return [chat_id for chat_id in candidates if group_plan(chat_id)]

def detach(user_id, chat_id):
    with db() as con:
        con.execute('DELETE FROM customer_groups WHERE user_id=? AND chat_id=?', (user_id,chat_id))

def price(plan, months):
    if plan not in PLANS or months not in (1, 6):
        raise ValueError('Choose Hobby, Plus or Pro for 1 or 6 months.')
    return PLANS[plan]['price'] * months - (50 if months == 6 else 0)

def create_order(user_id, plan, months):
    subscription_launch.require_available()
    amount = price(plan, months)
    current = status(user_id)
    if len(current['groups']) > PLANS[plan]['groups']:
        raise ValueError('Disconnect extra groups before buying this standard plan, or request a custom deal.')
    if current['active'] and current['plan'] in PLANS and list(PLANS).index(plan) < list(PLANS).index(current['plan']):
        raise ValueError('Downgrades are available after your current plan expires.')
    payload = 'gc:' + secrets.token_urlsafe(24)
    with db() as con:
        con.execute('INSERT INTO star_orders(payload,user_id,plan,months,amount,created) VALUES(?,?,?,?,?,?)', (payload,user_id,plan,months,amount,int(time.time())))
    return payload, amount

def valid_order(payload, user_id, currency, amount):
    if not subscription_launch.available():
        return False
    with db() as con:
        row = con.execute('SELECT * FROM star_orders WHERE payload=?', (payload,)).fetchone()
    valid = bool(row and not row['paid'] and row['user_id'] == user_id and currency == 'XTR' and row['amount'] == amount and time.time()-row['created'] < 3600)
    if valid and row['months'] == 0:
        import peer_deals
        return peer_deals.valid_invoice(payload,user_id,currency,amount) is True
    if valid:
        current=status(user_id)
        if len(current['groups'])>PLANS[row['plan']]['groups']:
            return False
        if current['active'] and current['plan'] in PLANS and list(PLANS).index(row['plan'])<list(PLANS).index(current['plan']):
            return False
    return valid

def fulfil(payload, user_id, currency, amount, charge):
    subscription_launch.require_available()
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT * FROM star_orders WHERE payload=?', (payload,)).fetchone()
        if not row or row['user_id'] != user_id or currency != 'XTR' or row['amount'] != amount:
            raise ValueError('Payment does not match its server order.')
        if row['paid']:
            if row['charge'] != charge:
                raise ValueError('Order already has a different payment.')
            return False
        deal = con.execute('SELECT * FROM peer_deals WHERE payload=?', (payload,)).fetchone()
        if deal:
            if deal['status'] != 'quoted':
                raise ValueError('This custom deal is no longer available.')
            import peer_deals
            peer_deals.activate(con,deal)
            con.execute("UPDATE peer_deals SET status='paid',updated=? WHERE id=?", (int(time.time()),deal['id']))
            con.execute('UPDATE star_orders SET paid=1,charge=? WHERE payload=?', (charge,payload))
            return True
        if row['months'] not in (1,6):
            raise ValueError('The negotiated quote has been replaced or cancelled.')
        old = con.execute('SELECT expires,plan FROM customer_access WHERE user_id=?', (user_id,)).fetchone()
        now = int(time.time())
        base = max(now, old['expires']) if old and old['plan'] in PLANS else now
        con.execute('INSERT INTO customer_access(user_id,plan,expires) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan,expires=excluded.expires', (user_id,row['plan'],base+row['months']*30*86400))
        con.execute('DELETE FROM peer_entitlements WHERE user_id=?', (user_id,))
        con.execute('UPDATE star_orders SET paid=1,charge=? WHERE payload=?', (charge,payload))
        con.execute('INSERT INTO countdown_cycles VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET started=excluded.started,months=excluded.months,expires=excluded.expires', (user_id,now,row['months'],base+row['months']*30*86400))
    return True

def attach(user_id, chat_id, trial=False):
    subscription_launch.require_available()
    if legacy(chat_id):
        raise ValueError('This group already has permanent access.')
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT * FROM customer_access WHERE user_id=?', (user_id,)).fetchone()
        history = con.execute('SELECT * FROM group_trial_history WHERE chat_id=?', (chat_id,)).fetchone()
        if trial:
            if history:
                raise ValueError('This group has already used its free trial. Choose a paid plan to continue.')
            if row and (row['trial_used'] or row['expires'] > time.time()):
                raise ValueError('Your trial has already been used or a plan is active.')
            con.execute("INSERT INTO customer_access(user_id,plan,expires,trial_used) VALUES(?,'trial',?,1) ON CONFLICT(user_id) DO UPDATE SET plan='trial',expires=excluded.expires,trial_used=1", (user_id,int(time.time())+3600))
            con.execute('INSERT INTO countdown_cycles VALUES(?,?,0,?) ON CONFLICT(user_id) DO UPDATE SET started=excluded.started,months=0,expires=excluded.expires', (user_id,int(time.time()),int(time.time())+3600))
            row = con.execute('SELECT * FROM customer_access WHERE user_id=?', (user_id,)).fetchone()
        if not row or row['expires'] <= time.time():
            raise ValueError('Choose a paid plan or start your one-hour trial.')
        if row['plan'] == 'trial' and not trial and (not history or history['user_id'] != user_id or history['expires'] != row['expires']):
            raise ValueError('A trial can only reconnect its original group. It cannot be moved or restarted.')
        assigned = con.execute('SELECT user_id FROM customer_groups WHERE chat_id=?', (chat_id,)).fetchone()
        if assigned and assigned[0] != user_id:
            raise ValueError('This group is attached to another customer. Contact payment support.')
        limit = group_limit(con,row)
        count = con.execute('SELECT COUNT(*) FROM customer_groups WHERE user_id=?', (user_id,)).fetchone()[0]
        if not assigned and count >= limit:
            raise ValueError('Your plan’s group limit has been reached.')
        if trial:
            con.execute('INSERT INTO group_trial_history VALUES(?,?,?,?)', (chat_id,user_id,row['expires']-3600,row['expires']))
        con.execute('INSERT OR IGNORE INTO customer_groups VALUES(?,?)', (chat_id,user_id))
        con.execute('INSERT OR IGNORE INTO group_settings(chat_id) VALUES(?)', (chat_id,))

def reminders(user_id, enabled):
    with db() as con:
        con.execute('INSERT INTO customer_access(user_id,reminders) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET reminders=excluded.reminders', (user_id,int(enabled)))

def reminder_recipients():
    now = int(time.time())
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM customer_access WHERE reminders=1 AND last_reminder<? AND (plan IS NULL OR plan!='pro' OR expires<=?) AND (plan!='trial' OR expires<=? OR plan IS NULL)", (now-86400,now,now))]

def reminder_sent(user_id):
    with db() as con:
        con.execute('UPDATE customer_access SET last_reminder=? WHERE user_id=?', (int(time.time()),user_id))

def expired_accounts():
    with db() as con:
        return [dict(r) for r in con.execute('SELECT a.* FROM customer_access a LEFT JOIN customer_expiry_notices n USING(user_id) WHERE a.expires>0 AND a.expires<=? AND (n.expires IS NULL OR n.expires<a.expires)', (int(time.time()),))]

def expiry_notified(user_id, expires):
    with db() as con:
        con.execute('INSERT INTO customer_expiry_notices VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET expires=excluded.expires', (user_id,expires))

def countdown_due(now=None):
    """Return only the latest due panel, never a backlog after downtime."""
    now = int(time.time()) if now is None else int(now)
    with db() as con:
        accounts = [dict(r) for r in con.execute('SELECT * FROM customer_access WHERE reminders=1 AND expires>?', (now,))]
        due = []
        for account in accounts:
            cycle = con.execute('SELECT * FROM countdown_cycles WHERE user_id=? AND expires=?', (account['user_id'],account['expires'])).fetchone()
            if not cycle:
                order = con.execute('SELECT months,created FROM star_orders WHERE user_id=? AND paid=1 ORDER BY created DESC,rowid DESC LIMIT 1', (account['user_id'],)).fetchone()
                months = 0 if account['plan'] == 'trial' else order['months'] if order else 1
                started = account['expires']-3600 if months == 0 else order['created'] if order else account['expires']-months*30*86400
                con.execute('INSERT INTO countdown_cycles VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET started=excluded.started,months=excluded.months,expires=excluded.expires', (account['user_id'],started,months,account['expires']))
                cycle = {'started':started,'months':months}
            left = account['expires']-now
            elapsed = max(0,now-cycle['started'])
            slot = None
            urgent = False
            if account['plan'] == 'trial':
                if left <= 300:
                    slot,urgent = 'trial-final-5',True
                elif elapsed >= 900:
                    slot = 'trial-quarter-'+str(min(3,elapsed//900))
            else:
                closing_days = 3 if cycle['months'] == 6 else 2
                if left <= closing_days*86400:
                    slot,urgent = 'final-day-'+str((left+86399)//86400),True
                else:
                    interval = 30*86400 if cycle['months'] == 6 else 7*86400
                    if elapsed >= interval:
                        slot = 'period-'+str(elapsed//interval)
            if slot and not con.execute('SELECT 1 FROM countdown_deliveries WHERE user_id=? AND expires=? AND slot=?', (account['user_id'],account['expires'],slot)).fetchone():
                custom = con.execute('SELECT * FROM peer_entitlements WHERE user_id=? AND expires=?', (account['user_id'],account['expires'])).fetchone()
                due.append({**account,'custom':dict(custom) if custom else None,'started':cycle['started'],'months':cycle['months'],'slot':slot,'urgent':urgent})
        return due

def claim_countdown(account):
    """Atomically deduplicate concurrent/restarted reminder workers."""
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        current = con.execute('SELECT expires,reminders FROM customer_access WHERE user_id=?', (account['user_id'],)).fetchone()
        if not current or not current['reminders'] or current['expires'] != account['expires'] or current['expires'] <= time.time():
            return False
        result = con.execute('INSERT OR IGNORE INTO countdown_deliveries VALUES(?,?,?,?)', (account['user_id'],account['expires'],account['slot'],int(time.time())))
        return result.rowcount == 1

def retry_countdown(account):
    with db() as con:
        con.execute('DELETE FROM countdown_deliveries WHERE user_id=? AND expires=? AND slot=?', (account['user_id'],account['expires'],account['slot']))

def feature(chat_id, name):
    plan = group_plan(chat_id)
    if not subscription_launch.available():
        return plan is not None
    if plan and plan != 'legacy':
        with db() as con:
            custom = con.execute('SELECT p.features FROM peer_entitlements p JOIN customer_groups g USING(user_id) JOIN customer_access a USING(user_id) WHERE g.chat_id=? AND p.expires=a.expires', (chat_id,)).fetchone()
        if custom:
            return name in json.loads(custom[0])
    return plan in ('legacy','trial','pro') or (plan == 'plus' and name != 'advanced') or (plan == 'hobby' and name == 'basic')
