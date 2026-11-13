"""_router.py — роутер бота шлюза: в чате только администратор (роль называет агент шлюза)."""
from __future__ import annotations

import logging

from aiogram import Router

from awgbot.bot.filters import RoleFilter

log = logging.getLogger("awgbot.gateway")

router = Router(name="gateway")
router.message.filter(RoleFilter("admin"))
router.callback_query.filter(RoleFilter("admin"))

__all__ = ["log", "router"]
