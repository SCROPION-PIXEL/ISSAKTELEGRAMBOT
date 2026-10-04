"""Negotiated Stars deals; authenticated merchant endpoints own all mutations."""
import json
import secrets
import time
from urllib.parse import urlencode
import subscriptions as s
import subscription_launch

OWNER_ID = 7190533442
OWNER_USERNAME = 'GRIMONEE'
FEATURES = {'basic':'Moderation and basic dashboard','economy':'Coins, claims, referrals, rankings and group-funded cashouts','advanced':'Referral sequences, account evidence and admin access controls'}

def is_owner(user_id):
    return type(user_id) is int and user_id == OWNER_ID

def message(deal):
    return (f"Hello, I would like a GC Peer-to-Peer custom deal.\n\nRequest: {deal['id']}\nSubscriber: {deal['name']}\n"
            f"Telegram ID: {deal['user_id']}\nUsername: {'@'+deal['username'] if deal['username'] else 'Not set'}\n"
            f"Group ID: {deal['chat_id']}\nRequested duration: {deal['requested_days']} days\n"
            f"My requirements: {deal['notes'] or 'Please help me choose suitable features.'}\n\n"
            'Please discuss the features, group limit and Telegram Stars price with me. I understand that sending a request does not activate access.')

def request(user,chat_id,days,notes):
    subscription_launch.require_available()
    if not 1 <= days <= 365 or chat_id >= 0 or len(notes)>1000:
        raise ValueError('Choose 1–365 days, a negative group ID, and a note of at most 1,000 characters.')
    now=int(time.time())
    with s.db() as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute("SELECT COUNT(*) FROM peer_deals WHERE user_id=? AND created>?", (user['id'],now-86400)).fetchone()[0] >= 5:
            raise ValueError('You already sent five requests today. Please discuss your existing request with the owner.')
        identity=' '.join(filter(None,[user.get('first_name'),user.get('last_name')])) or 'Member'
        deal_id='P2P-'+secrets.token_hex(5).upper()
        con.execute('INSERT INTO peer_deals(id,user_id,name,username,chat_id,requested_days,notes,created) VALUES(?,?,?,?,?,?,?,?)', (deal_id,user['id'],identity,user.get('username') or '',chat_id,days,notes,now))
        deal=dict(con.execute('SELECT * FROM peer_deals WHERE id=?', (deal_id,)).fetchone())
    return {'deal':deal,'message':message(deal),'owner_url':'https://t.me/'+OWNER_USERNAME+'?'+urlencode({'text':message(deal)})}

def list_deals(user_id):
    with s.db() as con:
        rows=con.execute('SELECT * FROM peer_deals ORDER BY created DESC LIMIT 100') if is_owner(user_id) else con.execute('SELECT * FROM peer_deals WHERE user_id=? ORDER BY created DESC LIMIT 30', (user_id,))
        return [dict(r) for r in rows]

def get(deal_id):
    with s.db() as con:
        row=con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone()
    if not row: raise ValueError('Deal not found.')
    return dict(row)

def validate_terms(con,deal,plan,days,limit,features):
    if plan not in s.PLANS or not 1 <= days <= 365 or not 1 <= limit <= 100:
        raise ValueError('Choose a valid tier, 1–365 days, and 1–100 groups.')
    if 'basic' not in features or not set(features)<=FEATURES.keys() or len(features)!=len(set(features)):
        raise ValueError('Basic tools are required; select only the listed feature bundles.')
    if s.legacy(deal['chat_id']): raise ValueError('This group already has permanent access.')
    assigned=con.execute('SELECT user_id FROM customer_groups WHERE chat_id=?',(deal['chat_id'],)).fetchone()
    if assigned and assigned[0]!=deal['user_id']: raise ValueError('This group is connected to a different customer.')
    count=con.execute('SELECT COUNT(*) FROM customer_groups WHERE user_id=?',(deal['user_id'],)).fetchone()[0]
    if count+(0 if assigned else 1)>limit: raise ValueError('The agreed group limit is below this customer’s connected group count.')

def offer(owner_id,deal_id,plan,days,limit,features,amount,complimentary=False):
    subscription_launch.require_available()
    if not is_owner(owner_id): raise PermissionError('Bot owner only.')
    if type(amount) is not int or not 0 <= amount <= 1000000 or (not complimentary and amount==0):
        raise ValueError('Paid quotes require 1–1,000,000 Stars. Use the separate complimentary grant for free access.')
    if complimentary and amount!=0: raise ValueError('Complimentary grants cannot be recorded as paid.')
    with s.db() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone()
        if not row or row['status'] not in ('requested','quoted'): raise ValueError('Select an open request; paid or granted deals cannot be changed.')
        deal=dict(row)
        validate_terms(con,deal,plan,days,limit,features)
        old=con.execute('SELECT expires,plan FROM customer_access WHERE user_id=?',(deal['user_id'],)).fetchone()
        if old and old['expires']>time.time() and old['plan'] in s.PLANS and list(s.PLANS).index(plan)<list(s.PLANS).index(old['plan']):
            raise ValueError('An active customer cannot be downgraded. Wait for expiry or offer the same/higher tier.')
        payload='gc:'+secrets.token_urlsafe(24)
        con.execute("UPDATE peer_deals SET plan=?,days=?,group_limit=?,features=?,amount=?,payload=?,owner_id=?,updated=?,status=? WHERE id=?", (plan,days,limit,json.dumps(features),amount,payload,owner_id,int(time.time()),'granted' if complimentary else 'quoted',deal_id))
        deal=dict(con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone())
        if complimentary: activate(con,deal)
        else: con.execute('INSERT INTO star_orders(payload,user_id,plan,months,amount,created) VALUES(?,?,?,0,?,?)',(payload,deal['user_id'],plan,amount,int(time.time())))
    return deal

