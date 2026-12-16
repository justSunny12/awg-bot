"""deliver.py — слово `role`: что сервер говорит шлюзу о его месте.

`role` — первое слово сервера в обычной сессии (несёт нонс сервера): по нему шлюз понимает, что сессия настоящая.
Дальше оно уходит только при смене тела: активен ли слот (порт `Traffic.active` — какой слот несёт трафик, решает
маршрутизация), есть ли другой шлюз (`standby`: у шлюза честные хвосты и заголовок рецепта роутера), имя слота у
сервера (имя устройства и подпись в скобках — значение провода, не текст экрана), адреса сети слота в туннеле
(меняются с подсетями — `role` уходит заново сам), выпуск и линия сервера, адаптеры сервера (его бот — ссылкой в
чате шлюза; бот не поднят — пусто).
"""
from __future__ import annotations

import logging

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan.forms import LABEL_MAX
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.slots")

HANDLE_MAX = 32
NAME_MAX = 64


def body(ctx: Ctx, slot: int) -> dict[str, Json] | None:
    """Тело `role` слота по базе, без опроса интерфейсов (приветствие не ждёт хоста). Строки слота нет — `None`;
    маршрутизация не назвала активный слот (отказ порта) — `ApiError` как есть: роль с выдуманным «не активен»
    не уходит."""
    rows = ctx.store.rows.all()
    row = next((r for r in rows if r.id == int(slot)), None)
    if row is None:
        return None
    active = ctx.traffic.get().active()
    name = _slot.device_name(ctx, row.device)
    if row.label:
        name = f"{name} ({row.label})"
    return {"active": active is not None and int(active) == int(slot), "standby": any(r.id != row.id for r in rows),
            "name": " ".join(name.split())[:LABEL_MAX], "lan_virtual": _virtual(ctx, slot),
            "server": own_release.VERSION, "line": own_release.LINE, "adapters": _adapters(ctx)}


def _virtual(ctx: Ctx, slot: int) -> list[Json]:
    """Адреса в туннеле сети слота; не узнать — пусто: роль важнее показа (строка журнала — раз на причину)."""
    try:
        return [str(t.twin) for t in ctx.parts.lan.slot_twins(SlotId(int(slot)))]
    except Exception as e:                                # noqa: BLE001 — показ на шлюзе, не решение
        if ctx.live.tell_once(f"{int(slot)}:role_twins:{e}"):
            log.warning("slots: адреса в туннеле слота %s для слова role: %s", slot, e)
        return []


def _adapters(ctx: Ctx) -> list[Json]:
    try:
        ad = ctx.telegram.adapter()
    except Exception as e:                                # noqa: BLE001 — бот сервера не назван: пусто
        if ctx.live.tell_once(f"role_adapter:{e}"):
            log.warning("slots: адаптер бота сервера для слова role не прочитан: %s", e)
        return []
    if not ad.on or not ad.handle:
        return []
    return [{"p": ident.PROVIDER, "handle": ad.handle[:HANDLE_MAX], "name": ad.name[:NAME_MAX]}]


__all__ = ["body"]
