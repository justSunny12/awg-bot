"""letters.py — письма очереди событий почтальону (`Mailer.alert`): занятие, отправка, итоговая отметка.

Письмо занимается до отправки меткой жизни процесса (`Outbox.mail_claim`), итоговая отметка ставится
после отправки. Письмо не ушло — занятие остаётся за этой жизнью процесса: повтор следующим поводом
берёт его без записи, и неушедшее письмо (почта не настроена или лежит) не стоит коммитов и побудок
тактов каждую минуту. Два потока процесса на одно письмо не идут: второй отступает, пока первый шлёт.
Занятия ждущих строк прежней жизни процесса снимает первый такт писем (`unclaim_once`): письмо могло не
уйти — лучше одно повторное. Строкой журнала это сведение, а не предупреждение: по занятию не узнать, оборвала
ли остановка отправку или письмо просто не ушло (это различие стоило бы записи на каждый отказ почты).

Письмо ушло, а итоговая отметка не записалась — строка помнится этой жизнью процесса (`flush`, `send`):
следующий повод пишет только отметку, второго письма о том же не уходит.
"""
from __future__ import annotations

import logging
import secrets
import threading
from datetime import timedelta
from typing import Callable, Final

from ..clock import Clock
from . import Mailer, Row
from .outbox import CLAIM, Outbox

log = logging.getLogger("awgbot.kernel.events")

# Письмо «сразу» (`mail_now`, `mail_always`) уходит при выпуске или сбое канала — без момента события. У
# установки без интерфейса оно, не ушедшее при выпуске, повторяется тактом писем: позже этого порога от
# события оно уже не «сразу» и несёт момент события. Письмо по сроку эскалации — всегда с моментом.
LATE: Final = timedelta(seconds=90)


def event_name(kind: str, variant: str) -> str:
    return f"{kind}.{variant}" if variant else kind


class Letters:
    """Письма одной очереди процесса. `mailer` и `text` называет вход процесса (`Queue.mail_by`)."""

    def __init__(self, outbox: Outbox, clock: Clock) -> None:
        self._outbox: Final = outbox
        self._clock: Final = clock
        self.mailer: Mailer | None = None
        self.text: Callable[[Row], str] = lambda row: event_name(row.kind, row.variant)
        self._claim: Final = CLAIM + secrets.token_hex(8)     # занятие письма этой жизнью процесса
        self._unclaimed = False                               # занятия прежней жизни ещё не сняты
        self._lock: Final = threading.Lock()
        self._mailing: set[int] = set()                       # письма, которые сейчас шлёт поток этого процесса
        self._owed: set[int] = set()                          # письмо ушло, итоговая отметка не записана

    def unclaim_once(self) -> None:
        if self._unclaimed:
            return
        gone = self._outbox.unclaim_others(self._claim)
        self._unclaimed = True
        if gone:
            log.info("писем, занятых прежней жизнью процесса и не отмеченных ушедшими, — %d: повтор", gone)

    def flush(self) -> None:
        """Итоговые отметки ушедших писем, чья запись отказала, — без писем. Отказ записи — дальше вызывающему,
        строка помнится до следующего повода."""
        with self._lock:
            owed = sorted(self._owed - self._mailing)
            self._mailing.update(owed)
        try:
            for seq in owed:
                self._mark(seq)
        finally:
            with self._lock:
                self._mailing.difference_update(owed)

    def _mark(self, seq: int) -> None:
        self._outbox.mail_done(seq, self._claim, str(self._clock.moment()))
        with self._lock:
            self._owed.discard(seq)

    def send(self, seq: int, *, escalated: bool, nobot: Callable[[], bool]) -> bool:
        """Письмо по ждущему событию; `escalated` — по сроку эскалации: событие не подтверждено за срок,
        письмо уходит не сразу и несёт момент события (см. `LATE`); `nobot()` — у установки нет
        интерфейса. Ответ — ушло ли."""
        mailer = self.mailer
        if mailer is None:
            return False
        with self._lock:
            if seq in self._mailing:
                return False                              # это письмо уже шлёт другой поток процесса
            self._mailing.add(seq)
        try:
            return self._send(mailer, seq, escalated, nobot)
        finally:
            with self._lock:
                self._mailing.discard(seq)

    def _send(self, mailer: Mailer, seq: int, escalated: bool, nobot: Callable[[], bool]) -> bool:
        if seq in self._owed:
            self._mark(seq)                               # письмо уже ушло — только его отметка
            return False
        row = self._outbox.mail_claim(seq, self._claim)
        if row is None:
            return False
        absent = nobot()
        try:
            late = absent and self._clock.now() - self._clock.parse(row.at) > LATE
            queued = row.at if escalated or late else ""
            ok = bool(mailer.alert(self.text(row), queued, absent))
        except Exception as e:                            # noqa: BLE001 — почта не роняет доставку
            log.warning("письмо по событию %s не ушло: %s", event_name(row.kind, row.variant), e)
            ok = False
        if not ok:
            return False                                  # занятие остаётся за этой жизнью процесса
        with self._lock:
            self._owed.add(seq)
        self._mark(seq)
        log.info("%s → %s: письмом", event_name(row.kind, row.variant), row.to.role)
        return True


__all__ = ["LATE", "Letters", "event_name"]
