"""zone.py — пояс показа бота: агент называет, хранилище помнит последний известный, вход держит его в памяти.

Одно место на всех, кто узнаёт о смене пояса: привет агента, сигнал `sig_settings_changed` и запись пояса самим
администратором (`after` — раздел «🔧 Сервис»). Порядок один: перечитать у агента → записать в хранилище → сбросить
память входа (`Gate.forget`), чтобы следующее же обновление рисовалось в новом поясе. Агент не ответил — показ по
последнему известному: запись, которая к этому привела, уже состоялась, и отказом она не становится.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import timezone
from typing import Any

from awgbot.agent.settings import api as settings_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.store import Db, meta
from awgbot.common.clock import show_zone
from awgbot.proto.errors import RemoteError

log = logging.getLogger(__name__)

Forget = Callable[[str | None], None]


def _why(e: BaseException) -> str:
    return e.name if isinstance(e, RemoteError) else type(e).__name__


async def pull(settings: Any, db: Db, *, strict: bool = False) -> tuple[str, bool] | None:
    """Пояс показа от агента — в хранилище; ответ — (имя, сменился ли). Агент не ответил — `None`: остаётся последний
    известный; `strict` — исключение наверх (циклу очереди: номер сигнала не поднимается, сигнал придёт снова)."""
    try:
        with acting(SELF):
            got = await settings.zone()
    except Exception as e:                                       # noqa: BLE001 — показ по последнему известному
        if strict:
            log.warning("пояс показа не получен от агента (%s) — сигнал придёт снова", _why(e))
            raise
        log.warning("пояс показа не получен от агента (%s) — показ по последнему известному", _why(e))
        return None
    if await db.run(meta.zone) == got.name:
        return str(got.name), False
    await db.run(meta.set_zone, got.name)
    return str(got.name), True


async def renew(settings: Any, db: Db, forget: Forget | None, *, strict: bool = False) -> str | None:
    """Перечитать → записать → сбросить память входа, если пояс сменился. Ответ — имя действующего пояса; агент не
    ответил — `None` (`strict` — как у `pull`)."""
    got = await pull(settings, db, strict=strict)
    if got is None:
        return None
    name, changed = got
    if changed and forget is not None:
        forget(None)
    return name


async def after(data: Mapping[str, Any]) -> dict[str, Any]:
    """После записи пояса (`section.After`): часы этого же обновления — в новом поясе, тем же моментом и для той же
    роли; агент не ответил — экран в прежнем поясе."""
    from awgbot.bot.middleware import clock_for              # вход тянет aiogram: процесс бота грузит его после хранилища
    link: Link = data["link"]
    gate = data.get("gate")
    name = await renew(link.of(settings_api.Api, "settings"), data["db"], None if gate is None else gate.forget)
    clock = data.get("clock")
    if name is None or clock is None:
        return {}
    return {"clock": clock_for(str(data.get("role") or ""), show_zone(name, timezone.utc), clock.now)}


__all__ = ["Forget", "after", "pull", "renew"]
