"""qback_turn.py — оборот стороны кандидата своей линии в отъезде: сверка машины со строкой автомата `quorum_back`,
своим словом о линии, своим взглядом на клон и каналами своих шлюзов; шаги машины — событиями автомату и словами
шлюзам; эпоха своего голосующего о клоне; срок машины.

Строка и машина сверяются инвариантами, а не перечнем сработавших строк: машина ведёт подтверждение, а решения в
стадии подтверждения в строке нет, либо машина решила, а решения в строке нет вовсе — решение машины снимается. Сверка
идёт в начале каждого оборота и после каждого своего события. Событие шага не прошло — исключение уходит вызывающему,
а сверка всё равно приводит машину к строке.

Слова опроса и «забираю» идут своим шлюзам прямо по каналу конфигурации, не действиями автомата: очередь действий у
строки одна, а круг опроса машина повторяет сама. Слово «забираю» не обгоняет диск: решение и обязательства шлюзов
сначала на диске, затем подъём своего голосующего, затем слова. Эпоха в опросе — по фактам: поднятую своим «забираю»
опрос не называет никогда — шлюз принял бы её фактом, и откат по `qrel` стал бы невозможен.

Известная эпоха своей линии — эпоха своего журнала. Решение исполняется, пока событие возврату ушло: после перезапуска
свой голосующий поднимается снова. Ничья о клоне — строка журнала на каждое её объявление машиной (она объявляет
ничью раз на эпизод); автомату ничья не идёт.

Замка здесь нет: входы зовёт сторона под своим замком входов. Швы (своё слово о линии, канал своих шлюзов, свой
голосующий) зовутся вне замка машины и вне транзакции.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Iterable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Ask, Confirm, Rel, Take, Tie
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_epoch import DiskFirst, OwnEpoch
from awgbot.agent.reserve.quorum.cand_hold import wall_of
from awgbot.agent.reserve.quorum.cand_needs import OwnEpochs, OwnSeenRead
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.qback_facts import QBackCore
from awgbot.agent.reserve.quorum.qback_machine import QBackMachine
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.reserve.quorum.qback_needs import LineSaid, OwnGw
from awgbot.agent.reserve.quorum.qback_table import KEY, TB
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import QAsk, QTake

log = logging.getLogger("awgbot.agent.reserve")

SAYS: Final = (f"{KEY}.B06", f"{KEY}.B06r")      # строки, после которых шлюзам идёт «забираю»
# коды строк журнала — первым аргументом записи
LOG_DISK: Final = "qback_disk_failed"
LOG_TIE: Final = "qback_tie"


def _slots(said: StQuo | None, proposed: MembersForm | None) -> tuple[int, ...]:
    """Слоты шлюзов названных составов — их каналы спрашивает сверка."""
    out: list[int] = []
    for members in (said.members if said is not None else (), proposed.members if proposed is not None else ()):
        for node in members:
            slot = slot_of(node)
            if slot and slot not in out:
                out.append(slot)
    return tuple(out)


class QBackTurn:
    def __init__(self, engine: Engine, kernel: Kernel, clock: Clock, mono: Callable[[], float],
                 machine: QBackMachine, core: Callable[[], QBackCore], line: LineSaid, gw: OwnGw,
                 own_seen: OwnSeenRead, own: OwnEpochs) -> None:
        self._engine: Final = engine
        self._clock: Final = clock
        self._mono: Final = mono
        self._machine: Final = machine
        self._core: Final = core
        self._line: Final = line
        self._gw: Final = gw
        self._own_seen: Final = own_seen
        self._epoch: Final = OwnEpoch(own)
        self._disk: Final = DiskFirst(kernel, LOG_DISK)
        self._c: QBackCore | None = None         # снимок последней сверки
        self._said: StQuo | None = None          # своё слово о линии на ту же сверку

    # ── сверка ───────────────────────────────────────────────────────────────
    def sync(self) -> QBackCore:
        """Машина — по строке, своему слову о линии, своему взгляду на клон и каналам своих шлюзов; затем инварианты
        строки и машины и эпоха своего голосующего."""
        c = self._core()
        now = self._mono()
        side = c.side if c.paired else None
        said, proposed, away = self._line.st_part(), self._line.proposed(), self._line.away()
        seen = self._own_seen(probe_iface(side, "r")) if side is not None else None
        view: View = seen.view if seen is not None else "new"
        machine = self._machine
        asked = dict.fromkeys((*_slots(said, proposed), *machine.heard()))      # и слоты вне состава с помнимым словом
        live = frozenset(slot for slot in asked if self._gw.alive(slot))
        machine.sync(c, said, proposed, away, view, live, now)
        t = c.d.taking
        if machine.confirming() and (t is None or t.stage != "confirm"):
            machine.drop(now)                        # решения нет либо возврат уже идёт: подтверждать нечего
        elif machine.decided() and t is None:
            machine.drop(now)
        self._c, self._said = c, said
        if side is not None:
            # исполняется: событие возврату ушло — закрывает решение только исход возврата
            self._epoch.settle(probe_iface(side, "r"), int(seen.epoch) if seen is not None else None, c.jrn_e,
                               t.e if t is not None else None, t is not None and t.stage == "opened")
        return c

    def forget(self) -> None:
        """Пары больше нет: отметки памяти сняты."""
        self._c, self._said = None, None
        self._epoch.forget()
        self._disk.forget()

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
                elif isinstance(step, Tie):
                    if not step.over:                # отбой ничьей в журнал не идёт
                        log.warning("%s", LOG_TIE)
                else:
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
            rule = self._engine.send(KEY, Event(TB, body))
            if isinstance(step, Confirm) and rule in SAYS:
                self._disk.written()
                if self._disk.flush():
                    self._take(step)
        finally:
            self.sync()

    def _take(self, step: Confirm) -> None:
        """Решение на диске: свой голосующий — выше эпохи решения, шлюзам шага — «забираю» под эпохой из строки."""
        d = self._engine.row(KEY).data
        assert isinstance(d, QBackData)
        t, side = d.taking, self._c.side if self._c is not None else None
        if t is None or side is None:
            return
        self._epoch.lift(probe_iface(side, "r"), t.e)
        self._say(step.nodes, QTake(l=side, e=t.e, n=step.n, how="vote"))

    def _ask(self, step: Ask) -> None:
        c, said = self._c, self._said
        if c is None or c.side is None or said is None:
            return
        t = c.d.taking
        if t is not None:
            e = t.e
        else:
            # сверка могла откатить голосующего после своего взгляда на него: эпоха — заново
            seen = self._own_seen(probe_iface(c.side, "r"))
            e = seen.epoch if seen is not None else 0
        self._say(step.nodes, QAsk(l=c.side, g=int(said.g), e=int(e), n=step.n))

    def _say(self, nodes: Iterable[Node], word: GwWord) -> None:
        """Слово своим шлюзам по каналу конфигурации; сервер и узел без слота пропускаются молча."""
        for node in nodes:
            slot = slot_of(node)
            if slot:
                self._gw.say(slot, word)


__all__ = ["LOG_DISK", "LOG_TIE", "QBackTurn", "SAYS"]
