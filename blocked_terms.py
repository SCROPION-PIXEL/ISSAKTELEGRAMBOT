"""Group-specific /blockaz phrases and durable first-offence notices."""
from contextlib import closing
import re
import sqlite3
import time


def initialise(db):
    db.execute("CREATE TABLE IF NOT EXISTS blockaz_terms(chat_id INTEGER,term TEXT,added_by INTEGER,created_at INTEGER,PRIMARY KEY(chat_id,term))")
    db.execute("CREATE TABLE IF NOT EXISTS blockaz_notices(chat_id INTEGER,user_id INTEGER,noticed_at INTEGER,PRIMARY KEY(chat_id,user_id))")


def add_term(path,chat_id,term,actor_id):
    term=' '.join(term.split()).casefold()
    if not term or len(term)>200 or not any(char.isalnum() for char in term):
        raise ValueError('Use /blockaz <word or phrase up to 200 characters>.')
    with closing(sqlite3.connect(path)) as db,db:
        initialise(db)
        result=db.execute('INSERT OR IGNORE INTO blockaz_terms VALUES(?,?,?,?)',(chat_id,term,actor_id,int(time.time())))
        return result.rowcount==1


def match_term(path,chat_id,text):
    normal=' '.join(text.split()).casefold()
    with closing(sqlite3.connect(path)) as db,db:
        initialise(db)
        terms=[row[0] for row in db.execute('SELECT term FROM blockaz_terms WHERE chat_id=? ORDER BY length(term) DESC,term',(chat_id,))]
    return next((term for term in terms if re.search(r'(?<!\w)'+re.escape(term)+r'(?!\w)',normal)),None)


def first_notice(path,chat_id,user_id):
    """Atomically permit one notice; every later offence must count a warning."""
    with closing(sqlite3.connect(path)) as db,db:
        initialise(db)
        result=db.execute('INSERT OR IGNORE INTO blockaz_notices VALUES(?,?,?)',(chat_id,user_id,int(time.time())))
        return result.rowcount==1
