"""updates.py — слова отказов модуля обновлений: кнопки набора.

Те же всплывашки, что прежде: «⬆️ Обновить» и «🔁 Повторить» — ход уже идёт, обновлять не на что,
цель сменилась, идёт смена ключей линка или подключение шлюза; пара серверов не даёт действовать
над хостом — словами отказчика резерва (пользователи у второго сервера, его пользователи здесь,
свои правки ещё переносятся, жду его журнал). «🔁 Повторить» под уведомлением о неудачном догоне
шлюза — сервер без кворума, ход идёт, повторять нечего.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.fleet import UPDATE_LINKS_BUSY_TOAST, UPDATE_RUNNING_TOAST
from awgbot.bot.texts.refusals.migration import AWAY, HOSTING
from awgbot.bot.texts.reserve.quorum import ADMIN_FENCED
from awgbot.bot.texts.updates import UPDATE_NOTHING, UPDATE_TARGET_CHANGED_TOAST

# свои правки ещё переносятся ко второму серверу / жду его журнал после потери связи
WAIT_TAIL: Final = ("Изменения, сделанные здесь перед переездом на «{name}», ещё переносятся туда — {what} станет "
                    "возможным после завершения")
WAIT_JOURNAL: Final = ("Жду журнал изменений после потери связи от «{name}» — {what} станет возможным после его "
                       "получения (либо отмени ожидание)")
GW_RETRY_NOTHING: Final = "Повторять нечего: шлюз не ждёт повтора"


def _away(data: Mapping[str, object]) -> str:
    return AWAY.format(name=data.get("peer") or "")


def _hosting(data: Mapping[str, object]) -> str:
    return HOSTING.format(name=data.get("peer") or "")


def _waiting(data: Mapping[str, object]) -> str:
    tpl = WAIT_TAIL if data.get("wait") == "tail" else WAIT_JOURNAL
    return tpl.format(name=data.get("peer") or "", what="обновление")


Entry = Union[str, Callable[[Mapping[str, object]], str]]

# отказы хода: «⬆️ Обновить» и «🔁 Повторить» (повтор начинает ход тем же путём)
_RUN: Final[Mapping[str, Entry]] = {
    "running": UPDATE_RUNNING_TOAST, "nothing": UPDATE_NOTHING, "changed": UPDATE_TARGET_CHANGED_TOAST,
    "links": UPDATE_LINKS_BUSY_TOAST, "reserve_away": _away, "reserve_hosting": _hosting,
    "reserve_waiting": _waiting,
}

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    **{("updates.fleet_start", why): entry for why, entry in _RUN.items()},
    **{("updates.fleet_retry", why): entry for why, entry in _RUN.items()},
    ("updates.fleet_gw_retry", "fenced"): ADMIN_FENCED,
    ("updates.fleet_gw_retry", "running"): UPDATE_RUNNING_TOAST,
    ("updates.fleet_gw_retry", "nothing"): GW_RETRY_NOTHING,
}

__all__ = ["GW_RETRY_NOTHING", "WAIT_JOURNAL", "WAIT_TAIL", "WORDS"]
