"""Presentation-only BAN coins. Database fields and numeric rewards are unchanged."""
import logging
import re
from html import escape
from telegram.error import BadRequest
from telegram.ext import ExtBot

COIN_EMOJI_ID = "5904274065589281488"
COIN_FALLBACK = "💰"
COIN_PACK_URL = "https://t.me/addemoji/banemojispack"
POINT_WORD = re.compile(r"(?<![\w/@.])points?(?!\w|\.[A-Za-z])", re.IGNORECASE)
HTML_TOKEN = re.compile(r"(<[^>]+>)")


def currency_label(text, symbol=COIN_FALLBACK):
    return POINT_WORD.sub(symbol, text)


def currency_html(text, already_html=False, animated=True):
    icon = f'<tg-emoji emoji-id="{COIN_EMOJI_ID}">{COIN_FALLBACK}</tg-emoji>' if animated else COIN_FALLBACK
    if not already_html:
        return escape(currency_label(text, "\ue000")).replace("\ue000", icon)
    pieces = HTML_TOKEN.split(text)
    code_depth = 0
    for index, piece in enumerate(pieces):
        if index % 2:
            tag = piece.lower()
            if re.match(r"<(?:code|pre)(?:\s|>)", tag):
                code_depth += 1
            elif re.match(r"</(?:code|pre)>", tag):
                code_depth = max(0, code_depth - 1)
        else:
            pieces[index] = currency_label(piece, COIN_FALLBACK if code_depth else icon)
    return "".join(pieces)


def currency_payload(endpoint, data, animated=True):
    result = dict(data)
    if endpoint in {"sendMessage", "editMessageText", "sendPhoto", "editMessageCaption", "sendAnimation", "sendVideo", "sendDocument"}:
        field = "text" if endpoint in {"sendMessage", "editMessageText"} else "caption"
        text = result.get(field)
        if isinstance(text, str) and POINT_WORD.search(text):
            mode = result.get("parse_mode")
            entities = result.get("entities" if field == "text" else "caption_entities")
            # Explicit entities are left intact rather than corrupting UTF-16 offsets.
            if not entities and mode in {None, "HTML"}:
                result[field] = currency_html(text, mode == "HTML", animated)
                result["parse_mode"] = "HTML"
    if endpoint == "setMyCommands":
        commands = []
        for command in result.get("commands", []):
            item = command.to_dict() if hasattr(command, "to_dict") else dict(command)
            item["description"] = currency_label(item["description"])
            commands.append(item)
        result["commands"] = commands
    if endpoint == "answerCallbackQuery" and result.get("text"):
        result["text"] = currency_label(result["text"])
    markup = result.get("reply_markup")
    if markup:
        markup = markup.to_dict() if hasattr(markup, "to_dict") else markup
        if isinstance(markup, dict) and "inline_keyboard" in markup:
            markup = dict(markup)
            markup["inline_keyboard"] = [[dict(button, text=currency_label(button["text"])) for button in row] for row in markup["inline_keyboard"]]
            result["reply_markup"] = markup
    return result


class CurrencyBot(ExtBot):
    """Brand all outgoing command text without renaming stored balances or commands."""
    async def _do_post(self, endpoint, data, **kwargs):
        prepared = currency_payload(endpoint, data)
        try:
            return await super()._do_post(endpoint, prepared, **kwargs)
        except BadRequest:
            if '<tg-emoji emoji-id="' not in str(prepared.get("text", "") or prepared.get("caption", "")):
                raise
            logging.getLogger(__name__).warning("Custom coin rejected; retrying with standard coin. Check bot-owner Premium eligibility.")
            return await super()._do_post(endpoint, currency_payload(endpoint, data, animated=False), **kwargs)
