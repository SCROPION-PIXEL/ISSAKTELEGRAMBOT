"""Per-group media switches. Existing individual sticker/emoji rules stay intact."""
from contextlib import closing
import sqlite3
import time

KINDS = {'stickers': 'Stickers', 'emoji': 'Emoji', 'gifs': 'GIFs'}
SPECIFIC = {'pack': ('blocked_sticker_packs','set_name'), 'custom_emoji': ('blocked_custom_emojis','custom_emoji_id'), 'unicode_emoji': ('blocked_unicode_emojis','emoji')}


def initialise(path):
    with closing(sqlite3.connect(path)) as database,database:
        database.execute('CREATE TABLE IF NOT EXISTS media_category_rules(chat_id INTEGER,kind TEXT,blocked INTEGER NOT NULL,updated_by INTEGER NOT NULL,updated_at INTEGER NOT NULL,PRIMARY KEY(chat_id,kind))')


def categories(path,chat_id):
    with closing(sqlite3.connect(path)) as database:
        try: rows=database.execute('SELECT kind,blocked FROM media_category_rules WHERE chat_id=?',(chat_id,)).fetchall()
        except sqlite3.OperationalError as error:
            if 'no such table' not in str(error):raise
            rows=[]
    values=dict(rows)
    return {kind:bool(values.get(kind,False)) for kind in KINDS}


def set_category(path,chat_id,kind,blocked,actor_id):
    if kind not in KINDS or type(blocked) is not bool:raise ValueError('Invalid media rule.')
    initialise(path)
    with closing(sqlite3.connect(path)) as database,database:
        database.execute('INSERT INTO media_category_rules VALUES(?,?,?,?,?) ON CONFLICT(chat_id,kind) DO UPDATE SET blocked=excluded.blocked,updated_by=excluded.updated_by,updated_at=excluded.updated_at',(chat_id,kind,int(blocked),actor_id,int(time.time())))


def individual_rules(path,chat_id):
    result=[]
    with closing(sqlite3.connect(path)) as database:
        for kind,(table,column) in SPECIFIC.items():
            try:rows=database.execute(f'SELECT {column} FROM {table} WHERE chat_id=? ORDER BY {column}',(chat_id,)).fetchall()
            except sqlite3.OperationalError as error:
                if 'no such table' not in str(error):raise
                rows=[]
            result.extend({'kind':kind,'value':row[0]} for row in rows)
    return result


def unblock_individual(path,chat_id,kind,value):
    if kind not in SPECIFIC:raise ValueError('Invalid individual rule.')
    table,column=SPECIFIC[kind]
    with closing(sqlite3.connect(path)) as database,database:
        database.execute(f'DELETE FROM {table} WHERE chat_id=? AND {column}=?',(chat_id,value))
