"""Free, non-redeemable prediction scores. Never reads or writes the coin ledger."""
import asyncio
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictInt

GAMMA = 'https://gamma-api.polymarket.com'
COINBASE = 'https://api.exchange.coinbase.com'
DURATIONS = (300, 900, 3600, 86400)
ASSETS = ('BTC', 'ETH', 'SOL')
STAKES = (5,10,20,30,40,50,100)
DEPARTMENTS = {'all':('All departments',None),'sports':('Sports',1),
               'entertainment':('Entertainment',596),'politics':('Politics',2),
               'crypto':('Crypto',21),'business':('Business & economy',100328),
               'technology':('Technology',1401),'science':('Science',74),
               'world':('World',101970)}
_cache = {}
_semaphore = asyncio.Semaphore(4)


@contextmanager
def database(path):
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db


def initialize(path):
    with database(path) as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS demo_wallets(
          chat_id INTEGER NOT NULL,user_id INTEGER NOT NULL,balance INTEGER NOT NULL DEFAULT 1000,
          PRIMARY KEY(chat_id,user_id),CHECK(balance>=0));
        CREATE TABLE IF NOT EXISTS demo_game_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS prediction_selections(
          chat_id INTEGER PRIMARY KEY, selected_at INTEGER NOT NULL,
          selected_by INTEGER NOT NULL, events TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS demo_predictions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,
          user_id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
          target TEXT NOT NULL, question TEXT NOT NULL, choice TEXT NOT NULL,
          duration INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
          closes_at INTEGER NOT NULL, start_price TEXT,
          end_price TEXT, result TEXT NOT NULL DEFAULT 'pending',
          awarded INTEGER NOT NULL DEFAULT 0, settled_at INTEGER);
        CREATE INDEX IF NOT EXISTS prediction_member ON demo_predictions(chat_id,user_id,id);
        ''')
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM demo_game_meta WHERE key="wallet_cents"').fetchone():
            db.execute('UPDATE demo_wallets SET balance=balance*100')
            db.execute('INSERT INTO demo_game_meta VALUES("wallet_cents","1")')
        if 'stake' not in {r[1] for r in db.execute('PRAGMA table_info(demo_predictions)')}:
            db.execute('ALTER TABLE demo_predictions ADD COLUMN stake INTEGER NOT NULL DEFAULT 0')
        if 'profit_percent' not in {r[1] for r in db.execute('PRAGMA table_info(demo_predictions)')}:
            db.execute('ALTER TABLE demo_predictions ADD COLUMN profit_percent INTEGER NOT NULL DEFAULT 100')


def event_profit_rate(price):
    try:
        probability=Decimal(str(price))
        if not probability.is_finite() or not 0<=probability<=1:
            raise ValueError()
        return 92 if probability<=Decimal('.35') else 89 if probability<=Decimal('.65') else 79
    except (ValueError,ArithmeticError):
        return 89


async def fetch(url, params=None, ttl=15):
    key = (url, json.dumps(params or {}, sort_keys=True))
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    async with _semaphore:
        try:
            async with httpx.AsyncClient(timeout=12, headers={'User-Agent':'BAN-Free-Prediction/1.0'}) as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise HTTPException(503, 'Market data is temporarily unavailable. No prediction was changed; try again.') from error
    if len(_cache) > 256:
        _cache.clear()
    _cache[key] = (time.monotonic() + ttl, data)
    return data


def array(value):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def timestamp(value):
    try:
        return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())
    except (ValueError, TypeError, AttributeError):
        return 0


def market(raw):
    outcomes = array(raw.get('outcomes'))
    prices = array(raw.get('outcomePrices'))
    end = timestamp(raw.get('endDate'))
    playable = (raw.get('active') is True and not raw.get('closed')
                and not raw.get('archived') and raw.get('acceptingOrders') is True
                and end > time.time() and len(outcomes) == 2)
    return {'id':str(raw.get('id', '')), 'question':str(raw.get('question', ''))[:500],
            'rules':str(raw.get('description', ''))[:5000], 'outcomes':outcomes,
            'prices':prices, 'profit_percent':[event_profit_rate(p) for p in prices], 'closes_at':end, 'playable':playable}


def event(raw):
    return {'id':str(raw.get('id', '')), 'title':str(raw.get('title', ''))[:500],
            'closes_at':timestamp(raw.get('endDate')),
            'slug':str(raw.get('slug', '')), 'markets':[market(m) for m in raw.get('markets', [])]}


async def catalogue(cursor='', department='all'):
    if department not in DEPARTMENTS:
        raise HTTPException(400,'Choose an available department.')
    if cursor and (not cursor.isdigit() or len(cursor)>7):
        raise HTTPException(400,'Invalid event page. Return to the first page.')
    offset=int(cursor or 0)
    params = {'closed':'false','active':'true','limit':20,'offset':offset,
              'order':'endDate','ascending':'true',
              'end_date_min':datetime.now(timezone.utc).isoformat()}
    tag=DEPARTMENTS[department][1]
    if tag is not None:
        params['tag_id']=tag
    raw = await fetch(GAMMA + '/events', params, ttl=60)
    return {'events':[event(e) for e in raw],
            'next':str(offset+20) if len(raw)==20 else None,
            'department':department}


def selection(path, chat_id):
    with database(path) as db:
        row = db.execute('SELECT * FROM prediction_selections WHERE chat_id=?', (chat_id,)).fetchone()
    return {'events':json.loads(row['events'])[:3] if row else [],
            'unlock_at':row['selected_at'] + 86400 if row else 0}


def save_selection(path, chat_id, user_id, events, now=None):
    now = int(time.time()) if now is None else now
    if len(events) != 3 or len({e['id'] for e in events}) != 3:
        raise HTTPException(400, 'Choose exactly three different events.')
    with database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT selected_at FROM prediction_selections WHERE chat_id=?', (chat_id,)).fetchone()
        if row and now < row[0] + 86400:
            raise HTTPException(409, 'This group’s event selection is locked for 24 hours.')
        db.execute('INSERT OR REPLACE INTO prediction_selections VALUES(?,?,?,?)',
                   (chat_id, now, user_id, json.dumps(events)))
    return {'message':'Three events published. Selection locked for 24 hours.', 'unlock_at':now+86400}


def positive_price(value):
    try:
        price = Decimal(str(value))
        if not price.is_finite() or price <= 0:
            raise ValueError()
        return str(price)
    except Exception as error:
        raise HTTPException(503, 'The price provider returned an invalid price.') from error


async def quote(asset):
    raw = await fetch(f'{COINBASE}/products/{asset}-USD/ticker', ttl=0)
    if abs(time.time()-timestamp(raw.get('time'))) > 90:
        raise HTTPException(503, 'Price feed is stale. Please try again later.')
    return positive_price(raw.get('price'))


async def candles(asset, end=None, granularity=60):
    end = int(time.time()) if end is None else end
    iso = lambda seconds:datetime.fromtimestamp(seconds, timezone.utc).isoformat()
    raw = await fetch(f'{COINBASE}/products/{asset}-USD/candles',
                      {'granularity':granularity, 'start':iso(end-120*granularity), 'end':iso(end)}, ttl=20)
    if not isinstance(raw, list):
        raise HTTPException(503, 'Chart data is unavailable.')
    return sorted([{'time':int(r[0]), 'price':float(positive_price(r[4]))}
                   for r in raw if len(r)>=5 and r[0] < end], key=lambda r:r['time'])


def insert_prediction(path, chat_id, user, kind, target, question, choice, duration, closes, start=None, stake=0, profit_percent=100, wallet_mode="demo", request_id=None):
    if wallet_mode == "coins":
        from prediction_reserve import insert
        return insert(path,chat_id,user,kind,target,question,choice,duration,closes,start,stake,profit_percent,request_id)
    if type(stake) is not int or stake not in (0,*STAKES):
        raise HTTPException(400,'Choose a preset stake.')
    now = int(time.time())
    name = ' '.join(filter(None, [user.get('first_name'), user.get('last_name')])) or 'Member'
    with database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        # One active prediction per asset/duration, or one lifetime pick per external market.
        if kind=='custom':
            now=int(time.time())
            custom=db.execute('SELECT * FROM custom_prediction_events WHERE id=? AND chat_id=?',(target,chat_id)).fetchone()
            if not custom or custom['status']!='open' or custom['winner'] is not None or custom['closes_at']<=now or custom['accepts_until']<=now:
                raise HTTPException(409,'This community event is no longer accepting predictions.')
            index=0 if choice==custom['answer_a'] else 1 if choice==custom['answer_b'] else None
            if index is None or profit_percent!=custom['rate_a' if index==0 else 'rate_b'] or closes!=custom['closes_at']:
                raise HTTPException(409,'Event terms changed. Refresh before predicting.')
        existing = db.execute('SELECT id FROM demo_predictions WHERE chat_id=? AND user_id=? '
                              'AND kind=? AND target=? AND duration=? AND (?="event" OR result="pending")',
                              (chat_id,user['id'],kind,target,duration,kind)).fetchone()
        if existing:
            raise HTTPException(409, 'You already have a prediction for this market. Refresh My predictions.')
        active = db.execute('SELECT COUNT(*) FROM demo_predictions WHERE chat_id=? AND user_id=? AND result="pending"',
                            (chat_id,user['id'])).fetchone()[0]
        if active >= 40:
            raise HTTPException(409, 'Finish some of your pending predictions before adding more.')
        if closes <= now:
            raise HTTPException(409, 'This market has already closed.')
        db.execute('INSERT OR IGNORE INTO demo_wallets(chat_id,user_id,balance) VALUES(?,?,100000)',(chat_id,user['id']))
        if db.execute('UPDATE demo_wallets SET balance=balance-? WHERE chat_id=? AND user_id=? AND balance>=?',
                      (stake*100,chat_id,user['id'],stake*100)).rowcount!=1:
            raise HTTPException(409,'Not enough demo points for this stake.')
        cursor = db.execute('INSERT INTO demo_predictions(chat_id,user_id,name,kind,target,question,choice,duration,created_at,closes_at,start_price,stake,profit_percent) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (chat_id,user['id'],name,kind,target,question,choice,duration,now,closes,start,stake,profit_percent))
    return {'message':'Prediction locked using demo points only. Real coins are unchanged.', 'id':cursor.lastrowid,
            'closes_at':closes, 'start_price':start,'profit_percent':profit_percent}


def settle(path, prediction_id, winner, end=None, wallet_mode="demo"):
    if wallet_mode == "coins":
        from prediction_reserve import settle as settle_coins
        return settle_coins(path,prediction_id,winner,end)
    with database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT choice,result,stake,chat_id,user_id,profit_percent FROM demo_predictions WHERE id=?', (prediction_id,)).fetchone()
        if not row or row['result'] != 'pending':
            return
        result = 'tie' if winner == 'tie' else 'correct' if row['choice']==winner else 'incorrect'
        cents = row['stake']*(100+row['profit_percent']) if result=='correct' else row['stake']*100 if result=='tie' else 0
        payout = cents/100 if row['stake'] else (10 if result=='correct' else 0)
        if row['stake'] and payout:
            db.execute('UPDATE demo_wallets SET balance=balance+? WHERE chat_id=? AND user_id=?',
                       (cents,row['chat_id'],row['user_id']))
        db.execute('UPDATE demo_predictions SET result=?,awarded=?,end_price=?,settled_at=? WHERE id=? AND result="pending"',
                   (result,payout,end,int(time.time()),prediction_id))


async def refresh_results(path, chat_id, user_id, wallet_mode="demo"):
    table="coin_predictions" if wallet_mode=="coins" else "demo_predictions"
    with database(path) as db:
        rows = [dict(r) for r in db.execute(f'SELECT * FROM {table} WHERE chat_id=? AND user_id=? AND result="pending" AND closes_at<? LIMIT 40',
                                           (chat_id,user_id,int(time.time())-30))]
    async def resolve(row):
        try:
            if row['kind']=='crypto':
                data = await candles(row['target'], row['closes_at'])
                exact = next((r for r in data if r['time']==row['closes_at']-60), None)
                if not exact:
                    return  # Never substitute a later spot price.
                end = positive_price(exact['price'])
                winner = 'tie' if Decimal(end)==Decimal(row['start_price']) else 'up' if Decimal(end)>Decimal(row['start_price']) else 'down'
                settle(path,row['id'],winner,end,wallet_mode=wallet_mode)
            elif row['kind']=='event':
                raw = await fetch(GAMMA+'/markets/'+row['target'], ttl=60)
                # Closed is not enough: disputed/unresolved events must remain pending.
                if raw.get('closed') is True and raw.get('umaResolutionStatus')=='resolved':
                    labels, prices = array(raw.get('outcomes')), array(raw.get('outcomePrices'))
                    wins=[i for i,p in enumerate(prices) if Decimal(str(p))==1]
                    if len(wins)==1 and len(labels)==len(prices) and all(Decimal(str(p)) in (0,1) for p in prices):
                        settle(path,row['id'],labels[wins[0]],wallet_mode=wallet_mode)
        except (HTTPException, ValueError, ArithmeticError):
            return
    try:
        await asyncio.wait_for(asyncio.gather(*(resolve(row) for row in rows)), timeout=15)
    except asyncio.TimeoutError:
        pass  # Leave unfinished results pending and retry on the next refresh.


class GamePayload(BaseModel):
    init_data: str
    chat_id: StrictInt


async def run_coin_settlements(path,interval=15):
    """Settle due coin predictions even when members do not reopen the app."""
    import logging
    while True:
        try:
            with database(path) as db:
                pairs=db.execute("SELECT DISTINCT chat_id,user_id FROM coin_predictions WHERE result='pending' AND closes_at<? LIMIT 50",(int(time.time())-30,)).fetchall()
            await asyncio.gather(*(refresh_results(path,row["chat_id"],row["user_id"],"coins") for row in pairs))
        except Exception:
            logging.getLogger(__name__).exception("Coin prediction settlement will retry; escrow stays locked.")
        await asyncio.sleep(interval)


class BrowsePayload(GamePayload):
    department:str=Field('all',max_length=30)
    cursor: str = Field(default='', max_length=2048)


class SelectPayload(GamePayload):
    event_ids: list[str] = Field(min_length=3, max_length=3)


class CryptoPayload(GamePayload):
    asset: Literal['BTC','ETH','SOL']
    duration: Literal[300,900,3600,86400] = 300


class CryptoPick(CryptoPayload):
    request_id: str | None = Field(default=None,max_length=80)
    choice: Literal['up','down']
    stake: StrictInt
    profit_percent: StrictInt


class EventPick(GamePayload):
    request_id: str | None = Field(default=None,max_length=80)
    stake: StrictInt
    profit_percent: StrictInt
    event_id: str = Field(pattern=r'^\d{1,20}$')
    market_id: str = Field(pattern=r'^\d{1,20}$')
    choice: str = Field(max_length=100)


def install(app,path,authenticate,member_guard,staff_guard,wallet_mode="demo",reserve_guard=None):
    initialize(path)
    if wallet_mode=="coins":
        from prediction_reserve import initialize as initialize_coins
        initialize_coins(path)

    async def authorize(payload, staff=False):
        user=authenticate(payload.init_data)
        await (staff_guard if staff else member_guard)(payload.chat_id,user)
        return user

    if wallet_mode=="coins":
        class ReserveAction(GamePayload):
            action: Literal["deposit","withdraw","enable","pause","refund"]
            amount: str = "0"
            request_id: str = Field(min_length=16,max_length=80)
            prediction_id: StrictInt | None = None

        async def owner(payload):
            user=authenticate(payload.init_data)
            if reserve_guard is None:
                raise HTTPException(403,"Owner/developer reserve access is not configured.")
            await reserve_guard(payload.chat_id,user)
            return user

        @app.post("/api/games/staff/reserve/view")
        async def reserve_view(payload:GamePayload):
            user=await owner(payload)
            from prediction_reserve import database as bank_database,reserve_state,wallet_cents
            with bank_database(path) as db:
                state=reserve_state(db,payload.chat_id)
                pending=[dict(r) for r in db.execute("SELECT id,user_id,name,question,stake,profit_percent,closes_at FROM coin_predictions WHERE chat_id=? AND result='pending' ORDER BY closes_at LIMIT 50",(payload.chat_id,))]
                return {**state,"actor_balance_cents":wallet_cents(db,payload.chat_id,user["id"]),"pending":pending}

        @app.post("/api/games/staff/reserve/action")
        async def reserve_action(payload:ReserveAction):
            user=await owner(payload)
            from prediction_reserve import manage,settle as refund,database as bank_database
            if payload.action=="refund":
                with bank_database(path) as db:
                    row=db.execute("SELECT id,closes_at FROM coin_predictions WHERE id=? AND chat_id=?",(payload.prediction_id,payload.chat_id)).fetchone()
                if not row:raise HTTPException(404,"Prediction not found in this group.")
                if row["closes_at"]+3600>time.time():
                    raise HTTPException(409,"Manual refunds are only available after a prediction is over one hour overdue.")
                refund(path,payload.prediction_id,"refund",actor_id=user["id"])
            else:
                manage(path,payload.chat_id,user["id"],payload.action,payload.amount,payload.request_id)
            return {"message":"Reserve action saved. Refunds always return coins to the original member."}

    @app.post('/api/games/overview')
    async def overview(payload:GamePayload):
        user=await authorize(payload)
        from custom_prediction_events import process_deadlines, initialize as initialize_custom
        initialize_custom(path)
        process_deadlines(path)
        await refresh_results(path,payload.chat_id,user['id'],wallet_mode)
        selected=selection(path,payload.chat_id)
        async def live(e):
            try:
                return event(await fetch(GAMMA+'/events/'+e['id'], ttl=30))
            except HTTPException:
                return {**e,'unavailable':True}
        selected['events']=await asyncio.gather(*(live(e) for e in selected['events']))
        if wallet_mode=="coins":
            from prediction_reserve import history
            return {**selected,**history(path,payload.chat_id,user["id"]),"stakes":STAKES,"server_time":int(time.time()),
                    "rules":"Coin predictions use your member balance. Correct returns stake plus the confirmed percentage profit; incorrect loses the stake; ties and unanswered community events refund the stake. Amounts are exact to 0.01 coin. Profit rates are payout terms, not winning probabilities. Existing demo points are not converted."}
        with database(path) as db:
            db.execute('INSERT OR IGNORE INTO demo_wallets(chat_id,user_id,balance) VALUES(?,?,100000)',(payload.chat_id,user['id']))
            balance=db.execute('SELECT balance FROM demo_wallets WHERE chat_id=? AND user_id=?',(payload.chat_id,user['id'])).fetchone()[0]
            history=[dict(r) for r in db.execute('SELECT * FROM demo_predictions WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 50', (payload.chat_id,user['id']))]
            score=db.execute('SELECT COALESCE(SUM(awarded),0) FROM demo_predictions WHERE chat_id=? AND user_id=?', (payload.chat_id,user['id'])).fetchone()[0]
        return {**selected,'history':history,'score':score,'balance':balance/100,'stakes':STAKES,'server_time':int(time.time()),'rules':'Free play: profit = stake × confirmed profit percentage. Correct returns stake plus profit; incorrect loses the stake; crypto tie refunds the stake. Rates are demo payout terms, not winning probabilities. Already-locked predictions retain their original terms. Demo points cannot be converted to coins or cashed out.'}

    @app.post('/api/games/crypto/chart')
    async def chart(payload:CryptoPayload):
        await authorize(payload)
        granularity=900 if payload.duration==86400 else 60
        points=await candles(payload.asset,granularity=granularity)
        return {'points':points,'price':await quote(payload.asset),'profit_percent':89,'source':'Coinbase '+payload.asset+'-USD','server_time':int(time.time())}

    @app.post('/api/games/crypto/predict')
    async def crypto_pick(payload:CryptoPick):
        user=await authorize(payload)
        if payload.stake not in STAKES:
            raise HTTPException(400,'Choose a permitted preset stake: 5, 10, 20, 30, 40, 50 or 100.')
        if payload.profit_percent!=89:
            raise HTTPException(409,'Crypto profit rate is 89%. Refresh the game before confirming.')
        start=await quote(payload.asset)
        now=int(time.time())
        closes=(now//60+1)*60+payload.duration
        return insert_prediction(path,payload.chat_id,user,'crypto',payload.asset,
                                 f'{payload.asset}: {payload.choice.upper()} over {payload.duration//60} minutes',
                                 payload.choice,payload.duration,closes,start,stake=payload.stake,profit_percent=89,wallet_mode=wallet_mode,request_id=payload.request_id)

    @app.post('/api/games/event/predict')
    async def event_pick(payload:EventPick):
        user=await authorize(payload)
        if payload.stake not in STAKES:
            raise HTTPException(400,'Choose a preset stake.')
        selected=selection(path,payload.chat_id)
        if payload.event_id not in [e['id'] for e in selected['events']]:
            raise HTTPException(409,'This event is no longer in the group’s daily selection.')
        raw=event(await fetch(GAMMA+'/events/'+payload.event_id, ttl=0))
        m=next((m for m in raw['markets'] if m['id']==payload.market_id),None)
        if not m or not m['playable'] or payload.choice not in m['outcomes']:
            raise HTTPException(409,'This outcome is unavailable or the market is closed.')
        index=m['outcomes'].index(payload.choice)
        rate=m['profit_percent'][index] if index<len(m['profit_percent']) else 89
        if payload.profit_percent!=rate:
            raise HTTPException(409,'The profit rate changed. Refresh daily events and review the new percentage.')
        return insert_prediction(path,payload.chat_id,user,'event',m['id'],m['question'],payload.choice,0,m['closes_at'],stake=payload.stake,profit_percent=rate,wallet_mode=wallet_mode,request_id=payload.request_id)

    @app.post('/api/games/staff/catalogue')
    async def browse(payload:BrowsePayload):
        await authorize(payload,True)
        return await catalogue(payload.cursor,payload.department)

    @app.post('/api/games/staff/select')
    async def choose(payload:SelectPayload):
        user=await authorize(payload,True)
        if len(set(payload.event_ids))!=3 or any(not e.isdigit() or len(e)>20 for e in payload.event_ids):
            raise HTTPException(400,'Choose three different provider events.')
        if selection(path,payload.chat_id)['unlock_at']>time.time():
            raise HTTPException(409,'This group’s selection is still locked for 24 hours.')
        events=[event(raw) for raw in await asyncio.gather(*(fetch(GAMMA+'/events/'+e,ttl=0) for e in payload.event_ids))]
        if any(not any(m['playable'] for m in e['markets']) for e in events):
            raise HTTPException(409,'One selected event has no open predictions. Replace it and try again.')
        return save_selection(path,payload.chat_id,user['id'],events)