def activate(con,deal):
    validate_terms(con,deal,deal['plan'],deal['days'],deal['group_limit'],json.loads(deal['features']))
    now=int(time.time())
    old=con.execute('SELECT expires,plan FROM customer_access WHERE user_id=?',(deal['user_id'],)).fetchone()
    expires=(max(now,old['expires']) if old and old['plan'] in s.PLANS else now)+deal['days']*86400
    con.execute('INSERT INTO customer_access(user_id,plan,expires) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan,expires=excluded.expires',(deal['user_id'],deal['plan'],expires))
    con.execute('INSERT INTO peer_entitlements VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET deal_id=excluded.deal_id,group_limit=excluded.group_limit,features=excluded.features,expires=excluded.expires,days=excluded.days',(deal['user_id'],deal['id'],deal['group_limit'],deal['features'],expires,deal['days']))
    con.execute('INSERT OR IGNORE INTO customer_groups VALUES(?,?)',(deal['chat_id'],deal['user_id']))
    con.execute('INSERT OR IGNORE INTO group_settings(chat_id) VALUES(?)',(deal['chat_id'],))
    con.execute('INSERT INTO countdown_cycles VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET started=excluded.started,months=excluded.months,expires=excluded.expires',(deal['user_id'],now,6 if deal['days']>=180 else 1,expires))

def valid_invoice(payload,user_id,currency,amount):
    with s.db() as con:
        deal=con.execute('SELECT * FROM peer_deals WHERE payload=?',(payload,)).fetchone()
        if not deal: return None
        if deal['status']!='quoted' or deal['user_id']!=user_id or currency!='XTR' or deal['amount']!=amount: return False
        try: validate_terms(con,dict(deal),deal['plan'],deal['days'],deal['group_limit'],json.loads(deal['features']))
        except ValueError: return False
        old=con.execute('SELECT expires,plan FROM customer_access WHERE user_id=?',(user_id,)).fetchone()
        if old and old['expires']>time.time() and old['plan'] in s.PLANS and list(s.PLANS).index(deal['plan'])<list(s.PLANS).index(old['plan']): return False
    return True

def invoice(deal_id,user_id):
    subscription_launch.require_available()
    with s.db() as con:
        con.execute('BEGIN IMMEDIATE')
        deal=con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone()
        if not deal or deal['user_id']!=user_id or deal['status']!='quoted': raise ValueError('No payable quote is available for your account.')
        con.execute('UPDATE star_orders SET created=? WHERE payload=? AND paid=0',(int(time.time()),deal['payload']))
        return dict(deal)

def cancel(actor_id,deal_id):
    with s.db() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone()
        if not row: raise ValueError('Request not found.')
        if not is_owner(actor_id) and actor_id!=row['user_id']:
            raise PermissionError('You can only cancel your own request.')
        if row['status']=='cancelled': return {'deal':dict(row),'changed':False}
        if row['status'] not in ('requested','quoted'):
            raise ValueError('Only pending requests and unpaid quotes can be cancelled. For a paid deal, use /paysupport.')
        paid=con.execute('SELECT paid FROM star_orders WHERE payload=?',(row['payload'],)).fetchone()
        if paid and paid[0]: raise ValueError('Payment is already confirmed. Use /paysupport instead.')
        con.execute("UPDATE peer_deals SET status='cancelled',updated=? WHERE id=?",(int(time.time()),deal_id))
        con.execute('INSERT INTO peer_cancellations VALUES(?,?,?)',(deal_id,actor_id,int(time.time())))
        return {'deal':dict(con.execute('SELECT * FROM peer_deals WHERE id=?',(deal_id,)).fetchone()),'changed':True}

def cancelled_payment(payload,user_id,currency,amount):
    with s.db() as con:
        row=con.execute("SELECT o.user_id,o.amount,o.paid FROM star_orders o JOIN peer_deals d USING(payload) WHERE o.payload=? AND d.status='cancelled'",(payload,)).fetchone()
    return bool(row and not row['paid'] and row['user_id']==user_id and currency=='XTR' and row['amount']==amount)

def begin_cancel_refund(charge,user_id,payload):
    with s.db() as con:
        con.execute('BEGIN IMMEDIATE')
        old=con.execute('SELECT status FROM peer_cancel_refunds WHERE charge=?',(charge,)).fetchone()
        if old: return old[0]
        con.execute("INSERT INTO peer_cancel_refunds VALUES(?,?,?,'pending',?)",(charge,user_id,payload,int(time.time())))
    return 'new'

def finish_cancel_refund(charge,success):
    with s.db() as con:
        con.execute('UPDATE peer_cancel_refunds SET status=? WHERE charge=?',('refunded' if success else 'needs_review',charge))
