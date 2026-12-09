"""lock.py — замок применения и перевыставление обвязки (перезапуск её юнита).

Документ конфигурации (транзакции env + link и аплинка) применяется тем же скриптом через тот же юнит, что и
перевыставление: вперемешку прогоны переписывали бы юнит друг другу посреди прогона. Поэтому внутри процесса
все транзакции постановки и перевыставление идут под одним замком применения; между процессами (ручной запуск,
юнит, задания службы хоста) прогоны разводит замок обвязки у службы хоста.

Перевыставление — единственный путь к перезапуску юнита обвязки: под замком применения без ожидания (идёт
применение — включение VPN-транзита минуты стоит на apt, и перезапуск юнита посреди него убил бы dpkg), обвязка
запускается (запущена извне: прогон идёт или запуск ждёт очереди systemd) — тоже «занято». Отметка последнего
перевыставления — монотонными часами, общая с тактом (поводом такта — не чаще `REASSERT_GAP_S`) и с применением
документа; до первого перевыставления окно открыто (на свежезагруженном шлюзе ноль монотонных часов не откладывал бы первое).

Состояние юнита обвязки переводится в слово модуля здесь одним правилом (`unit_state`) — для замка, ожидания
транзакций, обхода и первого такта монитора: «запускается» — и `activating`, и `inactive` / `failed` с заданием
systemd. После загрузки запуск обвязки стоит в очереди за подъёмом аплинка, юнит при этом `inactive`; перевыставление
поверх такого запуска или замер до него судили бы о шлюзе, которого ещё нет.

Состояние юнита читается вызовом службы хоста — отдельного процесса с отказами «занято», сроком вызова и своим
перезапуском. «Не узнать» (`unknown`) — не «юнит закончил»: ожидание транзакции опрашивает дальше до срока, итог
«не узнать» после срока — как «запускается» (своё не откатывать), перевыставление при непрочитанном юните — «занято»
(`HOLD`) своим кодом `unit_unread`, не «запускается». Иначе один отказ опроса посреди apt — перезапуск юнита поверх
идущего прогона.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, TypeVar

from awgbot.agent.gw.host._host import Rig
from awgbot.agent.gw.host.model import (ACTIVATING, APPLYING, REASSERT_GAP_S, UNIT_UNREAD, ReassertWhy, Reasserted,
                                        UnitState)
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState as CoreUnit
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

log = logging.getLogger("awgbot.gateway")
H = TypeVar("H")

POLL_S: Final = 5                      # опрос юнита обвязки, пока обвязка запускается (`activating`)
_ACTIVE: Final[dict[str, UnitState]] = {"active": "active", "reloading": "active", "activating": "activating",
                                        "inactive": "inactive", "deactivating": "inactive", "failed": "failed"}
# юнит запускается или его не узнать — перезапуск не идёт, ожидание не кончается
HOLD: Final[frozenset[UnitState]] = frozenset({"activating", "unknown"})


def unit_state(got: CoreUnit | None) -> UnitState:
    """Слово модуля о юните обвязки: `None` — не узнать; остановленный юнит с заданием systemd — «запускается»
    (задание у работающего юнита — перезапуск или остановка — ничего не меняет)."""
    if got is None:
        return "unknown"
    word = _ACTIVE.get(str(got.active), "unknown")
    return "activating" if word in ("inactive", "failed") and got.job else word


def busy(why: str) -> ApiError:
    """«Ничего не тронуто»: идёт применение или юнит ещё запускается."""
    return ApiError("busy", {"why": why})


def held(state: UnitState) -> ApiError:
    """«Ничего не тронуто» при юните в `HOLD` — своим кодом на каждое слово: непрочитанный юнит — не «запускается»
    (не узнать ≠ запущено)."""
    return busy(UNIT_UNREAD if state == "unknown" else ACTIVATING)


class Reasserter:
    """Замок применения, отметка перевыставления и сам перезапуск юнита обвязки."""

    def __init__(self, *, rig: Rig, monotonic: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._rig: Final = rig
        self._monotonic: Final = monotonic
        self._sleep: Final = sleep
        self.lock: Final = threading.Lock()       # замок применения процесса
        self._last: float | None = None

    # ── отметка ─────────────────────────────────────────────────────────────
    def mark(self) -> None:
        """Перевыставление начато (своё или транзакцией документа): окно троттлинга — с этого момента."""
        self._last = self._monotonic()

    def due(self) -> bool:
        """Прошло ли окно с последнего перевыставления."""
        return self._last is None or self._monotonic() - self._last >= REASSERT_GAP_S

    # ── юнит обвязки ────────────────────────────────────────────────────────
    def unit(self) -> CoreUnit | None:
        """Юнит обвязки со слов systemd — одно чтение; служба хоста или systemd не ответили — `None`."""
        try:
            got = self._rig.unit_state()
        except HostRefused:
            return None
        return got if (got.active or got.file_state or got.result) else None

    def unit_active(self) -> UnitState:
        """Юнит обвязки сейчас словом модуля (`unit_state`); не узнать — `unknown`."""
        return unit_state(self.unit())

    def settled(self, limit: float) -> UnitState:
        """Подождать, пока обвязка запускается (до `limit` секунд, опрос раз в `POLL_S`); «не узнать» ожидание не
        кончает — опрос идёт до срока. Ответ — итоговое состояние юнита (`activating` или `unknown` — не дождались;
        вызывающий судит о них одинаково, `HOLD`)."""
        deadline = self._monotonic() + limit
        state = self.unit_active()
        while state in HOLD and self._monotonic() < deadline:
            self._sleep(POLL_S)
            state = self.unit_active()
        return state

    # ── перевыставление ─────────────────────────────────────────────────────
    def run(self) -> Reasserted:
        """Перезапуск юнита обвязки без замка (его держит вызывающий). Юнит не уложился в срок вызова и ещё
        работает — `timeout`: своё поверх не откатывать."""
        try:
            got = self._rig.gw_reassert()
        except HostRefused as e:
            r = e.refusal
            if r.code == "timeout":
                return Reasserted("timeout", detail=r.detail)
            return Reasserted("failed", why=(r.why or r.code)[:32], detail=r.detail)
        return outcome(got)

    def reassert(self, why: ReassertWhy, throttled: bool = False) -> Reasserted:
        if throttled and not self.due():
            return Reasserted("throttled")
        if not self.lock.acquire(blocking=False):
            raise busy(APPLYING)
        try:
            state = self.unit_active()
            if state in HOLD:                          # не прочитан — тоже не перезапускать: поверх идущего прогона
                raise held(state)
            self.mark()
            got = self.run()
        finally:
            self.lock.release()
        if got.state in ("failed", "timeout"):
            log.warning("gateway: реассерт обвязки не удался (%s): %s %s %s", why, got.state, got.why, got.detail)
        elif got.state == "done" and throttled:
            log.warning("gateway: обвязка перевыставлена: %s", why)
        return got


def outcome(got: Ran[H]) -> Reasserted:
    """Исход скрипта обвязки → итог перевыставления: код причины — из `Ran.why`, текст системы — отдельно."""
    if got.end == "ok":
        return Reasserted("done")
    if got.end == "timeout":
        return Reasserted("timeout", detail=sys_text(got.text) if got.text else "")
    return Reasserted("failed", why=str(got.why or "unknown")[:32], detail=sys_text(got.text) if got.text else "")


__all__ = ["HOLD", "POLL_S", "Reasserter", "busy", "held", "outcome", "unit_state"]
