"""lead_machine.py — машина лидера своей линии в памяти процесса (`agent/quorum.Leader`): создание, снятие, сверка со
строкой автомата и журналом, сборка тела `tick:quorum_leader`.

Правилам таблицы машина недоступна, а таблица не знает о ней: после каждого перехода машину подстраивает сверка
(`sync`) — отъезд, ансамбли счёта, эпоха, ограждение. Машина нужна, когда пара есть, действующий состав есть, кворум
включён; иначе её нет, и счёта нет.

Признак «новая» (`fresh`) — у машины, созданной при пользователях дома: её стартовое ограждение ставит в строку
правило первым событием такта, поэтому до этого события сверка такую машину извне не снимает. У машины, созданной в
отъезде, признака нет: после возврата её снимает сверка, и срок лишения идёт от возврата.

Машина клона (`clone`) — лидер линии у второго сервера: узел лидера в ансамблях — сервер второй линии, голосуют сервер
линии и её шлюзы. Такой лидер бывает «без вооружения» (`arm`): право записи у него без голосов, и стартового
ограждения у машины нет.

Замок свой: чтения счёта и срока зовут мимо замка входов стороны. Под ним нет ни базы, ни сети.
"""
from __future__ import annotations

import threading
from typing import Final

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Ensemble, Members, ProbeVerdict, Tally
from awgbot.agent.reserve.quorum.lead_facts import Core
from awgbot.agent.reserve.quorum.model import LeadTick
from awgbot.agent.wire.quorum.nodes import Node, Side, other_side, server_node
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply, Role, View

Pair = tuple[Ensemble, Ensemble | None]          # действующий ансамбль и предложенный, пока он не вступил в силу


class LeadMachine:
    def __init__(self, *, clone: bool = False) -> None:
        self._lock: Final = threading.RLock()
        self._clone: Final = clone
        self._ld: quorum_api.Leader | None = None
        self._side: Side | None = None
        self._ens: Pair | None = None
        self._fresh = False
        self._q2 = False
        self._epoch = 0
        self._barred = False                     # последняя сверка: журнал права записи не даёт

    # ── сверка ───────────────────────────────────────────────────────────────
    def sync(self, c: Core, now: float) -> None:
        """Машина — по строке и журналу: нужна ли, отъезд, ансамбли, эпоха, ограждение."""
        with self._lock:
            d, side, active = c.d, c.side, c.d.active
            self._barred = False
            if (not c.paired or side is None or active is None or active.l != side or c.off
                    or not (c.leader or c.q2)):
                self._ld, self._side, self._ens, self._fresh, self._q2 = None, None, None, False, False
                return
            ld = self._ld
            if ld is None or self._side != side:
                # цифры — на момент создания: смена настроек машину не пересоздаёт
                ld = quorum_api.leader(side, c.jrn.epoch, c.timing)
                self._ld, self._side, self._ens = ld, side, None
                self._fresh = not c.q2
            ld.away(c.q2)
            self._q2 = c.q2
            if c.q2:
                self._fresh = False
            me = server_node(other_side(side)) if self._clone else server_node(side)
            mine = d.mine
            ens: Pair = (Members(active).ensemble(me),
                         Members(mine).ensemble(me) if mine is not None and mine.l == side and mine.g > active.g
                         else None)
            if ens != self._ens:
                ld.set_members(ens[0], ens[1], now)
                self._ens = ens
            ld.set_epoch(c.jrn.epoch)
            self._epoch = c.jrn.epoch
            if c.q2:
                return                               # в отъезде ограждения нет: ответчик только считает «да»
            if ens[0].v < 2:
                ld.unfence_now(now)                  # один голос судьбу сервера не решает
                return
            barred = (d.fenced is not None or d.adopted is not None or c.jrn.holder != "self"
                      or c.jrn.role != "holder")
            self._barred = barred
            if barred:
                if not ld.fenced():
                    ld.fence_now(now)
            elif ld.fenced() and not self._fresh:
                # право записи есть помимо правила возврата: без этого шага `fence` не было бы до своего кворума
                ld.unfence_now(now)

    def arm(self, armed: bool, now: float) -> None:
        """Вооружена ли машина (после сверки). Невооружённая при праве записи по журналу — без ограждения и без
        стартового состояния: ограждение старта её первым тактом в строку не идёт."""
        with self._lock:
            ld = self._ld
            if ld is None:
                return
            ld.arm(armed)
            if armed or self._barred:
                return
            self._fresh = False
            if ld.fenced():
                # после `arm(False)`: срок лишения у невооружённой не заводится
                ld.unfence_now(now)

    # ── событие такта ────────────────────────────────────────────────────────
    def body(self, c: Core, now: float, info: ProbeInfo | None) -> LeadTick | None:
        """Тело `tick:quorum_leader`; события нет — `None`. Дома шаг машины делается здесь, чтения — после шага."""
        with self._lock:
            ld, ens = self._ld, self._ens
            if c.q2:
                if c.out.state != "away":
                    return None                      # посреди ухода ничья закрылась бы исходом «остались»
                yes = len(ld.tally(now).yes) if ld is not None else 0
                v = ens[0].v if ld is not None and ens is not None else 0
                return LeadTick(step="hold", yes=yes, v=v, tie=False, back=False, fresh=False, fenced=False,
                                starting=False, hopeful=False)
            if ld is None or ens is None:
                return None
            v = ens[0].v
            step = ld.tick(now) if v >= 2 else "hold"
            t = ld.tally(now)
            tie = v % 2 == 0 and len(t.yes) == len(t.no) == v // 2 and not t.silent
            return LeadTick(step=step, yes=len(t.yes), v=v, tie=tie, back=False, fresh=self._fresh,
                            fenced=ld.fenced(), starting=ld.starting(), hopeful=ld.start_hopeful(now),
                            see=tuple(t.yes), no=tuple(t.no), info=info)

    def sent(self) -> None:
        """Событие такта ушло автомату: машина больше не новая."""
        with self._lock:
            self._fresh = False

    # ── чтения и входы машины ────────────────────────────────────────────────
    def has(self) -> bool:
        with self._lock:
            return self._ld is not None

    def home(self) -> bool:
        """Машина есть и пользователи дома."""
        with self._lock:
            return self._ld is not None and not self._q2

    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    def deadline(self, now: float) -> float | None:
        """Ближайший срок машины; в отъезде и при одном голосующем сроков нет."""
        with self._lock:
            if self._ld is None or self._q2 or self._ens is None or self._ens[0].v < 2:
                return None
            return self._ld.deadline(now)

    def probe_in(self, p: Probe, now: float) -> ProbeVerdict | None:
        with self._lock:
            return self._ld.probe_in(p, now) if self._ld is not None else None

    def reply_for(self, p: Probe, now: float, info: ProbeInfo | None) -> Reply | None:
        with self._lock:
            return self._ld.reply_for(p, now, info) if self._ld is not None else None

    def tally(self, now: float) -> Tally | None:
        with self._lock:
            return self._ld.tally(now) if self._ld is not None else None

    def views(self) -> dict[Node, View]:
        with self._lock:
            return dict(self._ld.views()) if self._ld is not None else {}

    def ages(self, now: float) -> dict[Node, float]:
        with self._lock:
            return dict(self._ld.ages(now)) if self._ld is not None else {}

    def role(self) -> Role | None:
        """Роль ответчика: `lead`, `fenced` (ограждение машины), `follow` (отъезд); машины нет — `None`."""
        with self._lock:
            return self._ld.role() if self._ld is not None else None


__all__ = ["LeadMachine"]
