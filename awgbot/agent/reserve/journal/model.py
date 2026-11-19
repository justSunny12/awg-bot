"""model.py — типы журнала данных уровня подпакета (`journal`, автомат `jrn_meta`): коды смены роли и их аргументы,
данные строки, снимок фактов, закрытые перечни событий, тела событий, отметки следования, хвоста, С9 и переноса
своего хвоста, сроки отправки. Хранилище (строка эпохи, события, хвост, перенос) — `journal/store`.

Строка автомата `jrn_meta` — строка эпохи в таблице `jrn_meta` (`JournalStore.load` / `save`): состояние строки — роль
журнала (`holder`, `following`, `fenced`), её эпоха — эпоха линии. Роль меняет только писатель роли (`Journal.write`,
`Engine.journal`) в транзакции перехода — по `Next.role` и коду `Next.role_why` (`RoleCode`) перехода любого автомата,
в том числе самого `jrn_meta`; переход `jrn_meta`, меняющий состояние, обязан нести `Next.role` той же роли.
Поля строки эпохи в данных (`holder`, `fence`, `applied`, `acked`, `capture`, `dropped_e`, `dropped_n`, `cut`)
заполняет `load` — только чтением: `save` их не пишет (их меняют писатель роли и хранилище), иначе строка автомата и
строка эпохи разошлись бы. Аргументы смены роли, которых нет в коде (`adopt` — эпоха и точка, `lift` — эпоха,
`guest_released` — эпоха и последний номер), автомат `jrn_meta` кладёт в данные (`RoleAsk`) тем же переходом — писатель
читает их из строки; принятую по пробе эпоху лидера — из `LeadView.adopted` (строка лидера записана раньше писателя).

Граница `cut` (решения бывшей основы после открытия резерва аварийным кодом): делит хвост одно место — бывшая основа в
шаге готовности хвоста (`JournalStore.tail_finalize(fork, cut, e)` по `st.jrn.keep.guest_fork`/`guest_cut` или
`jstale.fork`/`cut`); число отброшенных — в строке эпохи (`dropped_e`, `dropped_n`) той же фиксацией, второй стороне —
`st.jrn.mine.dropped`; сервер, державший гостя, по нему говорит `evt_reserveJournal_primary_dropped` один раз на эпоху
гостя (`dropped_told`).

События — словарь целевой таблицы (`fsm/target/jrn_meta.tsv`) в итоговой форме: смены роли по переходам `out`, `back`,
`right`, `quorum_lead` («любое (переход …)», `tick:quorum_leader`, `start:quorum_leader_start`) — `Next.role`
писателю, не события; такты `tick:out`, `tick:follow_lag`, `tick:c9_deliver` — шагами `tick:jrn`; `effect:stuck_home`
(снимок со сбросом после нового `K`) — шагом `tick:jrn` по поколению `K`; `word:holder_blocks` — `word:blocks`.
Строки, которые в итог не идут: `T05f`, `T05g`, `T05h`, `T10k`, `T10l` (режим «только читает»), `T15b` (отметка С9
прежней версии без момента), `T28a`, `T28b` (петли); удаление пары (`T27f`) — событие движка `unpair` (ключи
`rsv_jrn_out`, `rsv_jrn_in`, `rsv_tail_done` прочь, строка эпохи остаётся с ролью держателя). События гостя автомату
`jrn_meta` базы гостя — `JrnGuestEvent` (их нет в `views`: сверить с каркасом). Перечень автомата для движка —
`get_args(JrnTableEvent) + get_args(JrnGuestEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.reserve.fsm.views import BackView, GuestInView, JrnState, LeadView, OutView, RightView
from awgbot.agent.reserve.journal.store.model import Epoch, Holder, JrnMeta, Num, SnapMarks
from awgbot.agent.reserve.model import FenceWhy
from awgbot.agent.wire.pair.jrn import JAck, JC9None, JCAck, JCnt, JEv, JNeed, JrnLine, JStale, JTail, JTailOk
from awgbot.agent.wire.pair.st import St, StMark
from awgbot.proto.types import Max, Min, Moment

# ── сроки и пределы ──────────────────────────────────────────────────────────
TICK_S: Final = 1                        # такт `reserve.journal`
RESEND_S: Final = 20                     # свои события без `jack` — отправка заново с подтверждённого
TAIL_RESEND_S: Final = 60                # хвост без `jtail_ok` — повтор `jtail`
TAIL_WAIT_S: Final = 10 * 60             # свой хвост без ответа держателя дольше — возврат не держит
CHECK_S: Final = 30                      # такт без отметки коммита базу не читает; полный проход — раз в столько
EV_LIMIT: Final = 256                    # событий в одной пачке `jev`
SNAP_EVENTS: Final = 2000                # событий у второй стороны после снимка — пора снимок
SNAP_BYTES: Final = 1024 * 1024
SNAP_DAY_S: Final = 24 * 3600
FOLLOW_LAG_S: Final = 60                 # следование отстаёт дольше — «данные отстают» (событие, один раз)
JNEED_S: Final = 10                      # просьба досылки `jneed` — не чаще
NOTE_RESEND_S: Final = 60                # неподтверждённая сводка гостя — повтор не чаще
TAIL_SELF_TELL: Final = 5                # неудач переноса своего хвоста подряд — событие администратору
C9_PREV_MAX: Final = 3                   # сводок заменённых отметок С9, ждущих слова, — последние столько
C9_PROGRESS_S: Final = 5 * 60            # часть правок С9 перенесена за столько — «🗑 Не ждать» отказывает
DISPUTED_MAX: Final = 2000               # спорных в `jtail_ok` — не больше; сверх — числом `more`
EPOCH_SPAN: Final = 1000                 # эпоха второй стороны дальше моей больше чем на столько — порча

JRN_STATES: Final[tuple[JrnState, ...]] = ("holder", "following", "fenced")

# код смены роли (`Next.role_why`) — что писатель роли делает в хранилище:
# rule — по правилу роли при переходе `out`, `back`, `right` (следование: держатель — вторая сторона, эпоха и точка
#   гостя по её `st` либо эпоха + 1 и подтверждённое; держатель — свои: точка — применённое, отложенный хвост прочь;
#   рычаг и возврат журналом при держателе-второй стороне — отметка С9 под эпоху гостя);
# hand — передача бота журналом: все свои события подтверждены — эпоха + 1 второй стороне (не все — отказ
#   `RoleHeld`: переход откатывается, шаг передачи остаётся);
# adopt — чужая эпоха больше моей по пробе или `qstate` (эпоха — `LeadView.adopted`);
# jstale — эпоха моей линии больше у второй стороны (`RoleAsk`: эпоха, точка, граница `cut`);
# lift — держатель поднимает эпоху до названной второй стороной (восстановление из копии; `RoleAsk`);
# back — эпоха возвращена после принятия по пробе (правило лидера, факт «моих у неё нет»);
# fence_* / unfence_* — причина ограждения добавлена или снята (`reserve.model.FenceWhy`);
# guest_released, guest_takeover, guest_rearm, guest_yield, guest_release, guest_open — гостевой экземпляр: эпоха по
#   передаче бота, основа не передала бота, «✍️ Вернуть запись гостю», уступка основе, возврат (эпоха основе со
#   своими событиями), строка эпохи открытия
RoleCode = Literal[
    "rule", "hand", "adopt", "jstale", "lift", "back",
    "fence_quorum", "fence_start", "fence_members", "fence_hook", "fence_tail", "fence_yield",
    "unfence_quorum", "unfence_start", "unfence_members", "unfence_hook", "unfence_tail", "unfence_yield",
    "unfence_unpaired",
    "guest_released", "guest_takeover", "guest_rearm", "guest_yield", "guest_release", "guest_open",
]
FENCE_CODE: Final[Mapping[FenceWhy, RoleCode]] = {
    "quorum": "fence_quorum", "start": "fence_start", "members": "fence_members", "hook": "fence_hook",
    "tail": "fence_tail", "yield": "fence_yield"}

# шаг такта `reserve.journal` (тело `tick:jrn`): capture — захват включён или выключен по направлению; resend — свои
# события или хвост без ответа; follow_lag — мерка отставания следования; c9 — снятие отметки С9 фактом и сводки
# заменённых; own_tail — перенос своего хвоста держателем дома и доделки по отметке; c9_deliver — сторона резерва:
# журнал гостя с диска основе (гостя нет); k_changed — `K` сменился: снимок со сбросом
JrnStep = Literal["capture", "resend", "follow_lag", "c9", "own_tail", "c9_deliver", "k_changed"]

JrnTableEvent = Literal[
    "word:jrn",                          # слово журнала второй стороны (тело — `JrnWord`)
    "word:st",                           # `st` второй стороны (тело — `wire.pair.st.St`)
    "word:pkg_ok",                       # вторая сторона приняла снимок с отметками журнала (тело — `SnapAck`)
    "word:pkg",                          # снимок второй стороны принят: хранилище её журнала (тело — `KeepSnap`)
    "word:blocks",                       # блокировки держателя (тело — `wire.pair.words.Blocks`)
    "word:wiped",                        # конец возврата (тело — `wire.pair.words.Wiped`)
    "word:released_jrn",                 # `released` журналом (тело — `move.table_model.ReleasedJrn`)
    "tick:jrn",                          # такт `reserve.journal` (тело — `JrnTick`)
    "tick:monthly",                      # месячный сброс пришёл, пока база следует (тело — `MonthDue`)
    "button:c9_drop",                    # «🗑 Не ждать»
    "effect:own_moved_done",             # сводка переноса своего хвоста доставлена (тело — `OwnMovedDone`)
    "start:guest_open",                  # сборка гостя: строка эпохи открытия (её положил процесс открытия)
]
JrnGuestEvent = Literal[
    "guest:released",                    # передача бота журналом догнана (тело — `GuestEpoch`)
    "guest:takeover",                    # основа не передала бота и не на связи: взять эпоху
    "guest:takeover_rearm",              # «✍️ Вернуть запись гостю»
    "guest:jstale",                      # `jstale` держателя основы (тело — `GuestEpoch`)
    "guest:yield",                       # проба кворума или `qstate` с эпохой основы больше моей (тело — `GuestEpoch`)
    "guest:release",                     # возврат (`stop`) с журналом: эпоха — основе
    "guest:webhook_foreign",             # вебхук не здесь: своё ограждение `hook`
    "guest:webhook_ours",                # вебхук снова мой: ограждение `hook` снять
    "guest:own_fence",                   # свой хвост не перенесён: своё ограждение `tail`
    "guest:own_fence_off",               # перед повтором переноса: ограждение `tail` снять
]

JrnWord = JEv | JAck | JNeed | JStale | JCnt | JCAck | JTail | JTailOk | JC9None


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class JrnTick:
    """Тело `tick:jrn`: какой шаг такта."""
    step: JrnStep


@dataclass(frozen=True)
class SnapAck:
    """Тело `word:pkg_ok`: отметки журнала снимка, который вторая сторона приняла (учтённые события и пачки
    счётчиков)."""
    marks: SnapMarks


@dataclass(frozen=True)
class KeepSnap:
    """Тело `word:pkg`: снимок второй стороны принят — хранилище её журнала: линия, эпоха, номер последнего учтённого
    события, пачка счётчиков, когда."""
    line: JrnLine
    e: Epoch
    snap_i: Num
    cb: Num
    at: Moment


@dataclass(frozen=True)
class MonthDue:
    """Тело `tick:monthly`: месяц сброса (`ГГГГ-ММ`), отложенного на время следования."""
    month: Annotated[str, Min(7), Max(7)]


@dataclass(frozen=True)
class OwnMovedDone:
    """Тело `effect:own_moved_done`: сводка переноса своего хвоста (событие с ключом `mid`) доставлена или сказать
    некому — отметку прочь."""
    mid: Annotated[str, Max(32)]


@dataclass(frozen=True)
class GuestEpoch:
    """Тело событий гостя: эпоха основы, точка расхождения (`jstale`), последний номер (`released`), кто (узел пробы)."""
    e: Epoch
    fork: Num = 0
    last: Num = 0
    who: Annotated[str, Max(16)] = ""


# ── данные строки `jrn_meta` ─────────────────────────────────────────────────
@dataclass(frozen=True)
class RoleAsk:
    """Аргументы смены роли, которую этот же переход `jrn_meta` просит у писателя: код, эпоха, точка, последний номер,
    граница `cut` (из `jstale`)."""
    code: RoleCode
    e: Epoch = 0
    fork: Num | None = None
    last: Num | None = None
    cut: Moment | None = None


@dataclass(frozen=True)
class Halt:
    """Следование остановлено сторожем невозможного: точка второй стороны раньше моего подтверждённого без отметки
    разрыва — изменения не применяются до возврата."""
    fork: Num
    acked: Num
    at: Moment


@dataclass(frozen=True)
class Follow:
    """Отметки следования: точку гостя сверить по свежему `st` (`point` — строка эпохи до перехода), остановка
    (`halt`), отставание сказано (`lag_told`) и с какого момента (`lag_since`), отложенный месячный сброс
    (`monthly`), блокировки держателя (`blocks_at`)."""
    point: Num | None = None
    halt: Halt | None = None
    lag_told: bool = False
    lag_since: Moment | None = None
    monthly: Annotated[str, Max(7)] = ""
    blocks_at: Moment | None = None


@dataclass(frozen=True)
class C9Note:
    """Сводка заменённой отметки С9, ждущая слова: эпоха, перенесено, спорных, всего."""
    e: Epoch
    moved: Num
    disputed: Num
    total: Num


@dataclass(frozen=True)
class C9:
    """Отметка С9 — держатель здесь взял эпоху гостя без его `released` (рычаг, роль эпохи, журнал гостя на диске
    резерва): правки бота на резерве придут хвостом. Эпоха гостя, точка `fork`, перенесено по (`upto`), перенесено и
    спорных, всего, когда заведена и когда последний раз продвинулась, непереданный хвост из открытия (`unmoved`),
    сводки заменённых (`prev`)."""
    e: Epoch
    fork: Num
    upto: Num
    moved: Num
    disputed: Num
    total: Num
    at: Moment
    got_at: Moment | None = None
    unmoved: Num | None = None
    prev: Annotated[tuple[C9Note, ...], Max(C9_PREV_MAX)] = ()


@dataclass(frozen=True)
class TailMark:
    """Хвост готов к отправке держателю: эпоха, точка, когда; `yielded` — хвост уступки (рядом с хвостом из открытия)."""
    e: Epoch
    fork: Num
    at: Moment
    yielded: bool = False


@dataclass(frozen=True)
class OwnMoved:
    """Свой хвост перенесён здесь (держатель дома): сколько, доделаны ли побочные действия (`fx`), ключ сводки,
    ждущей доставки (`mid`)."""
    moved: Num
    fx: bool
    mid: Annotated[str, Max(32)] = ""


@dataclass(frozen=True)
class JrnData:
    """Данные строки `jrn_meta`. Поля строки эпохи — только чтением (`load`): держатель, причины ограждения,
    применённое, подтверждённое, захват, отброшенное после открытия по коду, граница `cut` (база гостя). Свои поля
    автомата: просьба смены роли этого перехода (`ask`), следование, отметка С9, хвост к отправке, перенос своего
    хвоста, журнал гостя перенесён (`gj_moved`), под какой эпохой гостя «изменения основы отброшены» уже сказано
    (`dropped_told`), запись журнала второй стороны не дописывается — сказано (`keep_told`)."""
    holder: Holder = "self"
    fence: Annotated[tuple[FenceWhy, ...], Max(6)] = ()
    applied: Num = 0
    acked: Num = 0
    capture: bool = False
    dropped_e: Epoch = 0
    dropped_n: Num = 0
    cut: Moment | None = None
    ask: RoleAsk | None = None
    follow: Follow | None = None
    c9: C9 | None = None
    tail: TailMark | None = None
    own_moved: OwnMoved | None = None
    gj_moved: StMark | None = None
    dropped_told: Epoch = 0
    keep_told: bool = False


@dataclass(frozen=True)
class JrnFacts:
    """Снимок фактов `jrn_meta`: строка эпохи (`JournalStore.meta(cur)`); линия; последнее `st` второй стороны и живое
    ли оно после перехода; вторая сторона на связи; мои пользователи и возврат (`OutView`, `BackView`), право отвечать,
    лидер кворума (принятая эпоха); направление идёт журналом (захват у обеих сторон — `jrn_on`), переезд шёл журналом
    (`moved`); хвост отложен / к отправке / из открытия; журнал гостя на диске резерва (эпоха и последний номер,
    сторона резерва); поколение `K` против отметки отправки (`k_changed`); сборка гостя и гость о себе
    (`GuestInView`)."""
    meta: JrnMeta
    line: JrnLine
    peer_st: St | None
    st_fresh: bool
    peer_alive: bool
    out: OutView
    back: BackView
    right: RightView
    lead: LeadView
    jrn_on: bool
    moved: bool
    tail_held: bool
    tail_wait: bool
    tail_open: bool
    gj: StMark | None
    k_changed: bool
    guest: GuestInView | None


class RoleHeld(Exception):
    """Писатель роли не может сменить её так, как просит переход (передача бота при неподтверждённых событиях,
    `TailClash` хранилища): переход откатывается целиком, строка автомата прежняя."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


__all__ = ["C9", "C9Note", "C9_PREV_MAX", "C9_PROGRESS_S", "CHECK_S", "DISPUTED_MAX", "EPOCH_SPAN", "EV_LIMIT",
           "FENCE_CODE", "FOLLOW_LAG_S", "Follow", "GuestEpoch", "Halt", "JNEED_S", "JRN_STATES", "JrnData",
           "JrnFacts", "JrnGuestEvent", "JrnStep", "JrnTableEvent", "JrnTick", "JrnWord", "KeepSnap", "MonthDue",
           "NOTE_RESEND_S", "OwnMoved", "OwnMovedDone", "RESEND_S", "RoleAsk", "RoleCode", "RoleHeld", "SNAP_BYTES",
           "SNAP_DAY_S", "SNAP_EVENTS", "SnapAck", "TAIL_RESEND_S", "TAIL_SELF_TELL", "TAIL_WAIT_S", "TICK_S",
           "TailMark"]
