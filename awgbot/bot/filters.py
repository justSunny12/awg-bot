"""filters.py — фильтр маршрутизации по роли (её проставил middleware)."""

from __future__ import annotations

from aiogram.filters import BaseFilter
from aiogram.types import TelegramObject


class RoleFilter(BaseFilter):
    """Пропускает событие, если data['role'] ∈ разрешённых. Роль кладёт
    AccessMiddleware; фильтры aiogram получают её как kwarg."""

    def __init__(self, *roles: str):
        self.roles = set(roles)

    async def __call__(self, event: TelegramObject, role: str = "", **kw) -> bool:
        return role in self.roles


class PeerAdminFilter(BaseFilter):
    """Кнопки экрана роли админа второго сервера: сама роль — или админ этого
    сервера, когда он же админ второго (экран роли — раздел его «🛟 Резерв»)."""

    async def __call__(self, event: TelegramObject, role: str = "", agent=None, **kw) -> bool:
        if role == "peer_admin":
            return True
        if role == "admin" and agent is not None:
            # «тот же человек» решается по участнику (основные аккаунты на двух серверах бывают разными) —
            # чтением модуля резерва, признаком с тем же коротким кэшем и сбросом, что у слотов middleware:
            # чтения на каждое сообщение администратора ни к чему
            try:
                from awgbot.agent import access_cache
                from awgbot.bot.middleware import _PEER_SELF_SLOT
                hit = access_cache.get(_PEER_SELF_SLOT)
                if hit is not None:
                    return bool(hit[1])
                same = bool(await agent.reserve.self_admin())
                access_cache.put(_PEER_SELF_SLOT, "admin", same)
                return same
            except Exception:                                 # noqa: BLE001
                return False
        return False


__all__ = ["RoleFilter", "PeerAdminFilter"]
