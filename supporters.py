"""Live supporter verification, shared by bot commands and Mini App claims."""
import re
import asyncio
import unicodedata
from dataclasses import dataclass
from telegram.error import TelegramError, NetworkError


def _normalized(text):
    # Telegram profile edits can include decorative Unicode and invisible marks.
    return "".join(char for char in unicodedata.normalize("NFKC", text or "")
                   if unicodedata.category(char) != "Cf").casefold()


def _name_matches(text):
    return bool(re.search(r"(?<!\w)@bancmdchat(?!\w)", _normalized(text)))


def _bio_matches(text):
    # Search anywhere in a longer bio, while rejecting a different longer tag.
    return bool(re.search(r"#ban4life(?!\w)", _normalized(text)))


@dataclass(frozen=True)
class SupporterVerification:
    verified: bool
    name_matches: bool
    bio_matches: bool | None
    status: str


def supporter_profile_matches(display_name: str, bio: str) -> bool:
    return _name_matches(display_name) and _bio_matches(bio)


async def supporter_verification(bot, user_id: int, display_name: str = ""):
    """Read the live name and bio together; never trust stale leaderboard names."""
    for attempt in range(2):
        try:
            profile = await asyncio.wait_for(bot.get_chat(user_id), timeout=6)
            break
        except (NetworkError, TimeoutError):
            if attempt == 0:
                await asyncio.sleep(.2)
                continue
            return SupporterVerification(False, _name_matches(display_name), None, "temporary_error")
        except TelegramError:
            return SupporterVerification(False, _name_matches(display_name), None, "profile_unavailable")
    name = " ".join(filter(None, [getattr(profile, "first_name", None), getattr(profile, "last_name", None)]))
    name_ok = _name_matches(name or display_name)
    bio = getattr(profile, "bio", None)
    if bio is None:
        return SupporterVerification(False, name_ok, None, "bio_unavailable")
    bio_ok = _bio_matches(bio)
    verified = name_ok and bio_ok
    return SupporterVerification(verified, name_ok, bio_ok, "verified" if verified else "requirements_missing")


async def verified_supporter(bot, user_id: int, display_name: str) -> bool:
    return (await supporter_verification(bot, user_id, display_name)).verified


async def mark_ranking_supporters(bot, entries):
    """Mark current verified supporters, deduplicating profile reads per board."""
    semaphore = asyncio.Semaphore(4)
    async def check(user_id):
        async with semaphore:
            return user_id, (await supporter_verification(bot, user_id)).verified
    statuses = dict(await asyncio.gather(*(check(user_id) for user_id in {entry['user_id'] for entry in entries})))
    for entry in entries:
        entry['supporter'] = statuses.get(entry['user_id'], False)
    return entries


async def mark_panel_supporters(bot, records, id_key="user_id", flag="supporter"):
    """Annotate presentation records without changing stored names or identities."""
    entries = [{"user_id": record[id_key]} for record in records if record.get(id_key)]
    await mark_ranking_supporters(bot, entries)
    statuses = {entry["user_id"]: entry["supporter"] for entry in entries}
    for record in records:
        record[flag] = statuses.get(record.get(id_key), False)
    return records
