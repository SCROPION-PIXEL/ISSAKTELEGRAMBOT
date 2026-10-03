"""Member lookup from live Telegram status and recorded group activity."""
from contextlib import closing
import sqlite3
import time


def record_join(path, chat_id, user_id, joined_at=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS observed_member_joins(chat_id INTEGER,user_id INTEGER,joined_at INTEGER,PRIMARY KEY(chat_id,user_id))")
        db.execute("INSERT OR REPLACE INTO observed_member_joins VALUES(?,?,?)",(chat_id,user_id,int(time.time()) if joined_at is None else joined_at))


def resolve_member_id(path, chat_id, query):
    text=str(query).strip()
    if text.isdigit() and int(text)>0:return int(text)
    if not text.startswith('@'):raise ValueError("Enter a numeric member ID or @username.")
    with closing(sqlite3.connect(path)) as db:
        row=db.execute("SELECT user_id FROM member_stats WHERE chat_id=? AND lower(username)=lower(?)",(chat_id,text[1:])).fetchone()
    if not row:raise ValueError("Username not found in this group's records. Reply to their message or use their numeric ID.")
    return row[0]


def member_records(path,chat_id,user_id):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory=sqlite3.Row
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        stats=db.execute("SELECT message_count,last_activity_message_at FROM member_stats WHERE chat_id=? AND user_id=?",(chat_id,user_id)).fetchone()
        joined=db.execute("SELECT joined_at FROM observed_member_joins WHERE chat_id=? AND user_id=?",(chat_id,user_id)).fetchone() if 'observed_member_joins' in tables else None
        if not joined and 'referrals' in tables:joined=db.execute("SELECT created_at FROM referrals WHERE chat_id=? AND referee_id=?",(chat_id,user_id)).fetchone()
        last=db.execute("SELECT MAX(created_at) FROM member_message_history WHERE chat_id=? AND user_id=?",(chat_id,user_id)).fetchone()[0] if 'member_message_history' in tables else None
    return {"messages":stats['message_count'] if stats else 0,"joined_at":joined[0] if joined else None,"last_message_at":max(last or 0,stats['last_activity_message_at'] if stats else 0) or None}


async def member_info(telegram_bot,path,chat_id,query):
    uid=resolve_member_id(path,chat_id,query)
    member=await telegram_bot.get_chat_member(chat_id,uid)
    import bot as moderation
    from supporters import verified_supporter
    supporter = await verified_supporter(telegram_bot, uid, member.user.full_name)
    return {"id":uid,"name":member.user.full_name,"username":member.user.username,"supporter":supporter,"status":str(member.status),"language":member.user.language_code,"warns":moderation.active_warning_count(chat_id,uid),**member_records(path,chat_id,uid)}
