"""Server-side developer identity shared by the bot and dashboard."""
import os

DEFAULT_DEVELOPER_ID = 7190533442


def developer_id():
    return int(os.getenv("BOT_DEVELOPER_ID", str(DEFAULT_DEVELOPER_ID)))


def is_developer(user_id):
    return type(user_id) is int and user_id == developer_id()
