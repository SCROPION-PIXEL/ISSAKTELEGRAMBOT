"""Durable, group-only scheduled announcements. No billing or channel delivery."""
import asyncio
import logging
import re
import secrets
import sqlite3
import time
from contextlib import closing
from telegram.error import Forbidden, TelegramError

logger=logging.getLogger(__name__)

def initialize(path):
    with closing(sqlite3.connect(path)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS promotion_jobs (chat_id INTEGER PRIMARY KEY,content TEXT NOT NULL,minutes INTEGER NOT NULL,next_at REAL NOT NULL,enabled INTEGER NOT NULL,version TEXT NOT NULL,created_by INTEGER NOT NULL)')

def parse(text):
    parts=(text or '').split(None,1)
    body=parts[1].strip() if len(parts)==2 else ''
    if body.lower()=='off':return None
    match=re.fullmatch(r'(.+?)\s+([0-9]+)',body,re.S)
    if not match or not match[1].strip() or not 1<=int(match[2])<=525600:
        raise ValueError('Use /promote Your announcement 30\nThe last number is the interval in minutes (1–525600).\nStop: /promote off')
    return match[1].strip(),int(match[2])

def save(path,chat_id,actor,content,minutes,now=None):
    now=time.time() if now is None else now
    initialize(path)
    with closing(sqlite3.connect(path)) as db,db:
        db.execute('INSERT OR REPLACE INTO promotion_jobs VALUES(?,?,?,?,1,?,?)',(chat_id,content,minutes,now+minutes*60,secrets.token_hex(16),actor))

def stop(path,chat_id):
    initialize(path)
    with closing(sqlite3.connect(path)) as db,db:
        return db.execute('UPDATE promotion_jobs SET enabled=0 WHERE chat_id=? AND enabled=1',(chat_id,)).rowcount>0

def disable(path,chat_id,version):
    with closing(sqlite3.connect(path)) as db,db:
        db.execute('UPDATE promotion_jobs SET enabled=0 WHERE chat_id=? AND version=?',(chat_id,version))

def claim(path,job,now):
    # Advance before sending: overlapping workers/restarts never replay missed copies.
    with closing(sqlite3.connect(path)) as db,db:
        return db.execute('UPDATE promotion_jobs SET next_at=? WHERE chat_id=? AND version=? AND enabled=1 AND next_at<=?',(now+job['minutes']*60,job['chat_id'],job['version'],now)).rowcount==1

async def tick(path,telegram_bot,approved,allowed,now=None):
    now=time.time() if now is None else now
    with closing(sqlite3.connect(path)) as db:
        db.row_factory=sqlite3.Row
        jobs=[dict(row) for row in db.execute('SELECT * FROM promotion_jobs WHERE enabled=1 AND next_at<=? ORDER BY next_at LIMIT 100',(now,))]
    for job in jobs:
        try:
            if not approved(job['chat_id']):
                disable(path,job['chat_id'],job['version']);continue
            if not await allowed(job['chat_id'],job['created_by']):
                disable(path,job['chat_id'],job['version']);continue
            if not claim(path,job,now):continue
            await telegram_bot.send_message(chat_id=job['chat_id'],text=job['content'],parse_mode=None)
        except Forbidden:
            disable(path,job['chat_id'],job['version'])
        except TelegramError:
            logger.warning('Scheduled promotion delivery failed in %s; no immediate retry',job['chat_id'])

async def run(path,telegram_bot,approved,allowed):
    initialize(path)
    while True:
        try:await tick(path,telegram_bot,approved,allowed)
        except Exception:logger.exception('Promotion scheduler cycle failed')
        await asyncio.sleep(5)
