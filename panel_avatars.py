"""Best-effort Telegram profile photos; optional decoration cannot block a panel."""
import asyncio
from telegram.error import TelegramError


async def member_avatars(bot, entries, limit=None):
    ids = list(dict.fromkeys(entry.get('user_id') for entry in entries if type(entry.get('user_id')) is int))
    if limit is not None:
        ids = ids[:limit]
    if bot is None:
        return {}
    semaphore = asyncio.Semaphore(4)
    async def read(user_id):
        async with semaphore:
            async def download():
                photos = await bot.get_user_profile_photos(user_id, limit=1)
                if not photos.photos:
                    return None
                file = await bot.get_file(photos.photos[0][-1].file_id)
                photo = bytes(await file.download_as_bytearray())
                return photo if len(photo) <= 2_000_000 else None
            try:
                return user_id, await asyncio.wait_for(download(), timeout=5)
            except (TelegramError, TimeoutError):
                return user_id, None
    return {user_id: photo for user_id, photo in await asyncio.gather(*(read(user_id) for user_id in ids)) if photo}
