"""common.py — общее экранов настроек: панель под ними, ответ службы хоста, без которого экран всё равно открывается."""
from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import errors
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import ADMIN
from awgbot.proto.errors import RemoteError


def under(gateways: bool, *, at_root: bool = False) -> InlineKeyboardMarkup:
    got = bar(ADMIN, "settings", gateways=gateways, at_root=at_root)
    assert got is not None
    return got


def host(got: Any) -> Any:
    """Ответ о хосте; служба хоста не ответила или занята — `None` («не узнать»), иной отказ — наружу."""
    if not isinstance(got, RemoteError):
        return got
    kind = errors.kind_of(got)
    if kind not in ("host", "host_busy"):
        raise got
    errors.note(got, kind)
    return None


__all__ = ["host", "under"]
