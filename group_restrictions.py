"""Persistent, developer-managed group mention policy."""
import re
import sqlite3
import time
from contextlib import closing
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError, BadRequest

DEFAULTS = {'enabled': True, 'member': True, 'admin': True, 'owner': True, 'unknown': True}

def initialize(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS group_mention_restrictions (chat_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, member INTEGER NOT NULL, admin INTEGER NOT NULL, owner INTEGER NOT NULL, unknown INTEGER NOT NULL, updated_by INTEGER NOT NULL, updated_at INTEGER NOT NULL)')

def policy(path, chat_id):
    initialize(path)
    with closing(sqlite3.connect(path)) as db:
        row = db.execute('SELECT enabled,member,admin,owner,unknown FROM group_mention_restrictions WHERE chat_id=?', (chat_id,)).fetchone()
    return dict(zip(DEFAULTS, map(bool, row))) if row else DEFAULTS.copy()

def save(path, chat_id, values, actor_id):
    if set(values) != set(DEFAULTS) or any(type(value) is not bool for value in values.values()):
        raise ValueError('A complete set of boolean mention settings is required.')
    initialize(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('INSERT OR REPLACE INTO group_mention_restrictions VALUES (?,?,?,?,?,?,?,?)',
                   (chat_id, *(int(values[key]) for key in DEFAULTS), actor_id, int(time.time())))

def present(member):
    return member.status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER} or (member.status == ChatMemberStatus.RESTRICTED and member.is_member)

def mentions(message,ignore_links=False):
    # Entity parsing excludes emails and /command@bot suffixes, and covers captions.
    names, ids = set(), set()
    for entities, text, parse in [(getattr(message, 'entities', ()) or (), getattr(message, 'text', '') or '', getattr(message, 'parse_entity', None)),
                                 (getattr(message, 'caption_entities', ()) or (), getattr(message, 'caption', '') or '', getattr(message, 'parse_caption_entity', None))]:
        for entity in entities:
            value = parse(entity) if parse else text.encode('utf-16-le')[entity.offset*2:(entity.offset+entity.length)*2].decode('utf-16-le')
            if entity.type == 'mention': names.add(value.lstrip('@').casefold())
            elif entity.type == 'text_mention' and entity.user: ids.add(entity.user.id)
            elif not ignore_links and entity.type in {'url', 'text_link'}:
                link = entity.url if entity.type == 'text_link' else value
                match = re.fullmatch(r'(?:https?://)?(?:t\.me|telegram\.me)/([a-zA-Z0-9_]{5,32})(?:/\d+)?/?', link or '', re.I)
                if match and match[1].lower() not in {'addstickers', 'addemoji', 'share', 'proxy', 'socks', 'joinchat'}: names.add(match[1].casefold())
    return names, ids

async def should_delete(path, chat, user, message, telegram_bot):
    from developer_access import is_developer
    anonymous = bool(getattr(message, 'sender_chat', None) and message.sender_chat.id == chat.id)
    if is_developer(user.id) or (user.is_bot and not anonymous): return False
    names, ids = mentions(message)
    if not names and not ids: return False
    rules = policy(path, chat.id)
    if not rules['enabled']: return False
    if anonymous:
        role = 'admin'  # Telegram hides the real actor; use the stricter admin policy.
    else:
        actor = await telegram_bot.get_chat_member(chat.id, user.id)
        role = 'owner' if actor.status == ChatMemberStatus.OWNER else 'admin' if actor.status == ChatMemberStatus.ADMINISTRATOR else 'member'
    if not rules[role]: return False
    if role in {'admin','owner'}:
        # Staff may share outside links; direct @mentions retain their separate policy.
        names,ids=mentions(message,ignore_links=True)
        if not names and not ids:return False
    info = await telegram_bot.get_chat(chat.id)
    if getattr(info, 'username', None): names.discard(info.username.casefold())
    # Known usernames are always checked live; renamed/departed users are not trusted.
    candidates = {}
    with closing(sqlite3.connect(path)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='member_stats'").fetchone():
            for uid, name in db.execute('SELECT user_id,username FROM member_stats WHERE chat_id=? AND username IS NOT NULL', (chat.id,)):
                candidates.setdefault(name.casefold(), set()).add(uid)
    known = [user, await telegram_bot.get_me()]
    reply = getattr(message, 'reply_to_message', None)
    if reply and getattr(reply, 'from_user', None): known.append(reply.from_user)
    for member in await telegram_bot.get_chat_administrators(chat.id): known.append(member.user)
    for person in known:
        if person.username: candidates.setdefault(person.username.casefold(), set()).add(person.id)
    for uid in ids:
        try:
            if not present(await telegram_bot.get_chat_member(chat.id, uid)): return True
        except BadRequest: return True
    for name in names:
        valid = False
        for uid in candidates.get(name, ()):
            try:
                member = await telegram_bot.get_chat_member(chat.id, uid)
                if present(member) and (member.user.username or '').casefold() == name:
                    valid = True
                    break
            except BadRequest: continue
        if valid: continue
        try:
            target = await telegram_bot.get_chat('@' + name)
        except BadRequest:
            if rules['unknown']: return True
            continue
        if target.id != chat.id: return True
    return False
