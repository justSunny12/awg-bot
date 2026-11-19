"""lock.py — замок применения и перевыставление обвязки (перезапуск её юнита).

Документ конфигурации (транзакции env + link и аплинка) применяется тем же скриптом через тот же юнит, что и
перевыставление: вперемешку прогоны переписывали бы юнит друг другу посреди прогона. Поэтому внутри процесса
все транзакции постановки и перевыставление идут под одним замком применения; между процессами (ручной запуск,
юнит, задания службы хоста) прогоны разводит замок обвязки у службы хоста.

Перевыставление — единственный путь к перезапуску юнита обвязки: под замком применения без ожидания (идёт
применение — включение VPN-транзита минуты стоит на apt, и перезапуск юнита посреди него убил бы dpkg), юнит
уже в `activating` (запущен извне) — тоже «занято». Отметка последнего перевыставления — монотонными часами,
общая с тактом (поводом такта — не чаще `REASSERT_GAP_S`) и с применением документа; до первого
перевыставления окно открыто (на свежезагруженном шлюзе ноль монотонных часов не откладывал бы первое).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, TypeVar

from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.model import ACTIVATING, APPLYING, REASSERT_GAP_S, ReassertWhy, Reasserted
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

log = logging.getLogger("awgbot.gateway")
H = TypeVar("H")

POLL_S: Final = 5                      # опрос юнита обвязки, пока он в `activating`


def busy(why: str) -> ApiError:
    """«Ничего не тронуто»: идёт применение или юнит ещё запускается."""
    return ApiError("busy", {"why": why})


class Reasserter:
    """Замок применения, отметка перевыставления и сам перезапуск юнита обвязки."""

    def __init__(self, *, host: Host, monotonic: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._host: Final = host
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
    def unit_active(self) -> str:
        """`ActiveState` юнита обвязки; служба хоста или systemd не ответили — пусто."""
        try:
            return str(self._host.unit_state().active)
        except HostRefused:
            return ""

    def settled(self, limit: float) -> str:
        """Подождать выхода юнита обвязки из `activating` (до `limit` секунд, опрос раз в `POLL_S`); ответ —
        итоговое `ActiveState` (`activating` — не дождались)."""
        deadline = self._monotonic() + limit
        state = self.unit_active()
        while state == "activating" and self._monotonic() < deadline:
            self._sleep(POLL_S)
            state = self.unit_active()
        return state

    # ── перевыставление ─────────────────────────────────────────────────────
    def run(self) -> Reasserted:
        """Перезапуск юнита обвязки без замка (его держит вызывающий). Юнит не уложился в срок вызова и ещё
        работает — `timeout`: своё поверх не откатывать."""
        try:
            got = self._host.gw_reassert()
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
            if self.unit_active() == "activating":
                raise busy(ACTIVATING)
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


__all__ = ["POLL_S", "Reasserter", "busy", "outcome"]
