"""peerroutes.py — роутеры роли администратора второго сервера: ввод аварийного кода (`code`, peercode) и
экран роли (`role`, peeradmin). Отдельным модулем, чтобы обработчики над агентом (peercodeask,
peerscreen) и прежнего слоя (peercode, peeradmin) регистрировались на одном роутере без встречного
импорта: прежний модуль импортирует модуль над агентом раньше своих обработчиков — порядок прежний.

Фильтры: сообщения экрана роли — только роли; кнопки экрана роли и всё окна кода — роли или общему
администратору обоих серверов (экран роли — раздел его «🛟 Резерв»).
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import PeerAdminFilter, RoleFilter

role = Router(name="peeradmin")
role.message.filter(RoleFilter("peer_admin"))
role.callback_query.filter(PeerAdminFilter())

code = Router(name="peercode")
code.message.filter(PeerAdminFilter())                    # только код в состоянии PeerCode
code.callback_query.filter(PeerAdminFilter())

__all__ = ["code", "role"]
