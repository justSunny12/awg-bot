"""misses.py — счёт неверных кодов администратора: предел на актора за окно.

Код администратора отдаёт установку целиком, а форма его известна: без предела
его подбирали бы, сколько успеют за срок кода. Считает тот, кто сверяет код, —
поэтому предел один для всех клиентов агента и переживает перезапуск любого из
них: счёт лежит в хранилище модуля.

Считается по актору, а не по коду и не общим числом: чужие неверные попытки не
запирают администратора — со своего аккаунта он предъявит верный код, сколько
бы ни ошибались остальные. Запертому актору не помогает и верный код: отказ
идёт до сверки, иначе предел не ограничивал бы перебор. Отказ за пределом новой
записью не становится — окно отсчитывается от самих неверных кодов, а не от
последней попытки.

Каждая запись счёта — своя транзакция, отдельная от предъявления: отказ кода
откатывает всё, что предъявление успело записать, а счёт обязан остаться.
Записи старше окна убираются при каждой записи счёта — отдельной уборки нет.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Final

from awgbot.agent.identity.model import ADMIN_MISS_MAX, ADMIN_MISS_WINDOW_S, TOO_MANY
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent")

_WINDOW: Final = timedelta(seconds=ADMIN_MISS_WINDOW_S)


def _live(store: Store, clock: Clock) -> dict[str, list[str]]:
    """Счёт без записей старше окна; момент, который не разобрать, — не запись."""
    edge = clock.now() - _WINDOW
    out: dict[str, list[str]] = {}
    for actor, seen in store.misses().items():
        kept = []
        for at in seen:
            try:
                fresh = clock.parse(at) > edge
            except ValueError:
                fresh = False
            if fresh:
                kept.append(at)
        if kept:
            out[actor] = kept
    return out


def check(store: Store, clock: Clock, actor: str) -> None:
    """Предел актора исчерпан — `denied{why: too_many}`. Только чтение: отказ за
    пределом не стоит базе записи."""
    if len(_live(store, clock).get(actor, ())) >= ADMIN_MISS_MAX:
        log.warning("код администратора от %s не сверяется: неверных за окно уже %d", actor, ADMIN_MISS_MAX)
        raise ApiError("denied", {"why": TOO_MANY})


def note(store: Store, clock: Clock, actor: str) -> None:
    """Актор предъявил неверный код. Запись не прошла — строка журнала: отказ
    кода, ради которого она делалась, человек получает как есть."""
    try:
        with store.tx(immediate=True):
            seen = _live(store, clock)
            seen.setdefault(actor, []).append(clock.moment())
            store.misses_put(seen)
    except Exception as e:                                 # noqa: BLE001 — счёт не подменяет собой отказ кода
        log.warning("неверный код администратора от %s не посчитан: %s", actor, e)


def clear(store: Store, clock: Clock, actor: str) -> None:
    """Актор предъявил верный код — его счёт начинается заново. Код уже принят
    и записан: отказ этой записи его не отменяет."""
    try:
        with store.tx(immediate=True):
            seen = _live(store, clock)
            if actor not in seen:
                return                                     # сбрасывать нечего — и записи не будет
            del seen[actor]
            store.misses_put(seen)
    except Exception as e:                                 # noqa: BLE001 — предъявление состоялось
        log.warning("счёт неверных кодов администратора у %s не сброшен: %s", actor, e)
