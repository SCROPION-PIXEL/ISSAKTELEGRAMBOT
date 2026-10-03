"""Telegram administrator changes, with live rights checks and an audit trail."""
from contextlib import closing
import json
import sqlite3
import time
import unicodedata
from fastapi import HTTPException
from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import TelegramError
from developer_access import is_developer

RIGHTS = {
    'can_manage_chat': 'Manage group', 'can_delete_messages': 'Delete messages',
    'can_restrict_members': 'Ban and restrict members', 'can_invite_users': 'Invite members',
    'can_pin_messages': 'Pin messages', 'can_change_info': 'Change group info',
    'can_manage_video_chats': 'Manage video chats', 'can_manage_topics': 'Manage topics',
    'can_post_stories': 'Post stories', 'can_edit_stories': 'Edit stories',
    'can_delete_stories': 'Delete stories', 'can_manage_tags': 'Manage member tags',
    'can_promote_members': 'Add and remove other administrators',
}


def rights_of(member):
    return {key: bool(getattr(member, key, False)) for key in RIGHTS}


async def bot_authority(bot, chat_id):
    chat = await bot.get_chat(chat_id)
    me = await bot.get_me()
    membership = await bot.get_chat_member(chat_id, me.id)
    enabled = chat.type == ChatType.SUPERGROUP and membership.status == ChatMemberStatus.ADMINISTRATOR and bool(getattr(membership, 'can_promote_members', False))
    return enabled, membership


def initialise_audit(path):
    with closing(sqlite3.connect(path)) as database, database:
        database.execute('CREATE TABLE IF NOT EXISTS administrator_action_audit(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, actor_id INTEGER NOT NULL, target_id INTEGER NOT NULL, action TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, created_at INTEGER NOT NULL)')


async def change_admin(bot, path, chat_id, actor_id, target_id, action, rights, title):
    # The API verifies the actor's live owner/developer role before calling here.
    if target_id <= 0 or target_id == actor_id or is_developer(target_id):
        raise HTTPException(403, 'Your own account and the developer account are protected here.')
    if action not in {'rights', 'remove', 'title'}:
        raise HTTPException(400, 'Invalid administrator action.')
    if set(rights) - set(RIGHTS) or any(type(value) is not bool for value in rights.values()):
        raise HTTPException(400, 'Invalid administrator rights.')
    if action == 'title' and (len(title) > 16 or any(unicodedata.category(char) not in {'Lu','Ll','Lt','Lm','Lo','Mn','Mc','Nd','Nl','No','Zs','Pc','Pd','Ps','Pe','Pi','Pf','Po'} for char in title)):
        raise HTTPException(400, 'Use a title of 0–16 characters without emoji or control characters.')
    enabled, own = await bot_authority(bot, chat_id)
    if not enabled:
        raise HTTPException(403, 'Use a supergroup and give the bot the Add New Admins right first.')
    target = await bot.get_chat_member(chat_id, target_id)
    if target.user.is_bot or target.status == ChatMemberStatus.OWNER:
        raise HTTPException(403, 'The group owner and bot accounts cannot be changed here.')
    if target.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED} or (target.status == ChatMemberStatus.RESTRICTED and not target.is_member):
        raise HTTPException(400, 'Select a current group member.')
    existing = target.status == ChatMemberStatus.ADMINISTRATOR
    if existing and not getattr(target, 'can_be_edited', False):
        raise HTTPException(403, 'Telegram does not allow this bot to edit this administrator. Use the group owner’s Telegram settings.')
    if action in {'remove', 'title'} and not existing:
        raise HTTPException(400, 'Select an existing administrator.')
    before = {'status': str(target.status), 'rights': rights_of(target), 'title': getattr(target, 'custom_title', '') or ''}
    initialise_audit(path)
    if action == 'rights':
        if set(rights) != set(RIGHTS):
            raise HTTPException(400, 'Choose a complete set of rights before saving.')
        if not any(rights.values()):
            raise HTTPException(400, 'Choose at least one right, or use Remove administrator.')
        rights = dict(rights)
        rights['can_manage_chat'] = True
        for key, value in rights.items():
            if value and not getattr(own, key, False):
                raise HTTPException(403, 'The bot cannot grant a right it does not have: ' + RIGHTS[key])
        kwargs = {**rights, 'is_anonymous': bool(getattr(target, 'is_anonymous', False))}
        after = {'rights': rights}
    elif action == 'remove':
        kwargs = {key: False for key in RIGHTS}
        kwargs.update(is_anonymous=False, can_post_messages=False, can_edit_messages=False, can_manage_direct_messages=False)
        after = {'status': 'member'}
    else:
        kwargs = None
        after = {'title': title}
    try:
        if action == 'title':
            changed = await bot.set_chat_administrator_custom_title(chat_id, target_id, title)
        else:
            changed = await bot.promote_chat_member(chat_id, target_id, **kwargs)
        if not changed:
            raise HTTPException(502, 'Telegram did not confirm the change. Refresh before trying again.')
    except TelegramError as error:
        raise HTTPException(502, 'Telegram could not confirm the change. Refresh the administrator list before trying again.') from error
    with closing(sqlite3.connect(path)) as database, database:
        database.execute('INSERT INTO administrator_action_audit(chat_id,actor_id,target_id,action,before_json,after_json,created_at) VALUES(?,?,?,?,?,?,?)', (chat_id,actor_id,target_id,action,json.dumps(before),json.dumps(after),int(time.time())))
        if action == 'remove' and database.execute("SELECT 1 FROM sqlite_master WHERE name='admin_permissions'").fetchone():
            database.execute('DELETE FROM admin_permissions WHERE chat_id=? AND user_id=?', (chat_id,target_id))
    return {'message': {'rights':'Administrator rights saved.', 'remove':'Administrator removed. They remain a group member.', 'title':'Administrator title saved.'}[action]}
