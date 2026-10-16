"""Read-only member history. Never infer absent actors or historical balances."""
import sqlite3
from contextlib import closing

REASONS = {'participation':'Accepted-message reward','daily_reward':'Daily claim','supporter_bonus':'Verified supporter bonus','claim_loyalty_bonus':'Claim loyalty bonus','referral_reward':'Confirmed referral reward','admin_transfer':'Coins granted','gamble':'Game result','jackpot':'Jackpot result','duel_stake':'Duel stake','duel_prize':'Duel prize','cashout_hold':'Cashout coins reserved','cashout_refund':'Cashout refund','set_balance':'Balance replaced','promotion_balance_clear':'Balance cleared after promotion'}
REASONS.update({'prediction_stake':'Prediction stake reserved','prediction_payout':'Winning prediction paid','prediction_refund':'Prediction stake refunded','prediction_reserve_deposit':'Game reserve funded','prediction_reserve_withdraw':'Game reserve withdrawal'})
SYSTEM = {'participation','daily_reward','supporter_bonus','claim_loyalty_bonus','referral_reward','promotion_balance_clear','prediction_stake','prediction_payout','prediction_refund'}

def history(path, chat_id, user_id, kind='coins', before=None):
    if kind not in {'coins','claims','referrals','messages'}: raise ValueError('Unknown activity category.')
    with closing(sqlite3.connect(path)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        member=db.execute('SELECT user_id,display_name,username,points+fraction_cents/100.0 AS points,message_count,games_played,total_wagered FROM member_stats WHERE chat_id=? AND user_id=?',(chat_id,user_id)).fetchone()
        if not member: raise ValueError('This member has no recorded history in this group.')
        totals=db.execute('SELECT COUNT(*) AS records,COALESCE(SUM(amount),0) AS net,COALESCE(SUM(CASE WHEN amount>0 THEN amount ELSE 0 END),0) AS earned,COALESCE(SUM(CASE WHEN amount<0 THEN -amount ELSE 0 END),0) AS spent FROM point_ledger WHERE chat_id=? AND user_id=?',(chat_id,user_id)).fetchone()
        claim_count=db.execute('SELECT COUNT(*) FROM daily_claims WHERE chat_id=? AND user_id=?',(chat_id,user_id)).fetchone()[0]
        referral_count=db.execute('SELECT COUNT(*),COALESCE(SUM(qualified_at IS NOT NULL),0) FROM referrals WHERE chat_id=? AND referrer_id=?',(chat_id,user_id)).fetchone()
        args=[chat_id,user_id];limit=51
        if kind=='coins':
            condition=''
            if before is not None: condition=' AND l.id<?';args.append(int(before))
            rows=db.execute('SELECT l.id,l.amount,l.reason,l.created_at,l.actor_user_id,a.display_name AS actor_name,a.username AS actor_username FROM point_ledger l LEFT JOIN member_stats a ON a.chat_id=l.chat_id AND a.user_id=l.actor_user_id WHERE l.chat_id=? AND l.user_id=?'+condition+' ORDER BY l.id DESC LIMIT ?',[*args,limit]).fetchall()
            records=[]
            for row in rows[:50]:
                record=dict(row);actor=record['actor_user_id'];reason=record['reason']
                record['label']=REASONS.get(reason,reason.replace('_',' '))
                if reason=='admin_transfer' and actor==0: record['label']='Welcome bonus'
                record['source']='Bot · automatic reward/rule' if reason in SYSTEM or (reason=='admin_transfer' and actor==0) else 'Bot · automatic refund' if reason=='cashout_refund' and actor is None else 'Actor not recorded' if actor is None else ('@'+record['actor_username'] if record['actor_username'] else record['actor_name'] or 'Unknown name')+f' · ID {actor}'
                records.append(record)
            cursor=records[-1]['id'] if records else None
        elif kind=='claims':
            condition=''
            if before is not None: condition=' AND claimed_on<?';args.append(str(before))
            rows=db.execute('SELECT claimed_on FROM daily_claims WHERE chat_id=? AND user_id=?'+condition+' ORDER BY claimed_on DESC LIMIT ?',[*args,limit]).fetchall()
            records=[dict(row) for row in rows[:50]];cursor=records[-1]['claimed_on'] if records else None
        elif kind=='referrals':
            condition=''
            if before is not None: condition=' AND r.referee_id<?';args.append(int(before))
            rows=db.execute('SELECT r.referee_id,r.referee_name,r.created_at,r.qualified_at,m.username FROM referrals r LEFT JOIN member_stats m ON m.chat_id=r.chat_id AND m.user_id=r.referee_id WHERE r.chat_id=? AND r.referrer_id=?'+condition+' ORDER BY r.referee_id DESC LIMIT ?',[*args,limit]).fetchall()
            records=[dict(row) for row in rows[:50]];cursor=records[-1]['referee_id'] if records else None
        else:
            condition=''
            if before is not None: condition=' AND activity_date<?';args.append(str(before))
            rows=db.execute('SELECT activity_date,message_count FROM member_message_days WHERE chat_id=? AND user_id=?'+condition+' ORDER BY activity_date DESC LIMIT ?',[*args,limit]).fetchall()
            records=[dict(row) for row in rows[:50]];cursor=records[-1]['activity_date'] if records else None
    return {'member':dict(member),'summary':{**dict(totals),'claims':claim_count,'invited':referral_count[0],'confirmed':referral_count[1],'unexplained_balance_difference':round(member['points']-totals['net'],2)},'kind':kind,'records':records,'next':cursor if len(rows)>50 else None,
            'note':'Only saved records are shown. Names are current recorded names, not historical snapshots. Older balance replacements/resets may be missing; a balance difference is not proof of abuse. Messages are accepted daily totals, not individual message logs. Referral rows are ordered by member ID.'}
