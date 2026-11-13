"""claimbridge.py — что вход по коду ещё берёт у прежнего слоя.

Гость, ставший владельцем по приглашению, забирает переданные ему устройства, и их прежнему
владельцу уходит уведомление со счётом его мест («место освободилось: можно добавить ещё N»).
Профиль дарителя новому владельцу агент не читает — он чужой, а уведомления людям переходят на
события отдельным этапом; до него места дарителя читает прежний слой. Сервисы — из данных события
(bot/screens/bridge); вне события их нет — счёта нет, и уведомления тоже.
"""
from __future__ import annotations

from awgbot.bot.screens import bridge


async def donor_quota(profile: int) -> tuple[int, int] | None:
    """(занято мест, предел мест) профиля-дарителя; вне события — `None`."""
    from awgbot.bot.handlers.common import call
    services = bridge.get("services")
    if services is None:
        return None
    used, limit = await call(services.device_quota, int(profile))
    return int(used), int(limit)


__all__ = ["donor_quota"]
