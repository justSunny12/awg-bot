"""_reassert.py — рестарт юнита обвязки и линка: под замком применения, с троттлингом.

Документ конфигурации из канала (транзакции env+link и аплинка) применяется
тем же скриптом через тот же юнит — вперемешку прогоны переписывали бы юнит
друг другу посреди прогона. Прочие рестарты юнита (тик, «Восстановить», SSH)
идут через `reassert_guarded`: под общим замком применения без ожидания,
отказ словами. Отметка последнего реассерта (`_last_reassert`, monotonic) —
на объекте сервисов: её ставит и применение документа.
"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any, Final, cast

from awgbot.agent.gw.host.keys import log

if TYPE_CHECKING:
    from awgbot.agent.gw.host.ops import Host

# Между процессами (ручной запуск, юнит, systemd-run) прогоны разводит flock
# самого скрипта обвязки; внутри процесса — этот замок (прежнее имя —
# `domain/gateway/base._APPLY_LOCK`, тот же объект).
_APPLY_LOCK: Final = threading.Lock()

BUSY_APPLYING: Final = "обвязка сейчас применяется (конфигурация с сервера AWG) — повтори через минуту"
BUSY_ACTIVATING: Final = "обвязка ещё запускается — повтори через минуту"
STILL_APPLYING: Final = "обвязка всё ещё применяет настройки — итог в 🩺 Здоровье через несколько минут"

_REASSERT_MIN_INTERVAL: Final = 10 * 60


def reassert_guarded(h: "Host", why: str) -> tuple[bool, str]:
    """Единственный путь к рестарту юнита обвязки — для тика, кнопки
    «Восстановить», путей SSH и перехода имён обвязки.

    Под замком применения без ожидания: идёт применение (документ
    конфигурации из канала) — включение режима без VPN минуты стоит
    на apt, и рестарт юнита посреди него убил бы dpkg. Юнит уже в
    activating — то же самое, только запущено извне. Отказ — словами:
    вызывающий сам решает, откатывать ли своё. Отметка времени общая с
    троттлингом тика."""
    g = h.p.guard
    if not _APPLY_LOCK.acquire(blocking=False):
        return False, BUSY_APPLYING
    try:
        if g.unit_state().get("ActiveState") == "activating":
            return False, BUSY_ACTIVATING
        h.p.mem.set_attr("_last_reassert", time.monotonic())
        got = g.reassert()
    finally:
        _APPLY_LOCK.release()
    ok, err = got
    if not ok:
        log.warning("gateway: реассерт обвязки не удался (%s): %s", why, err)
    return got                # итог обвязки как есть: срок вызывающие узнают по его коду, а не по словам


def reassert_due(h: "Host") -> bool:
    """Прошло ли окно троттлинга с последнего реассерта."""
    return bool(time.monotonic() - h.p.mem.attr("_last_reassert") >= _REASSERT_MIN_INTERVAL)


def reassert_throttled(h: "Host", why: str) -> bool:
    """Рестарт юнита обвязки не чаще раза в 10 минут (общий троттлинг с
    tg_mark_ensure): скрипт идемпотентен, вернёт и guard, и awg_lan."""
    if not reassert_due(h):
        return False
    ok, _err = h.p.hooks.reassert_guarded(why)
    if ok:
        log.warning("gateway: обвязка перевыставлена: %s", why)
    return ok


def restart_link(h: "Host") -> tuple[bool, str]:
    """Мягкий рестарт линка: down/up интерфейса без пересборки обвязки.
    Секунды обрыва RF у всех — поэтому только с подтверждения."""
    # Вниз и вверх делает core (`iface.restart`): итог down он не проверяет —
    # интерфейс мог быть уже опущен, важно только, поднялся ли он обратно.
    return h.p.guard.link_restart(h.p.conf().link_if)


def unit_settled(h: "Host", limit: float) -> str:
    """Подождать выхода юнита обвязки из activating (до limit секунд, опрос
    раз в 5 с); вернуть итоговое ActiveState («activating» — не дождались)."""
    g = h.p.guard
    deadline = time.monotonic() + limit
    state: Any = g.unit_state().get("ActiveState", "")
    while state == "activating" and time.monotonic() < deadline:
        time.sleep(5)
        state = g.unit_state().get("ActiveState", "")
    return cast(str, state)                      # ответ фасада как есть, без приведения
