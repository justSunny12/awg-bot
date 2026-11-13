"""rsvbridge.py — что экраны резерва ещё берут у прежнего слоя.

Карточка пары собирается над агентом (bot/screens/reserve.py), кроме двух блоков, сборщики которых
пишут при чтении, — чтение договора их не отдаёт:
  • строка DNS-записи — свой адрес резолвом запоминается в состоянии записи (последний удачный,
    на случай, когда резолв не удастся);
  • блок голосов — ключи голосования, впервые сошедшиеся у всех, отмечаются «подтверждёнными».
Сервисы берутся из данных события (bot/screens/bridge), как у прочих мостов; вне события сервисов
нет — блоков на карточке нет. Модуль уходит, когда эти сборщики перестанут писать (автоматы резерва).
"""
from __future__ import annotations

from typing import Any

from awgbot.bot.screens import bridge


def _blocks(s: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    return dict(s.reserve_dns_screen_data() or {}), dict(s._quorum_card_safe() or {})


async def card_blocks() -> tuple[dict[str, Any], dict[str, Any]]:
    """(строка DNS-записи, блок голосов) карточки — словарями прежней сборки, одним заходом в поток."""
    from awgbot.bot.handlers.common import call
    services = bridge.get("services")
    if services is None:
        return {}, {}
    return await call(_blocks, services)


__all__ = ["card_blocks"]
