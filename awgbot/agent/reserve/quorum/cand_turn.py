"""cand_turn.py — оборот стороны кандидата: сверка машины со строкой автомата `quorum_cand`, своим взглядом и
каналами шлюзов основы; шаги машины — событиями автомату и словами шлюзам; эпоха своего голосующего; срок машины.

Строка и машина сверяются инвариантами, а не перечнем сработавших строк: машина ведёт подтверждение, а решения в
стадии подтверждения в строке нет, либо машина решила, а решения в строке нет вовсе — решение машины снимается. Сверка
идёт в начале каждого оборота и после каждого своего события; между выдачей шага машиной и отправкой его события её
нет. Событие шага не прошло — исключение уходит вызывающему, а сверка всё равно приводит машину к строке.

Слова шлюзам идут прямо по гостевому каналу, не действиями автомата: не ушло — машина повторит круг сама. Слово
«забираю» не обгоняет диск: решение и обязательства шлюзов сначала на диске, затем подъём своего голосующего, затем
слова. Эпоха в опросе — по фактам: поднятую своим «забираю» опрос не называет никогда — шлюз принял бы её фактом, и
откат по `qrel` стал бы невозможен.

Эпоха своего голосующего о её линии держится теми же сверками: не ниже известной эпохи линии; поднята, пока решение
исполняется (открытие запущено либо код введён и исход процесса впереди: слово шлюзам по коду ставит сам переход, а
своего голосующего держит сверка); назад к факту, когда решения в строке не осталось — обязательства шлюзов пишутся
и снимаются только вместе с ним. Отметка «поднимал» — память процесса.

Замка здесь нет: входы зовёт сторона под своим замком входов. Сеть — только слова гостевого канала и опрос его живости,
вне замка машины.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Callable, Final, Iterable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Ask, Confirm, Off, Rel, Take, Tie
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_facts import CandCore, off_of
from awgbot.agent.reserve.quorum.cand_machine import CandMachine
from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.reserve.quorum.cand_needs import OwnEpochs
from awgbot.agent.reserve.quorum.cand_table import KEY, TC
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from awgbot.agent.reserve.quorum.lead_turn import rid
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.session.api import GuestLink
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.words import QAsk, QTake
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")

SAYS: Final = ("T06", "T06r", "T08r")    # строки, после которых шлюзам идёт «забираю»
# коды строк журнала — первым аргументом записи
LOG_DISK: Final = "qcand_disk_failed"
LOG_TIMING: Final = "qcand_timing"


def wall_of(clock: Clock, now: float) -> Callable[[float], Moment]:
    """Момент машины (монотонные часы) — часами стены: «сейчас» минус возраст момента."""
    base = clock.now()

    def wall(at: float) -> Moment:
        return clock.moment(base - timedelta(seconds=max(0.0, now - at)))
    return wall


def _slots(d: CandData) -> tuple[int, ...]:
    """Слоты шлюзов её составов из строки — их каналы спрашивает сверка."""
    out: list[int] = []
    for form in (d.peer, d.peer_next):
        for node in form.members if form is not None else ():
            slot = slot_of(node)
            if slot and slot not in out:
                out.append(slot)
    return tuple(out)


def _line_epoch(c: CandCore) -> int:
    """Известная эпоха её линии по фактам: отметка строки, эпоха приёма и эпоха её журнала из её `st` — свой зонд
    может её не видеть, а слово `st` по линку пары доходит."""
    st = c.ses.peer_st
    said = int(st.jrn.mine.e) if st is not None and st.jrn is not None else 0
    return max(int(c.d.line_e), int(c.inn.epoch), said)


class CandTurn:
    def __init__(self, engine: Engine, kernel: Kernel, clock: Clock, mono: Callable[[], float],
                 machine: CandMachine, core: Callable[[], CandCore], eye: OwnEye, guest: GuestLink,
                 own: OwnEpochs) -> None:
        self._engine: Final = engine
        self._kernel: Final = kernel
        self._clock: Final = clock
        self._mono: Final = mono
        self._machine: Final = machine
        self._core: Final = core
        self._eye: Final = eye
        self._guest: Final = guest
        self._own: Final = own
        self._c: CandCore | None = None          # снимок последней сверки
        self._raised = False                     # своего голосующего поднимало своё «забираю»
        self._unsynced = False                   # запись строки зафиксирована, но ещё не на диске
        self._hosted: str | None = None          # последнее состояние приёма, пока он шёл
        self._digits: object | None = None       # о каких её цифрах сказано в журнале

    # ── сверка ───────────────────────────────────────────────────────────────
    def sync(self) -> CandCore:
        """Машина — по строке, своему взгляду и каналам шлюзов; затем инварианты строки и машины, эпоха своего
        голосующего, взгляд заново после возврата, строка о расхождении цифр."""
        c = self._core()
        now = self._mono()
        side = c.side if c.paired else None
        look = self._eye.look(side, hosting=c.inn.state not in ZONE_FREE, up_s=c.own.up_s)
        machine = self._machine
        asked = dict.fromkeys((*_slots(c.d), *machine.heard()))      # и слоты вне состава, чьё слово помнится
        live = frozenset(slot for slot in asked if self._guest.alive(slot))
        machine.sync(c, look.view, live, now)
        t = c.d.taking
        if machine.confirming() and (t is None or t.stage != "confirm"):
            machine.drop(now)                        # решения нет либо оно ждёт «на паузе»: подтверждать нечего
        elif machine.decided() and t is None:
            machine.drop(now)
        self._c = c
        if side is None:
            self._hosted = None
        else:
            self._epochs(c, side, look.epoch)
            self._returned(c, side)
        self._timing(c)
        return c

    def _epochs(self, c: CandCore, side: Side, epoch: int | None) -> None:
        name = probe_iface(side, "h")
        d, known = c.d, _line_epoch(c)
        # поднятая своим «забираю» эпоха, сравнявшаяся с известной, — уже факт: иначе откат ниже увёл бы под неё
        if epoch is not None and (epoch < known or (self._raised and epoch == known)):
            self._own.epoch_in(name, known)
        t = d.taking
        # исполняется: открытие запущено либо код введён — событие ввода кода приходит автомату мимо стороны
        running = t is not None and (t.stage == "opened" or (t.stage == "code" and d.code.pending))
        if t is not None and running and not self._raised:
            # процесс перезапущен посреди открытия; голосующего ещё нет — повторит следующая сверка
            self._raised = bool(self._own.raise_to(name, t.e + 1))
        if t is None and self._raised:
            self._own.rollback(name)
            self._raised = False

    def _returned(self, c: CandCore, side: Side) -> None:
        state = c.inn.state
        if state not in ZONE_FREE:
            self._hosted = state
        elif self._hosted is not None:
            if self._hosted == "releasing" or state == "relaying":
                # она забрала своих пользователей: набранное до того «не вижу» о ней сейчас ничего не говорит
                self._own.restart(probe_iface(side, "h"))
            self._hosted = None

    def _timing(self, c: CandCore) -> None:
        quo = c.quo
        if quo is None or Off("timing") not in off_of(c):
            self._digits = None
            return
        if quo.tm != self._digits:
            self._digits = quo.tm
            log.warning("%s side=%s", LOG_TIMING, c.side)

    def forget(self) -> None:
        """Пары больше нет: отметки памяти сняты."""
        self._c, self._raised, self._unsynced, self._hosted, self._digits = None, False, False, None, None

    # ── оборот ───────────────────────────────────────────────────────────────
    def turn(self, *, settle: bool = False) -> None:
        """Сверка; срок машины пришёл либо `settle` — её шаги по порядку; при `settle` затем сверка без шага."""
        self.sync()
        now = self._mono()
        at = self._machine.deadline(now)
        if settle or (at is not None and at <= now):
            for step in self._machine.steps(now):
                if isinstance(step, Ask):
                    self._ask(step)
                elif not isinstance(step, Tie):          # сроки ничьей считают правила по фактам сверки
                    self._step(step)
        if settle:
            self._step(None)

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины; машины нет либо ждать нечего — `None`."""
        now = self._mono()
        at = self._machine.deadline(now)
        return None if at is None else max(0.0, at - now)

    def _step(self, step: Confirm | Take | Rel | None) -> None:
        now = self._mono()
        body = self._machine.body(step, now, wall_of(self._clock, now))
        if body is None:
            return
        try:
            rule = rid(self._engine.send(KEY, Event(TC, body)))
            if isinstance(step, Confirm) and rule in SAYS:
                self._unsynced = True
                if self.flush():
                    self._take(step)
        finally:
            self.sync()

    def _take(self, step: Confirm) -> None:
        """Решение на диске: свой голосующий — выше эпохи решения, шлюзам шага — «забираю» под эпохой из строки."""
        d = self._data()
        t, side = d.taking, self._c.side if self._c is not None else None
        if t is None or side is None:
            return
        if self._own.raise_to(probe_iface(side, "h"), t.e + 1):
            self._raised = True
        self.say_gw(step.nodes, QTake(l=side, e=t.e, n=step.n, how="vote"))

    def _ask(self, step: Ask) -> None:
        c = self._c
        if c is None or c.side is None:
            return
        d, peer = c.d, c.d.peer
        if peer is None:
            return
        if d.taking is not None:
            e = d.taking.e
        else:
            # сверка могла откатить голосующего после своего взгляда на него: эпоха — заново
            look = self._eye.look(c.side, hosting=c.inn.state not in ZONE_FREE, up_s=c.own.up_s)
            e = look.epoch if look.epoch is not None else 0
        self.say_gw(step.nodes, QAsk(l=c.side, g=int(peer.g), e=int(e), n=step.n))

    # ── диск и слова ─────────────────────────────────────────────────────────
    def written(self) -> None:
        """Запись строки, которую ждёт слово, зафиксирована: до диска слова нет."""
        self._unsynced = True

    def flush(self) -> bool:
        """Записанное — на диск. Не вышло — слова нет, отметка остаётся: следующий повод пробует снова."""
        if not self._unsynced:
            return True
        try:
            self._kernel.to_disk()
        except Exception as e:                       # noqa: BLE001 — отказ диска оборота не роняет
            log.warning("%s err=%s", LOG_DISK, type(e).__name__)
            return False
        self._unsynced = False
        return True

    def say_gw(self, nodes: Iterable[Node], word: GwWord) -> None:
        """Слово шлюзам основы по гостевому каналу; сервер и узел без канала пропускаются молча."""
        for node in nodes:
            slot = slot_of(node)
            if slot:
                self._guest.say(slot, word)

    def _data(self) -> CandData:
        d = self._engine.row(KEY).data
        assert isinstance(d, CandData)
        return d


__all__ = ["CandTurn", "LOG_DISK", "LOG_TIMING", "SAYS", "wall_of"]
