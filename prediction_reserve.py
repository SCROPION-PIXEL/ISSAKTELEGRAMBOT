"""Reserve-backed predictions. All monetary arithmetic uses integer cents."""
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from decimal import Decimal
from fastapi import HTTPException

MAX_CENTS = 9_000_000_000_000_000
STAKES = (5,10,20,30,40,50,100)

@contextmanager
def database(path):
    with closing(sqlite3.connect(path,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        with db:
            yield db

def initialize(path):
    with database(path) as db:
        if "fraction_cents" not in {r[1] for r in db.execute("PRAGMA table_info(member_stats)")}:
            db.execute("ALTER TABLE member_stats ADD COLUMN fraction_cents INTEGER NOT NULL DEFAULT 0")
        if "amount_cents" not in {r[1] for r in db.execute("PRAGMA table_info(point_ledger)")}:
            db.execute("ALTER TABLE point_ledger ADD COLUMN amount_cents INTEGER")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS prediction_reserves(
          chat_id INTEGER PRIMARY KEY,available_cents INTEGER NOT NULL DEFAULT 0 CHECK(available_cents>=0),
          locked_cents INTEGER NOT NULL DEFAULT 0 CHECK(locked_cents>=0),enabled INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS coin_predictions(
          id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER NOT NULL,user_id INTEGER NOT NULL,name TEXT NOT NULL,
          kind TEXT NOT NULL,target TEXT NOT NULL,question TEXT NOT NULL,choice TEXT NOT NULL,
          duration INTEGER NOT NULL,created_at INTEGER NOT NULL,closes_at INTEGER NOT NULL,
          start_price TEXT,end_price TEXT,result TEXT NOT NULL DEFAULT 'pending',stake INTEGER NOT NULL,
          stake_cents INTEGER NOT NULL,profit_percent INTEGER NOT NULL,profit_cents INTEGER NOT NULL,
          awarded_cents INTEGER NOT NULL DEFAULT 0,settled_at INTEGER,request_id TEXT NOT NULL,
          UNIQUE(chat_id,user_id,request_id));
        CREATE INDEX IF NOT EXISTS coin_prediction_pending ON coin_predictions(result,closes_at);
        CREATE TABLE IF NOT EXISTS prediction_reserve_ledger(
          id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER NOT NULL,actor_id INTEGER,
          prediction_id INTEGER,action TEXT NOT NULL,amount_cents INTEGER NOT NULL,created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS prediction_reserve_requests(
          chat_id INTEGER,actor_id INTEGER,request_id TEXT,action TEXT,amount_cents INTEGER,
          PRIMARY KEY(chat_id,actor_id,request_id));
        """)

def wallet_cents(db,chat_id,user_id):
    row=db.execute("SELECT points,fraction_cents FROM member_stats WHERE chat_id=? AND user_id=?",(chat_id,user_id)).fetchone()
    if not row:return 0
    if type(row["points"]) is not int or not 0<=row["fraction_cents"]<100:
        raise HTTPException(409,"Wallet requires review before coin predictions can be used.")
    value=row["points"]*100+row["fraction_cents"]
    if not 0<=value<=MAX_CENTS:raise HTTPException(409,"Wallet exceeds the supported prediction range.")
    return value

def change_wallet(db,chat_id,user_id,delta,reason,actor_id=None):
    after=wallet_cents(db,chat_id,user_id)+delta
    if not 0<=after<=MAX_CENTS:raise HTTPException(409,"Insufficient available coins or wallet limit reached.")
    if db.execute("UPDATE member_stats SET points=?,fraction_cents=? WHERE chat_id=? AND user_id=?",(*divmod(after,100),chat_id,user_id)).rowcount!=1:
        raise HTTPException(409,"Open your member profile before using the prediction wallet.")
    db.execute("INSERT INTO point_ledger(chat_id,user_id,actor_user_id,amount,amount_cents,reason,created_at) VALUES(?,?,?,?,?,?,?)",
               (chat_id,user_id,actor_id,delta/100,delta,reason,int(time.time())))
    return after

def reserve_state(db,chat_id):
    db.execute("INSERT OR IGNORE INTO prediction_reserves(chat_id) VALUES(?)",(chat_id,))
    row=dict(db.execute("SELECT * FROM prediction_reserves WHERE chat_id=?",(chat_id,)).fetchone())
    row["escrow_cents"]=db.execute("SELECT COALESCE(SUM(stake_cents),0) FROM coin_predictions WHERE chat_id=? AND result='pending'",(chat_id,)).fetchone()[0]
    return row

def amount_cents(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{1,12}(?:\.\d{1,2})?",value):
        raise HTTPException(400,"Enter a positive amount with at most two decimal places.")
    cents=int(Decimal(value)*100)
    if not 0<cents<=MAX_CENTS:raise HTTPException(400,"Amount is outside the supported range.")
    return cents

def manage(path,chat_id,actor_id,action,amount="0",request_id=None):
    if not isinstance(request_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}",request_id):
        raise HTTPException(400,"Refresh the reserve controls before confirming.")
    cents=amount_cents(amount) if action in ("deposit","withdraw") else 0
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        reserve=reserve_state(db,chat_id)
        prior=db.execute("SELECT action,amount_cents FROM prediction_reserve_requests WHERE chat_id=? AND actor_id=? AND request_id=?",(chat_id,actor_id,request_id)).fetchone()
        if prior:
            if prior["action"]!=action or prior["amount_cents"]!=cents:
                raise HTTPException(409,"This confirmation was already used for another reserve action.")
            return reserve
        if action in ("enable","pause"):
            if action=="enable" and reserve["available_cents"]<=0:raise HTTPException(409,"Fund the reserve before enabling predictions.")
            db.execute("UPDATE prediction_reserves SET enabled=? WHERE chat_id=?",(int(action=="enable"),chat_id))
            change=0
        elif action in ("deposit","withdraw"):
            if action=="withdraw" and cents>reserve["available_cents"]:raise HTTPException(409,"Only uncommitted reserve coins can be withdrawn.")
            if action=="deposit" and reserve["available_cents"]+reserve["locked_cents"]+cents>MAX_CENTS:raise HTTPException(409,"Reserve limit reached.")
            change=cents if action=="deposit" else -cents
            change_wallet(db,chat_id,actor_id,-change,"prediction_reserve_"+action,actor_id)
            db.execute("UPDATE prediction_reserves SET available_cents=available_cents+? WHERE chat_id=?",(change,chat_id))
        else:raise HTTPException(400,"Unknown reserve action.")
        db.execute("INSERT INTO prediction_reserve_ledger(chat_id,actor_id,action,amount_cents,created_at) VALUES(?,?,?,?,?)",(chat_id,actor_id,action,change,int(time.time())))
        db.execute("INSERT INTO prediction_reserve_requests VALUES(?,?,?,?,?)",(chat_id,actor_id,request_id,action,cents))
        return reserve_state(db,chat_id)

def insert(path,chat_id,user,kind,target,question,choice,duration,closes,start,stake,profit_percent,request_id):
    if type(stake) is not int or stake not in STAKES or type(profit_percent) is not int or not 1<=profit_percent<=100:
        raise HTTPException(400,"Choose a permitted coin stake and profit rate.")
    if not isinstance(request_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}",request_id):
        raise HTTPException(400,"Refresh the game before confirming this prediction.")
    now=int(time.time())
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("SELECT * FROM coin_predictions WHERE chat_id=? AND user_id=? AND request_id=?",(chat_id,user["id"],request_id)).fetchone()
        if old:
            if any(old[k]!=v for k,v in (("kind",kind),("target",target),("choice",choice),("duration",duration),("stake",stake),("profit_percent",profit_percent))):
                raise HTTPException(409,"This confirmation was already used for different terms.")
            return {"message":"This prediction was already saved; no extra coins were taken.","id":old["id"],"closes_at":old["closes_at"],"start_price":old["start_price"],"profit_percent":old["profit_percent"]}
        if closes<=now:raise HTTPException(409,"This prediction has closed.")
        if kind=="custom":
            event=db.execute("SELECT * FROM custom_prediction_events WHERE chat_id=? AND id=?",(chat_id,target)).fetchone()
            if not event or event["status"]!="open" or event["winner"] is not None or event["accepts_until"]<=now:
                raise HTTPException(409,"This community event is no longer accepting predictions.")
            index=0 if choice==event["answer_a"] else 1 if choice==event["answer_b"] else None
            if index is None or event["closes_at"]!=closes or event["rate_a" if index==0 else "rate_b"]!=profit_percent:
                raise HTTPException(409,"Event terms changed. Refresh the game.")
        if db.execute("SELECT 1 FROM coin_predictions WHERE chat_id=? AND user_id=? AND kind=? AND target=? AND duration=? AND (?='event' OR result='pending')",
                      (chat_id,user["id"],kind,target,duration,kind)).fetchone():
            raise HTTPException(409,"You already have a prediction for this market.")
        if db.execute("SELECT COUNT(*) FROM coin_predictions WHERE chat_id=? AND user_id=? AND result='pending'",(chat_id,user["id"])).fetchone()[0]>=40:
            raise HTTPException(409,"Finish some open predictions before adding another.")
        reserve=reserve_state(db,chat_id)
        profit=stake*profit_percent
        if not reserve["enabled"] or reserve["available_cents"]<profit:
            raise HTTPException(409,"Predictions are paused or the owner reserve cannot cover this payout. No coins were taken.")
        change_wallet(db,chat_id,user["id"],-stake*100,"prediction_stake")
        db.execute("UPDATE member_stats SET games_played=games_played+1,total_wagered=total_wagered+? WHERE chat_id=? AND user_id=?",(stake,chat_id,user["id"]))
        db.execute("UPDATE prediction_reserves SET available_cents=available_cents-?,locked_cents=locked_cents+? WHERE chat_id=?",(profit,profit,chat_id))
        name=" ".join(filter(None,(user.get("first_name"),user.get("last_name")))) or "Member"
        cursor=db.execute("INSERT INTO coin_predictions(chat_id,user_id,name,kind,target,question,choice,duration,created_at,closes_at,start_price,stake,stake_cents,profit_percent,profit_cents,request_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (chat_id,user["id"],name,kind,target,question,choice,duration,now,closes,start,stake,stake*100,profit_percent,profit,request_id))
        prediction_id=cursor.lastrowid
        db.execute("INSERT INTO prediction_reserve_ledger(chat_id,prediction_id,action,amount_cents,created_at) VALUES(?,?,?,?,?)",(chat_id,prediction_id,"lock_profit",-profit,now))
    return {"message":"Prediction locked. Your stake is escrowed and its profit is reserve-backed.","id":prediction_id,"closes_at":closes,"start_price":start,"profit_percent":profit_percent}

def settle_in_transaction(db,prediction_id,winner,end=None,actor_id=None):
    row=db.execute("SELECT * FROM coin_predictions WHERE id=? AND result='pending'",(prediction_id,)).fetchone()
    if not row:return False
    result="refunded" if winner=="refund" else "tie" if winner=="tie" else "correct" if row["choice"]==winner else "incorrect"
    payout=row["stake_cents"]+row["profit_cents"] if result=="correct" else row["stake_cents"] if result in ("refunded","tie") else 0
    reserve=reserve_state(db,row["chat_id"])
    if reserve["locked_cents"]<row["profit_cents"] or reserve["escrow_cents"]<row["stake_cents"]:
        raise RuntimeError("Reserve backing mismatch; settlement requires review.")
    if payout:change_wallet(db,row["chat_id"],row["user_id"],payout,"prediction_"+("payout" if result=="correct" else "refund"),actor_id)
    release=0 if result=="correct" else row["profit_cents"]+(row["stake_cents"] if result=="incorrect" else 0)
    db.execute("UPDATE prediction_reserves SET locked_cents=locked_cents-?,available_cents=available_cents+? WHERE chat_id=?",(row["profit_cents"],release,row["chat_id"]))
    now=int(time.time())
    db.execute("UPDATE coin_predictions SET result=?,awarded_cents=?,end_price=?,settled_at=? WHERE id=? AND result='pending'",(result,payout,end,now,prediction_id))
    db.execute("INSERT INTO prediction_reserve_ledger(chat_id,actor_id,prediction_id,action,amount_cents,created_at) VALUES(?,?,?,?,?,?)",
               (row["chat_id"],actor_id,prediction_id,result,release,now))
    return True

def settle(path,prediction_id,winner,end=None,actor_id=None):
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        return settle_in_transaction(db,prediction_id,winner,end,actor_id)

def history(path,chat_id,user_id):
    with database(path) as db:
        balance=wallet_cents(db,chat_id,user_id)
        rows=[dict(r) for r in db.execute("SELECT * FROM coin_predictions WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 50",(chat_id,user_id))]
        reserve=reserve_state(db,chat_id)
    for row in rows:row["awarded"]=row["awarded_cents"]/100
    return {"balance":balance/100,"history":rows,"currency":"coins","coin_mode":True,"reserve_ready":bool(reserve["enabled"]),"rounding":"Exact to 0.01 coin."}

def block_reset(db,chat_id,user_id=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='coin_predictions'").fetchone():return
    args=(chat_id,) if user_id is None else (chat_id,user_id)
    if db.execute("SELECT 1 FROM coin_predictions WHERE chat_id=? AND result='pending'"+("" if user_id is None else " AND user_id=?")+" LIMIT 1",args).fetchone():
        from group_reset import PendingCashoutsError
        raise PendingCashoutsError("Settle or refund open coin predictions before resetting these records.")
