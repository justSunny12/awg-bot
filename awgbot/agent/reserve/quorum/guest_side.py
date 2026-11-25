"""guest_side.py — сторона лидера кворума у гостевого экземпляра: входы автомата `quorum_lead` в базе гостя и чтения.

Входы: слово хозяина о составе (`members_in`), такт (`tick`), побудка по сроку машины лидера (`wait_s`, `due`), проба
голосующего на ответчике (`probe_in`). Шагов такта `tick:quorum` гость не шлёт: состава в строке у него нет, и правило
снятия ограждения по нулевому составу сняло бы его. Состав — память процесса (`guest_facts.GuestReader`).

Гость, держащий эпоху по решению о переезде, до первого большинства «да» под ней — «без вооружения»: после каждой
сверки машине сказано, вооружена ли она. Проба с эпохой больше моей сначала идёт автомату `guest` этой базы: не узнав
его ответа, эпоху не принимать.

Два замка, как у стороны сервера: замок входов — вход целиком вместе с переходом автомата; чтения его не берут.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, Literal, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.guest.ctl.api import HostSide
from awgbot.agent.reserve.guest.inside.model import EpochSeen
from awgbot.agent.reserve.quorum import lead_fence
from awgbot.agent.reserve.quorum.guest_facts import GENERATION, GuestReader, GuestSet
from awgbot.agent.reserve.quorum.lead_facts import Core
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_table import KEY, WB
from awgbot.agent.reserve.quorum.lead_turn import TOLD_MAX, LeadTurn
from awgbot.agent.reserve.quorum.model import GuestMembers, LeadData
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.nodes import Node, Side, other_side
from awgbot.agent.wire.quorum.probe import Probe, Reply
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import DEFAULT_PORT

log = logging.getLogger("awgbot.agent.reserve")

WG: Final = "word:quorum_guest"
GUEST: Final = "guest"
MEMBERS_MAX: Final = 64                  # узлов в составе от хозяина не больше
NO_MEMBERS: Final = GuestMembers(None, (), None, 0)
# коды строк журнала — первым аргументом записи
LOG_SET: Final = "guest_set"
LOG_SET_NONE: Final = "guest_set_none"
LOG_WORD: Final = "guest_word_failed"
LOG_LEAD: Final = "guest_lead_failed"
LOG_YIELD: Final = "guest_yield_failed"


def _shape(l: Side | None, members: Sequence[Node], timing: TimingDigits | None,
           port: int) -> tuple[GuestSet, GuestMembers] | None:
    """Слово хозяина — памяти и телу события; состав не годен — `None`. Узел лидера (сервер второй линии) обязан
    быть в составе: без него ансамбль голосующих не собрать."""
    try:
        ms = tuple(str(m) for m in members)[:MEMBERS_MAX]
        if l is None or l not in ("a", "b") or not ms or other_side(l) not in ms:
            return None
        whole = isinstance(port, int) and not isinstance(port, bool)
        p = port if whole and 1 <= port <= 65535 else DEFAULT_PORT
        return GuestSet(l, ms, Timing.of(timing, p)), GuestMembers(l, ms, timing, p)
    except Exception:                            # noqa: BLE001 — слово не по форме — как слово без состава
        return None


class GuestSide:
    def __init__(self, engine: Engine, ctl: HostSide, clock: Clock, mono: Callable[[], float], reader: GuestReader,
                 machine: LeadMachine, *, traffic: traffic_api.Api | None = None) -> None:
        self._engine: Final = engine
        self._ctl: Final = ctl                   # счёт голосов хозяину
        self._reader: Final = reader
        self._machine: Final = machine
        self._order: Final = threading.RLock()
        self._turn: Final = LeadTurn(engine, clock, mono, machine, reader.core, traffic=traffic, guest=True,
                                     synced=self._arm, asked=self._ask)
        self._none_told = False                  # «слово без состава» сказано — до годного состава
        self._word_bad = False                   # событие о составе не прошло — до удачи
        self._lead_bad = False                   # машинная часть такта не прошла — до удачи
        self._yield_bad: set[int] = set()        # эпохи проб, о которых автомат гостя не ответил

    # ── входы ────────────────────────────────────────────────────────────────
    def members_in(self, l: Side | None, members: Sequence[Node], timing: TimingDigits | None, port: int) -> None:
        """Слово хозяина о составе линии основы: память, событие `word:quorum_guest`, сверка машины."""
        with self._order:
            shaped = _shape(l, members, timing, port)
            had = self._reader.got() is not None
            if shaped is None:
                self._reader.put(None)
                body = NO_MEMBERS
                if not self._none_told:
                    self._none_told = True
                    log.warning("quorum %s: в слове хозяина годного состава нет — жду состав", LOG_SET_NONE)
            else:
                got, body = shaped
                self._reader.put(got)
                self._none_told = False
                if not had:
                    log.info("quorum %s: состав линии от хозяина принят", LOG_SET)
            self._say(body)                          # не прошло — память остаётся, событие повторит такт
            try:
                self._turn.sync()
            except Exception as e:                   # noqa: BLE001 — машину подстроит ближайший такт
                log.warning("quorum %s: сверка машины после слова хозяина: %s", LOG_WORD, type(e).__name__)

    def tick(self) -> None:
        """Такт: недошедшее событие о составе, затем машина лидера (запасной путь её сроков)."""
        with self._order:
            try:
                body = self._held()
            except Exception as e:                   # noqa: BLE001 — сбой повтора не отменяет сроков машины лидера
                self._word_failed(e)
            else:
                if body is not None:
                    self._say(body)
            try:
                self._turn.lead()
            except Exception as e:                   # noqa: BLE001 — следующий такт повторит
                if not self._lead_bad:
                    self._lead_bad = True
                    log.warning("quorum %s: такт машины лидера: %s", LOG_LEAD, type(e).__name__)
            else:
                self._lead_bad = False

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины лидера; ждать нечего — `None`."""
        return self._turn.wait_s()

    def due(self) -> None:
        """Срок машины пришёл — её шаг и событие автомату; не пришёл — ничего."""
        with self._order:
            self._turn.due()

    def probe_in(self, p: Probe) -> Reply | None:
        """Проба голосующего о клоне; ответа нет — `None`."""
        with self._order:
            return self._turn.probe_in(p)

    # ── чтения (замка входов не берут) ───────────────────────────────────────
    def phase(self) -> Literal["", "waiting", "voting"]:
        """Состав есть — голосование идёт, иначе гость ждёт состав."""
        return "voting" if self._reader.got() is not None else "waiting"

    def st_part(self) -> StQuo | None:
        """Раздел `quo` линии основы по памяти состава; состава нет — `None`."""
        got = self._reader.got()
        if got is None:
            return None
        return StQuo(l=got.l, g=GENERATION, members=got.members, active=True, why=(), port=got.timing.port,
                     tm=got.timing.digits())

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _arm(self, c: Core, now: float) -> None:
        """После каждой сверки: машина вооружена, пока гость не держит эпоху по решению без большинства под ней."""
        x = self._reader.facts()
        self._machine.arm(not lead_fence.unarmed(x, c.d), now)

    def _ask(self, p: Probe) -> bool:
        """Эпоха пробы больше моей — сначала автомату гостя (перенос хвоста, уступка — его дело)."""
        try:
            self._engine.send(GUEST, Event(WB, EpochSeen(e=p.e, who=p.n)))
        except Exception as e:                       # noqa: BLE001 — проба получит ответ под прежней эпохой
            if p.e not in self._yield_bad:
                if len(self._yield_bad) >= TOLD_MAX:
                    self._yield_bad.clear()
                self._yield_bad.add(p.e)
                log.warning("quorum %s: автомат гостя об эпохе пробы %d не ответил: %s", LOG_YIELD, int(p.e),
                            type(e).__name__)
            return False
        return True

    def _held(self) -> GuestMembers | None:
        """Тело повтора: состав в памяти есть, а строка всё ещё ждёт его."""
        got = self._reader.got()
        if got is None:
            return None
        d = self._engine.row(KEY).data
        if not isinstance(d, LeadData) or d.fenced is None or not d.fenced.hold:
            return None
        return GuestMembers(got.l, got.members, got.timing.digits(), got.timing.port)

    def _say(self, body: GuestMembers) -> None:
        try:
            self._engine.send(KEY, Event(WG, body))
        except Exception as e:                       # noqa: BLE001 — слово хозяина и такт из-за события не падают
            self._word_failed(e)
        else:
            self._word_bad = False

    def _word_failed(self, e: Exception) -> None:
        if not self._word_bad:
            self._word_bad = True
            log.warning("quorum %s: событие о составе автомату: %s", LOG_WORD, type(e).__name__)


__all__ = ["GuestSide", "LOG_LEAD", "LOG_SET", "LOG_SET_NONE", "LOG_WORD", "LOG_YIELD", "MEMBERS_MAX"]
