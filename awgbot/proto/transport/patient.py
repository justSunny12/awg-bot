"""patient.py — вызывающая сторона, которая пережидает отсутствие соседа.

Сосед перезапускается (обновление, сбой) за секунды, и вызов, пришедший в
это окно, не должен падать: пока соседа нет меньше `LOCAL_RIDE`, вызов ждёт
следующей пробы — в пределах своего срока. Пробы идут с растущим отступом,
от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST`: сокет не долбят. Когда соседа
нет дольше — вызовы отказывают сразу (`unavailable`, `why: absent`), а пробу
делает один вызов на отступ; первый удачный возвращает обычную работу.

Пока чужая проба в пути, вызов ждёт её исхода, а не судит по следующей: сосед
мог уже вернуться, и отказ был бы ложным. Ждёт не дольше `LOCAL_RETRY_FIRST`:
сосед, которого нет, отказывает сразу, а проба может оказаться долгой работой,
— тогда пробу делает сам.

Повторяется только то, что сосед заведомо не исполнял: отказ соединения
(`why: connect`) и запрос, не ушедший в оборванное соединение
(`why: unsent`). Простоявшее соединение после перезапуска соседа — частый
случай, поэтому первый `unsent` захода повторяется сразу, без ожидания и новой
очереди: проба остаётся за тем же вызовом.

К одному соседу бывает несколько вызывающих сторон (свои пулы соединений), и
у каждой своя отметка отсутствия и свой отступ проб: сторона, которая пропажи
сама не видела, идёт к соседу сразу, а не ждёт чужого отступа. Возврат же общий
(`Answers`): ответ соседа любой стороне снимает отметку у всех — иначе другая
сторона отказывает `absent` без пробы, пока не выйдет её отступ.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError, clip
from awgbot.proto.transport.base import Caller, Result

_NOT_RUN: Final = frozenset({"connect", "unsent"})              # сосед запрос не исполнял
_UNKNOWN: Final = frozenset({"unavailable", "timeout"})          # по такому отказу не видно, есть ли сосед


class Answers:
    """Счёт ответов одного соседа — общий для всех `Patient` к нему. Сторона запоминает счёт, когда отметила
    пропажу; вырос — сосед с тех пор кому-то ответил, и её отметка устарела. Ответ другой стороне, пришедший по
    соединению с уже уходящим соседом, снимет свежую отметку зря — цена этого одна лишняя проба. Замков сторон
    счёт не берёт: порядок всегда «сторона → счёт»."""

    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._count = 0

    def add(self) -> None:
        with self._lock:
            self._count += 1

    @property
    def count(self) -> int:
        return self._count                                       # чтение одного слова — без замка


class _Probe:
    """Проба соседа, которую делает один вызов; `at` — когда начата."""

    def __init__(self, at: float) -> None:
        self.at: Final = at


class Patient:
    def __init__(self, inner: Caller, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, answers: Answers | None = None) -> None:
        """`answers` — счёт ответов, общий с другими сторонами к тому же соседу; не назван — свой."""
        self._inner: Final = inner
        self._clock: Final = clock
        self._sleep: Final = sleep
        self._answers: Final = answers if answers is not None else Answers()
        self._cond: Final = threading.Condition(threading.Lock())
        self._down: float | None = None                          # с какого момента соседа нет
        self._next = 0.0                                         # раньше этого следующую пробу не делают
        self._seen = 0                                           # счёт ответов соседа, когда отмечена пропажа
        self._probe: _Probe | None = None                        # проба в пути; исход будит ждущих

    @property
    def via(self) -> str:
        return self._inner.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        limit = timeouts.call_ms(dl) / 1000
        began = self._clock()
        while True:
            probe = self._turn(method, began, limit)
            try:
                out = self._ask(method, params, began + limit, actor, idem, fds)
            finally:
                self._over(probe)
            if out is not None:
                return out

    def _ask(self, method: str, params: Mapping[str, Any] | None, until: float, actor: str | None, idem: str | None,
             fds: Sequence[int]) -> Result | None:
        """Один заход к соседу; `None` — запроса он не исполнял, его нет."""
        for again in (True, False):
            left = max(0.001, until - self._clock())             # срок — на вызов целиком, вместе с ожиданием
            try:
                out = self._inner.call(method, params, actor=actor, idem=idem, dl=int(left * 1000) or 1, fds=fds)
            except RemoteError as e:
                why = e.data.get("why") if e.name == "unavailable" else None
                if why == "unsent" and again:
                    continue                                     # простоявшее соединение: новое скажет правду
                if why in _NOT_RUN:
                    break
                if e.name not in _UNKNOWN and not (e.name == "busy" and e.data.get("why") == "pool"):
                    self._met()                                  # сосед ответил отказом — он на месте
                raise                                            # `busy{pool}` — свой: заняты наши же соединения
            self._met()
            return out
        self._missed()
        return None

    def _turn(self, method: str, began: float, limit: float) -> _Probe | None:
        """Дождаться своей очереди на пробу — или отказать, если ждать незачем. Ответ — проба, которую делает этот
        вызов (`_over` по её исходу); `None` — сосед на месте, пробы нет."""
        while True:
            with self._cond:
                if self._down is not None and self._answers.count != self._seen:
                    self._down, self._next = None, 0.0           # сосед с тех пор ответил другой стороне
                if self._down is None:
                    return None
                now = self._clock()
                own = began + limit - now
                turn = self._next - now
                riding = now - self._down <= timeouts.LOCAL_RIDE
                if self._probe is not None and riding and own > 0:
                    turn = self._probe.at + timeouts.LOCAL_RETRY_FIRST - now
                    if turn > 0:
                        self._cond.wait(min(turn, own))          # исход чужой пробы скажет, есть ли сосед
                        continue
                if turn <= 0:
                    self._next = now + self._step(now)           # пробу делает этот вызов, остальные ждут её исхода
                    self._probe = _Probe(now)
                    return self._probe
                worth = now + turn - self._down <= timeouts.LOCAL_RIDE and turn < own
            if not worth:
                raise RemoteError("unavailable", {"op": clip(method), "why": "absent"}, via=self._inner.via)
            self._sleep(turn)

    def _over(self, probe: _Probe | None) -> None:
        """Проба кончилась — чем бы ни кончилась: ждавшие её исхода судят заново."""
        if probe is None:
            return
        with self._cond:
            if self._probe is probe:                             # не свою не снять: её уже делает другой вызов
                self._probe = None
            self._cond.notify_all()

    def _step(self, now: float) -> float:
        assert self._down is not None
        return min(timeouts.LOCAL_RETRY_LAST, max(timeouts.LOCAL_RETRY_FIRST, now - self._down))

    def _missed(self) -> None:
        with self._cond:
            now = self._clock()
            if self._down is None:
                self._down = now
                self._seen = self._answers.count
            self._next = max(self._next, now + self._step(now))

    def _met(self) -> None:
        with self._cond:
            self._down = None
            self._next = 0.0
            # под замком стороны: её же поток, только что отметивший пропажу, не запомнит счёт до этого ответа;
            # до возврата вызова — его побудки уже видят снятое
            self._answers.add()
