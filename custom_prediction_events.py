"""Staff-authored events. Demo stakes only; deadline processing is restart-safe."""
import asyncio
import logging
import time
from fastapi import HTTPException
from pydantic import Field, StrictInt
from prediction_games import GamePayload, STAKES, database, insert_prediction


def initialize(path):
    with database(path) as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS custom_prediction_events(
          id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER NOT NULL,creator_id INTEGER NOT NULL,
          title TEXT NOT NULL,description TEXT NOT NULL,answer_a TEXT NOT NULL,answer_b TEXT NOT NULL,
          rate_a INTEGER NOT NULL,rate_b INTEGER NOT NULL,created_at INTEGER NOT NULL,closes_at INTEGER NOT NULL,
          winner INTEGER,resolved_by INTEGER,resolved_at INTEGER,status TEXT NOT NULL DEFAULT 'open',
          reminder_sent INTEGER NOT NULL DEFAULT 0,reminder_lease INTEGER NOT NULL DEFAULT 0);
          CREATE INDEX IF NOT EXISTS custom_event_deadlines ON custom_prediction_events(status,closes_at);''')
        if 'accepts_until' not in {r[1] for r in db.execute('PRAGMA table_info(custom_prediction_events)')}:
            db.execute('ALTER TABLE custom_prediction_events ADD COLUMN accepts_until INTEGER')
        db.execute('UPDATE custom_prediction_events SET accepts_until=closes_at WHERE accepts_until IS NULL')


def process_deadlines(path,now=None):
    now=int(time.time()) if now is None else now
    with database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        for event in db.execute('SELECT * FROM custom_prediction_events WHERE status="open" AND closes_at<=?',(now,)).fetchall():
            winner=event['answer_a' if event['winner']==0 else 'answer_b'] if event['winner'] is not None else None
            for row in db.execute('SELECT * FROM demo_predictions WHERE kind="custom" AND target=? AND chat_id=? AND result="pending"',
                                  (str(event['id']),event['chat_id'])).fetchall():
                result='refunded' if winner is None else 'correct' if row['choice']==winner else 'incorrect'
                cents=row['stake']*100 if result=='refunded' else row['stake']*(100+row['profit_percent']) if result=='correct' else 0
                db.execute('UPDATE demo_wallets SET balance=balance+? WHERE chat_id=? AND user_id=?',(cents,row['chat_id'],row['user_id']))
                db.execute('UPDATE demo_predictions SET result=?,awarded=?,settled_at=? WHERE id=? AND result="pending"',
                           (result,cents/100,now,row['id']))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='coin_predictions'").fetchone():
                from prediction_reserve import settle_in_transaction
                for row in db.execute("SELECT id FROM coin_predictions WHERE kind='custom' AND target=? AND chat_id=? AND result='pending'",
                                      (str(event["id"]),event["chat_id"])).fetchall():
                    settle_in_transaction(db,row["id"],winner if winner is not None else "refund")
            db.execute('UPDATE custom_prediction_events SET status=? WHERE id=?',('refunded' if winner is None else 'settled',event['id']))


def list_events(path,chat_id,staff=False):
    process_deadlines(path)
    with database(path) as db:
        return [dict(r) for r in db.execute('SELECT * FROM custom_prediction_events WHERE chat_id=? '+
                ('' if staff else 'AND status="open" AND winner IS NULL ')+
                'ORDER BY CASE WHEN status="open" THEN 0 ELSE 1 END,closes_at LIMIT 50',(chat_id,))]


class CreateEvent(GamePayload):
    title:str=Field(min_length=5,max_length=160)
    description:str=Field(min_length=10,max_length=2000)
    answer_a:str=Field(min_length=1,max_length=60)
    answer_b:str=Field(min_length=1,max_length=60)
    rate_a:StrictInt=Field(ge=1,le=100)
    rate_b:StrictInt=Field(ge=1,le=100)
    duration_minutes:StrictInt=Field(ge=5,le=43200)
    accept_minutes:StrictInt=Field(ge=1,le=43200)


class ResolveEvent(GamePayload):
    event_id:StrictInt=Field(gt=0)
    answer:StrictInt=Field(ge=0,le=1)


class PickEvent(ResolveEvent):
    request_id: str | None = Field(default=None,max_length=80)
    stake:StrictInt
    profit_percent:StrictInt


def install(app,path,authenticate,member_guard,staff_guard,wallet_mode="demo"):
    initialize(path)
    async def authorize(payload,staff=False):
        user=authenticate(payload.init_data)
        await (staff_guard if staff else member_guard)(payload.chat_id,user)
        return user

    @app.post('/api/games/custom/list')
    async def member_list(payload:GamePayload):
        await authorize(payload)
        return {'events':list_events(path,payload.chat_id),'server_time':int(time.time())}

    @app.post('/api/games/staff/custom/list')
    async def staff_list(payload:GamePayload):
        await authorize(payload,True)
        return {'events':list_events(path,payload.chat_id,True),'server_time':int(time.time())}

    @app.post('/api/games/staff/custom/create')
    async def create(payload:CreateEvent):
        user=await authorize(payload,True)
        if payload.accept_minutes>payload.duration_minutes:
            raise HTTPException(400,'Prediction acceptance must end no later than the event deadline.')
        a,b=payload.answer_a.strip(),payload.answer_b.strip()
        if not a or not b or a.casefold()==b.casefold() or len(payload.title.strip())<5 or len(payload.description.strip())<10:
            raise HTTPException(400,'Provide a clear title, description and two different answers.')
        now=int(time.time())
        with database(path) as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM custom_prediction_events WHERE chat_id=? AND status="open"',(payload.chat_id,)).fetchone()[0]>=20:
                raise HTTPException(409,'Finish existing events before creating more (20 active maximum).')
            cursor=db.execute('INSERT INTO custom_prediction_events(chat_id,creator_id,title,description,answer_a,answer_b,rate_a,rate_b,created_at,closes_at,accepts_until) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (payload.chat_id,user['id'],payload.title.strip(),payload.description.strip(),a,b,payload.rate_a,payload.rate_b,now,now+payload.duration_minutes*60,now+payload.accept_minutes*60))
        return {'id':cursor.lastrowid,'message':'Community event published. Its terms cannot be edited after publication.'}

    @app.post('/api/games/staff/custom/resolve')
    async def resolve(payload:ResolveEvent):
        user=await authorize(payload,True)
        with database(path) as db:
            db.execute('BEGIN IMMEDIATE')
            now=int(time.time())
            event=db.execute('SELECT * FROM custom_prediction_events WHERE id=? AND chat_id=?',(payload.event_id,payload.chat_id)).fetchone()
            if not event or event['status']!='open' or event['winner'] is not None or now>=event['closes_at']:
                raise HTTPException(409,'Event closed or already answered. The result cannot be changed.')
            if now<event['closes_at']-3600:
                raise HTTPException(409,'Record the real answer during the event’s final hour.')
            db.execute('UPDATE custom_prediction_events SET winner=?,resolved_by=?,resolved_at=? WHERE id=?',
                       (payload.answer,user['id'],now,event['id']))
        return {'message':'Answer recorded. New predictions are closed; payouts happen at the event deadline.'}

    @app.post('/api/games/custom/predict')
    async def predict(payload:PickEvent):
        user=await authorize(payload)
        if payload.stake not in STAKES:
            raise HTTPException(400,'Choose a preset demo stake.')
        with database(path) as db:
            event=db.execute('SELECT * FROM custom_prediction_events WHERE id=? AND chat_id=?',(payload.event_id,payload.chat_id)).fetchone()
        if not event:
            raise HTTPException(404,'Event not found in this group.')
        return insert_prediction(path,payload.chat_id,user,'custom',str(event['id']),event['title'],
                event['answer_a' if payload.answer==0 else 'answer_b'],0,event['closes_at'],
                stake=payload.stake,profit_percent=payload.profit_percent,wallet_mode=wallet_mode,request_id=payload.request_id)


async def run_reminders(path,bot,interval=15):
    logger=logging.getLogger(__name__)
    while True:
        try:
            now=int(time.time())
            with database(path) as db:
                db.execute('BEGIN IMMEDIATE')
                events=[dict(r) for r in db.execute('SELECT * FROM custom_prediction_events WHERE status="open" AND winner IS NULL AND reminder_sent=0 AND closes_at>? AND closes_at<=? AND reminder_lease<? LIMIT 20',(now,now+3600,now))]
                for event in events:
                    db.execute('UPDATE custom_prediction_events SET reminder_lease=? WHERE id=?',(now+300,event['id']))
            for event in events:
                try:
                    await bot.send_message(event['chat_id'],
                        f'⏳ COMMUNITY EVENT · FINAL HOUR\n\n{event["title"]}\n\nAdmins, owner or developer: open Mini App → staff panel → Custom Events and record the real answer before the deadline.\n\n1. {event["answer_a"]}\n2. {event["answer_b"]}\n\nNo answer by the deadline = automatic refund of all demo stakes. This is free play, not real coins.')
                    with database(path) as db:
                        db.execute('UPDATE custom_prediction_events SET reminder_sent=1 WHERE id=?',(event['id'],))
                except Exception:
                    logger.warning('Community-event reminder failed for event %s; retry scheduled.',event['id'])
        except Exception:
            logger.exception('Community event deadline worker will retry.')
        await asyncio.sleep(interval)


async def run_deadlines(path,bot,interval=15):
    async def refunds():
        while True:
            try:
                process_deadlines(path)
            except Exception:
                logging.getLogger(__name__).exception('Community event settlement will retry.')
            await asyncio.sleep(interval)
    tasks=[asyncio.create_task(refunds()),asyncio.create_task(run_reminders(path,bot,interval))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
