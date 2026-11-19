"""ends.py — конец локального канала над швом транспорта: отправка слова, приём и исполнение слов второй стороны.

Отправка — под замком конца: слово уходит строкой целиком, слова разных потоков не перемешиваются и идут в порядке
вызовов. Запись не прошла (канал закрыт, срок записи транспорта) — конец закрывается и зовущему `ConnectionError`:
недописанное не должно дойти позже вперемешку со словами новой сессии. Приём — только из `pump`/`run` (один поток).

Чего конец не исполняет — строка журнала без содержимого слова, сессия цела: не слово (`forms.Garbled`), операция не
из протокола своей стороны (в том числе операция другой стороны), аргументы не по подписи, слово журнала не из
перечня своей стороны. Сбой исполнителя стороны — строка журнала; закрывает сессию только конец бота резерва
(`close_on_fault`): гость переподключится и скажет `hello` заново.
"""
from __future__ import annotations

import logging
import threading
from typing import Final, Generic, Mapping, TypeVar

from awgbot.agent.reserve.guest.ctl import forms
from awgbot.agent.reserve.session.api import Conn

log = logging.getLogger("awgbot.agent.reserve.guest.ctl")

P = TypeVar("P")
POLL_S: Final = 1.0                       # шаг ожидания слова в `run`: остановка видна не позже


class Wire:
    """Отправка слов второй стороне: одна строка — одно слово; закрыт — `ConnectionError`."""

    def __init__(self, conn: Conn, who: str) -> None:
        self._conn: Final = conn
        self._who: Final = who
        self._lock: Final = threading.Lock()
        self.closed = False

    def say(self, op: str, args: Mapping[str, object]) -> None:
        line = forms.pack(op, args)
        with self._lock:
            if self.closed:
                raise ConnectionError("closed")
            try:
                self._conn.send(line)
            except OSError as e:
                self._close_locked()
                log.info("%s: «%s» не ушло (%s) — сессия закрыта", self._who, op, type(e).__name__)
                raise ConnectionError("send") from None

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._conn.close()
        except OSError:
            pass


class End(Generic[P]):
    """Конец канала: `peer` — прокси второй стороны (каждый вызов — одно слово), `pump` — исполнить пришедшее и
    вернуться, `run(stop)` — то же долгой задачей до остановки или закрытия канала (соединение закрывается на
    выходе)."""

    def __init__(self, *, wire: Wire, conn: Conn, peer: P, side: object, ops: Mapping[str, forms.Op],
                 other: frozenset[str], jrn: frozenset[str], close_on_fault: bool, who: str) -> None:
        self.peer: P = peer
        self._wire: Final = wire
        self._conn: Final = conn
        self._side: Final = side
        self._ops: Final = ops
        self._other: Final = other
        self._jrn: Final = jrn
        self._close_on_fault: Final = close_on_fault
        self._who: Final = who

    @property
    def closed(self) -> bool:
        return self._wire.closed

    def say(self, op: str, args: Mapping[str, object]) -> None:
        """Слово второй стороне как есть (форму сверяет вызывающий); нет связи — `ConnectionError`."""
        self._wire.say(op, args)

    def close(self) -> None:
        self._wire.close()

    def pump(self) -> None:
        while not self._wire.closed:
            if not self._one(0.0):
                return

    def run(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set() and not self._wire.closed:
                self._one(POLL_S)
        finally:
            self._wire.close()

    def _one(self, timeout: float) -> bool:
        """Принять и исполнить одно слово; `False` — слов пока нет или канал закрыт."""
        try:
            line = self._conn.recv(timeout)
        except TimeoutError:
            return False
        except ValueError:
            log.warning("%s: строка длиннее предела — сессия закрыта", self._who)
            self._wire.close()
            return False
        except OSError as e:
            log.info("%s: канал закрыт (%s)", self._who, type(e).__name__)
            self._wire.close()
            return False
        if line is None:
            log.info("%s: вторая сторона закрыла канал", self._who)
            self._wire.close()
            return False
        self._handle(line)
        return True

    def _handle(self, line: bytes) -> None:
        try:
            op, raw = forms.unpack(line)
        except forms.Garbled as e:
            log.warning("%s: слово не по форме (%s, %d байт) — не исполнено", self._who, e, len(line))
            return
        spec = self._ops.get(op)
        if spec is None:
            if op in self._other:
                log.warning("%s: операция «%s» — другой стороны, не исполнена", self._who, op)
            else:
                log.warning("%s: незнакомая операция (%d знаков) — не исполнена", self._who, len(op))
            return
        args = forms.bind(spec, raw)
        if args is None:
            log.warning("%s: аргументы «%s» не по подписи — не исполнено", self._who, op)
            return
        if op == "jrn":
            kind = str(getattr(type(args["word"]), "KIND", ""))
            if kind not in self._jrn:
                log.warning("%s: слово журнала «%s» — не этой стороне, не исполнено", self._who, kind[:16])
                return
        try:
            getattr(self._side, op)(**args)
        except Exception as e:                            # noqa: BLE001 — исполнитель стороны: причина в журнал
            if self._close_on_fault:
                log.warning("%s: исполнитель «%s» упал (%s) — сессия закрыта", self._who, op, type(e).__name__)
                self._wire.close()
            else:
                log.warning("%s: исполнитель «%s» упал (%s)", self._who, op, type(e).__name__)


__all__ = ["End", "POLL_S", "Wire"]
