"""guest_side.py — сторона лидера кворума у гостевого экземпляра: входы автомата `quorum_lead` в базе гостя и чтения.

Входы: слово хозяина о составе (`members_in`), такт (`tick`), побудка по сроку машины лидера (`wait_s`, `due`), проба
голосующего на ответчике (`probe_in`). Из шагов такта `tick:quorum` гость шлёт один — `wanted`, и только когда хозяин
сказал «кворум линии выключен», а ограждение кворума стоит без ожидания состава: машины при выключенном кворуме нет,
её такта нет, и снять ограждение иначе некому. Прочих шагов нет: состава в строке у гостя нет. Состав — память
процесса (`guest_facts.GuestReader`).

Гость, держащий эпоху по решению о переезде, до первого большинства «да» под ней — «без вооружения»: после каждой
сверки машине сказано, вооружена ли она — по тому же снимку, по которому она сверена. Проба с эпохой больше эпохи
журнала сначала идёт автомату `guest` этой базы: не узнав его ответа, эпоху не принимать. Проба под эпохой журнала
ему не идёт: машина, ещё не сверенная после роста эпохи по решению, сочла бы свою же эпоху чужой.

Слово хозяина не по форме отбрасывается целиком и годного состава не снимает: иначе вместе с машиной пропало бы
правило лишения права записи — до следующего годного слова.

Два замка, как у стороны сервера: замок входов — вход целиком вместе с переходом автомата; чтения его не берут.

Счёт «да» хозяину (`qcount`) — шагом такта и только когда счёт сменился. Слово хозяину — запись в канал со сроком,
поэтому говорится вне замка входов: под ним оно задержало бы ответы на пробы голосующих. После нового подъёма канала
с хозяином (`linked`) счёт говорится заново: сказанного прежней сессии хозяин мог не слышать.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, Literal, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.quorum.model import Members, Timing, threshold
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import JrnView
from awgbot.agent.reserve.guest.ctl.api import HostSide
from awgbot.agent.reserve.guest.inside.model import EpochSeen
from awgbot.agent.reserve.quorum import lead_fence
from awgbot.agent.reserve.quorum.guest_facts import GENERATION, GuestReader, GuestSet
from awgbot.agent.reserve.quorum.lead_facts import Core
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_table import KEY, TQ, WB
from awgbot.agent.reserve.quorum.lead_turn import TOLD_MAX, LeadTurn
from awgbot.agent.reserve.quorum.model import GuestMembers, LeadData, QuoTick
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side, is_server, other_side, parse_node, server_node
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
LOG_SET_BAD: Final = "guest_set_bad"
LOG_SET_OFF: Final = "guest_set_off"
LOG_OFF: Final = "guest_off_failed"
LOG_WORD: Final = "guest_word_failed"
LOG_LEAD: Final = "guest_lead_failed"
LOG_YIELD: Final = "guest_yield_failed"
LOG_COUNT: Final = "guest_qcount_failed"
BAD: Final = "bad"


def _shape(l: Side | None, members: Sequence[Node], timing: TimingDigits | None, port: int,
           active: object) -> tuple[GuestSet, GuestMembers] | Literal["bad"] | None:
    """Слово хозяина: годный состав — памяти и телу события; состава нет — `None`; слово не по форме — `BAD`.
    Узел лидера (сервер второй линии) обязан быть в составе: без него ансамбль голосующих не собрать. Повтор узла
    отсеивается: дважды названный шлюз имел бы два голоса и сам набирал большинство. Признак «кворум включён» при
    составе — только `bool`: иное значение, принятое за «включён», оставило бы гостя под ограждением."""
    if l is None:
        return None
    try:
        if l not in ("a", "b") or isinstance(members, (str, bytes)):
            return BAD
        seen: dict[Node, None] = {}
        for m in members:
            side, _slot = parse_node(m)
            if not is_server(m) and side != l:
                return BAD                       # шлюз чужой линии о лидере этой линии не голосует
            seen.setdefault(m)
        if not seen:
            return None
        if not isinstance(active, bool):
            return BAD
        ms = tuple(seen)[:MEMBERS_MAX]
        digits_ok = timing is None or isinstance(timing, TimingDigits)
        if server_node(other_side(l)) not in ms or not digits_ok:
            return BAD
        whole = isinstance(port, int) and not isinstance(port, bool)
        p = port if whole and 1 <= port <= 65535 else DEFAULT_PORT
        return GuestSet(l, ms, Timing.of(timing, p), active), GuestMembers(l, ms, timing, p, active)
    except Exception:                            # noqa: BLE001 — слово не по форме поток канала не роняет
        return BAD


class GuestSide:
    def __init__(self, engine: Engine, ctl: HostSide, clock: Clock, mono: Callable[[], float], reader: GuestReader,
                 machine: LeadMachine, *, traffic: traffic_api.Api | None = None) -> None:
        self._engine: Final = engine
        self._ctl: Final = ctl                   # счёт голосов хозяину
        self._mono: Final = mono
        self._reader: Final = reader
        self._machine: Final = machine
        self._order: Final = threading.RLock()
        self._turn: Final = LeadTurn(engine, clock, mono, machine, reader.core, traffic=traffic, guest=True,
                                     synced=self._arm, asked=self._ask)
        self._none_told = False                  # «слово без состава» сказано — до годного состава
        self._bad_told = False                   # «слово не по форме» сказано — до слова годного или без состава
        self._off_told = False                   # «кворум линии выключен» сказано — до включения или слова без состава
        self._word_bad = False                   # событие о составе не прошло — до удачи
        self._lift_bad = False                   # снятие ограждения при выключенном кворуме не прошло — до удачи
        self._lead_bad = False                   # машинная часть такта не прошла — до удачи
        self._yield_bad: set[int] = set()        # эпохи проб, о которых автомат гостя не ответил
        # `_said` пишут два потока (такт и канал), а слово хозяину идёт вне замков: счёт, ушедший в прежнюю сессию
        # канала, нельзя считать сказанным новой — отсюда поколение канала и свой малый замок, а не замок входов
        self._said_lock: Final = threading.Lock()
        self._link = 0                           # поколение канала: растёт с каждым его подъёмом
        self._said: tuple[int, int, int] | None = None   # счёт, который хозяин уже слышал; не говорили — `None`
        self._count_bad = False                  # счёт хозяину не ушёл — до удачного слова

    # ── входы ────────────────────────────────────────────────────────────────
    def members_in(self, l: Side | None, members: Sequence[Node], timing: TimingDigits | None, port: int,
                   active: bool) -> None:
        """Слово хозяина о составе линии основы: память, событие `word:quorum_guest`, снятие ограждения при
        выключенном кворуме линии, сверка машины. Слово не по форме отброшено: ни память, ни машина, ни строка
        автомата не тронуты."""
        with self._order:
            shaped = _shape(l, members, timing, port, active)
            if isinstance(shaped, str):
                if not self._bad_told:
                    self._bad_told = True
                    log.warning("quorum %s: слово хозяина о составе не по форме — отброшено", LOG_SET_BAD)
                return
            self._bad_told = False
            had = self._reader.got() is not None
            if shaped is None:
                self._reader.put(None)
                body = NO_MEMBERS
                self._off_told = False
                if not self._none_told:
                    self._none_told = True
                    log.warning("quorum %s: в слове хозяина состава нет — жду состав", LOG_SET_NONE)
            else:
                got, body = shaped
                self._reader.put(got)
                self._none_told = False
                if not had:
                    log.info("quorum %s: состав линии от хозяина принят", LOG_SET)
                if got.active:
                    self._off_told = False
                elif not self._off_told:
                    self._off_told = True
                    log.info("quorum %s: хозяин сказал — кворум линии выключен", LOG_SET_OFF)
            self._say(body)                          # не прошло — память остаётся, событие повторит такт
            self._lift()                             # до сверки: порядок входа — событие, ограждение, машина
            try:
                self._turn.sync()
            except Exception as e:                   # noqa: BLE001 — машину подстроит ближайший такт
                log.warning("quorum %s: сверка машины после слова хозяина: %s", LOG_WORD, type(e).__name__)

    def tick(self) -> None:
        """Такт: недошедшее событие о составе, ограждение при выключенном кворуме линии, затем машина лидера
        (запасной путь её сроков), затем счёт хозяину."""
        self._entries()
        self._tell()                                 # вне замка входов: запись в канал не держит ответы на пробы

    def _entries(self) -> None:
        with self._order:
            try:
                body = self._held()
            except Exception as e:                   # noqa: BLE001 — сбой повтора не отменяет сроков машины лидера
                self._word_failed(e)
            else:
                if body is not None:
                    self._say(body)
                else:
                    self._word_bad = False           # повторять нечего: эпизод сбоев закрыт, новый будет назван
            self._lift()
            try:
                self._turn.lead()
            except Exception as e:                   # noqa: BLE001 — следующий такт повторит
                if not self._lead_bad:
                    self._lead_bad = True
                    log.warning("quorum %s: такт машины лидера: %s", LOG_LEAD, type(e).__name__)
            else:
                self._lead_bad = False

    def linked(self) -> None:
        """Канал с хозяином поднят заново: сказанный счёт забыт — ближайший такт скажет его снова. Замка входов не
        берёт и в канал не пишет: зовётся потоком канала, которому нельзя стоять за тактом и за словом хозяину."""
        with self._said_lock:
            self._link += 1
            self._said = None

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
        return StQuo(l=got.l, g=GENERATION, members=got.members, active=got.active, why=(), port=got.timing.port,
                     tm=got.timing.digits())

    def count(self) -> tuple[int, int, int] | None:
        """Счёт голосов сейчас: сколько «да», сколько голосующих в составе, порог; состава или машины нет — `None`
        («не узнать», а не ноль голосов)."""
        got = self._reader.got()
        if got is None:
            return None
        tally = self._machine.tally(self._mono())
        if tally is None:
            return None
        form = MembersForm(got.l, GENERATION, got.members)
        v = len(Members(form).voters(server_node(other_side(got.l))))
        return len(tally.yes), v, threshold(v)

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _arm(self, c: Core, now: float) -> None:
        """После каждой сверки: машина вооружена, пока гость не держит эпоху по решению без большинства под ней."""
        x = self._reader.facts_of(c)                 # строка и журнал — те же, по которым сверена машина
        self._machine.arm(not lead_fence.unarmed(x, c.d), now)

    def _ask(self, p: Probe) -> bool:
        """Эпоха пробы больше эпохи журнала — сначала автомату гостя (перенос хвоста, уступка — его дело). Проба
        под эпохой журнала — не чужая эпоха: автомату гостя её не видеть, принимать нечего."""
        try:
            if p.e <= self._engine.view(JrnView).epoch:
                return False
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

    def _tell(self) -> None:
        """Счёт хозяину, когда он сменился либо канал поднят заново. Не ушло — сказанное прежнее: следующий такт
        повторит. Канал поднят, пока слово шло, — оно могло уйти в прежнюю сессию: сказанным не считается."""
        try:
            c = self.count()
            with self._said_lock:
                link, said = self._link, self._said
            if c is None or c == said:
                return
            self._ctl.qcount(*c)                     # вне обоих замков: запись в канал со сроком
        except Exception as e:                       # noqa: BLE001 — нет связи с хозяином такт не роняет
            if not self._count_bad:
                self._count_bad = True
                log.warning("quorum %s: счёт голосов хозяину: %s", LOG_COUNT, type(e).__name__)
            return
        with self._said_lock:
            if link == self._link:
                self._said = c
        self._count_bad = False

    def _held(self) -> GuestMembers | None:
        """Тело повтора: состав в памяти есть, а строка всё ещё ждёт его."""
        got = self._reader.got()
        if got is None:
            return None
        d = self._engine.row(KEY).data
        if not isinstance(d, LeadData) or d.fenced is None or not d.fenced.hold:
            return None
        return GuestMembers(got.l, got.members, got.timing.digits(), got.timing.port, got.active)

    def _lift(self) -> None:
        """Кворум линии выключен, а ограждение кворума стоит без ожидания состава — шаг `wanted` такта кворума:
        машины нет, и её такт ограждения не снимет. Ожидание состава сначала снимает событие о составе; пока оно
        не дошло, шаг ждёт следующего такта."""
        try:
            got = self._reader.got()
            if got is None or got.active:
                self._lift_bad = False
                return
            d = self._engine.row(KEY).data
            if not isinstance(d, LeadData) or d.fenced is None or d.fenced.hold:
                self._lift_bad = False
                return
            self._engine.send(KEY, Event(TQ, QuoTick("wanted")))   # правило не сработало — повторит такт
        except Exception as e:                       # noqa: BLE001 — слово хозяина и такт из-за ограждения не падают
            if not self._lift_bad:
                self._lift_bad = True
                log.warning("quorum %s: снятие ограждения при выключенном кворуме линии: %s", LOG_OFF,
                            type(e).__name__)
            return
        self._lift_bad = False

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


__all__ = ["GuestSide", "LOG_COUNT", "LOG_LEAD", "LOG_OFF",
           "LOG_SET", "LOG_SET_BAD", "LOG_SET_NONE", "LOG_SET_OFF", "LOG_WORD", "LOG_YIELD", "MEMBERS_MAX"]
