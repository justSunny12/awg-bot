"""lead_side.py — сторона лидера кворума у сервера: входы автомата `quorum_lead` и чтения.

Входы: такт `reserve.quorum` (`tick`), побудка по сроку машины лидера (`wait_s`, `due`), проба голосующего на
ответчике (`probe_in`), слово канала пары о своей линии (`word_in`). Лишение кворума наступает побудкой ровно через
`down_s`; такт — запасной путь тех же сроков. Срока строки у автомата нет. Машинная часть входов — `lead_turn`.

Два замка. Замок входов — вход целиком, вместе с переходом автомата: события автомату идут по одному. Чтения его не
берут: их зовут из чужих транзакций, и ожидание замка входов там встретилось бы с замком записи базы. У машины лидера
замок свой (`lead_machine`). Из сети и службы хоста под замком входов — только справка ответчика (`traffic.live`).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Off, Tally
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum import lead_moves
from awgbot.agent.reserve.quorum.lead_facts import Core, Reader
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_table import KEY, TN, TQ, WP
from awgbot.agent.reserve.quorum.lead_turn import LOG_REFUSED, LOG_WAIT, LeadTurn, rid
from awgbot.agent.reserve.quorum.model import LeadData, ProbeSent, QuoStep, QuoTick
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import Probe, Reply, Role, View
from awgbot.agent.wire.quorum.words import QMemOk, QState

log = logging.getLogger("awgbot.agent.reserve")

STEPS: Final[tuple[QuoStep, ...]] = ("refresh", "keys_ensure", "wanted", "keys_sync", "unfence_unpaired", "qmem",
                                     "adopted", "qstate")
WHY_MAX: Final = 8                       # причин в `st.quo.why` не больше
# коды строк журнала — первым аргументом записи
LOG_STEP: Final = "step_failed"
LOG_DISK: Final = "disk_failed"
LOG_BLIND: Final = "probe_blind"
LOG_SEES: Final = "probe_sees"


class LeadSide:
    def __init__(self, engine: Engine, kernel: Kernel, session: Session, traffic: traffic_api.Api, clock: Clock,
                 mono: Callable[[], float], reader: Reader, machine: LeadMachine) -> None:
        self._engine: Final = engine
        self._kernel: Final = kernel
        self._session: Final = session
        self._mono: Final = mono
        self._reader: Final = reader
        self._machine: Final = machine
        self._order: Final = threading.RLock()
        self._turn: Final = LeadTurn(engine, clock, mono, machine, self._core, traffic=traffic)
        self._unsynced = False                   # предложение состава зафиксировано, но ещё не на диске

    # ── входы ────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.quorum`: шаги такта по порядку, затем машина лидера."""
        with self._order:
            for step in STEPS:
                if step == "qmem" and not self._flush():
                    continue                         # предложение не на диске — слово о нём подождёт
                try:
                    rule = rid(self._engine.send(KEY, Event(TQ, QuoTick(step))))
                except Exception as e:               # noqa: BLE001 — сбой шага не отменяет сроков машины лидера
                    log.warning("quorum %s: шаг такта %s: %s", LOG_STEP, step, type(e).__name__)
                    continue
                if rule in ("T01", "T02"):
                    # предложение — на диск раньше слова `qmem` (его шлёт шаг `qmem` ниже)
                    self._unsynced = True
                    self._flush()
                    self._session.st_changed()
            self._turn.lead()

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины лидера; ждать нечего — `None`."""
        return self._turn.wait_s()

    def due(self) -> None:
        """Срок машины пришёл — её шаг и событие автомату; не пришёл — ничего."""
        with self._order:
            self._turn.due()

    def probe_in(self, p: Probe) -> Reply | None:
        """Проба голосующего (разобрана и сверена с адресом источника вызывающим); ответа нет — `None`."""
        with self._order:
            return self._turn.probe_in(p)

    def word_in(self, word: QMemOk | QState) -> bool:
        """Слово канала пары о кворуме; не о моей линии — `False`, и автомату оно не идёт."""
        with self._order:
            side = self._reader.side()
            if side is None or word.l != side:
                return False
            rule = rid(self._engine.send(KEY, Event(WP, word)))
            if rule == "T04b":
                self._unsynced = True
                self._flush()
                self._session.st_changed()
            elif rule == "T37b":
                self._session.st_changed()
            self._turn.sync()
            return True

    def probe_sent(self, sent: bool) -> str:
        """Проба своего голосующего к ответчику второй стороны ушла ли из своего сокета (`False` — и когда
        голосующего или сокета нет): событие `tick:quorum_probe`. Ответ — номер сработавшей строки: `N01` — слепота
        началась, `N03` — длится дольше предела, `N02` — пробы снова уходят; иначе пусто. Строка журнала — раз на
        эпизод: после `N03` и после `N02`, закрывшего сказанную слепоту. Отказ базы уходит вызывающему."""
        with self._order:
            told = False
            if sent:
                d = self._engine.row(KEY).data
                told = isinstance(d, LeadData) and d.blind_told
            rule = rid(self._engine.send(KEY, Event(TN, ProbeSent(sent))))
            if rule == "N03":
                log.warning("quorum %s: пробы своего зонда не уходят дольше предела", LOG_BLIND)
            elif rule == "N02" and told:
                log.info("quorum %s: пробы своего зонда снова уходят", LOG_SEES)
            return rule

    # ── чтения (замка входов не берут) ───────────────────────────────────────
    def st_part(self) -> StQuo | None:
        """Раздел `quo` своего `st`; пары нет — `None`."""
        c = self._core()
        if not c.paired or c.side is None:
            return None
        active = c.d.active
        return StQuo(l=c.side, g=int(active.g) if active is not None else 0,
                     members=tuple(active.members) if active is not None else (), active=not c.off,
                     why=tuple(o.wire() for o in c.off)[:WHY_MAX], port=c.timing.port, tm=c.timing.digits())

    def off(self) -> tuple[Off, ...]:
        return self._core().off

    def pending(self) -> bool:
        """Предложенный состав ждёт `qmem_ok`."""
        return lead_moves.pending(self._core().d)

    def proposed(self) -> MembersForm | None:
        """Предложенный состав своей линии — по нему ключи зондов и слово `qprobe`; пары или состава нет — `None`."""
        c = self._core()
        return c.d.mine if c.paired else None

    def away(self) -> bool:
        """Отъезд: своим шлюзам сказано, что пользователи у второго сервера (`LeadFacts.q2`)."""
        return self._core().q2

    def tally(self) -> Tally | None:
        return self._machine.tally(self._mono())

    def views(self) -> dict[Node, View]:
        return self._machine.views()

    def ages(self) -> dict[Node, float]:
        """Возраст последней пробы каждого голосующего, с; проб от узла не было — узла нет."""
        return self._machine.ages(self._mono())

    def role(self) -> Role | None:
        """Роль ответчика по машине лидера (`lead`, `fenced`, `follow`); машины нет — `None`."""
        return self._machine.role()

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _core(self) -> Core:
        with self._kernel.tx() as cur:
            return self._reader.core(cur)

    def _flush(self) -> bool:
        """Записанное предложение — на диск. Не вышло — шаг `qmem` пропускается до удачи: слово не обгоняет диск."""
        if not self._unsynced:
            return True
        try:
            self._kernel.to_disk()
        except Exception as e:                       # noqa: BLE001 — отказ диска такта не роняет
            log.warning("quorum %s: предложение не записано на диск: %s", LOG_DISK, type(e).__name__)
            return False
        self._unsynced = False
        return True


__all__ = ["LOG_BLIND", "LOG_DISK", "LOG_REFUSED", "LOG_SEES", "LOG_STEP", "LOG_WAIT", "LeadSide", "STEPS", "rid"]
