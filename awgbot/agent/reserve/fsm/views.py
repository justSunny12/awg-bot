"""views.py — каркас тринадцати автоматов резерва: перечни состояний, проекции строки для соседей (`View` — чистая
функция владельца над `Row`; что соседи вправе знать) и события, которые автомат принимает от соседей (`Send`).
События слов, тактов и кнопок называет таблица автомата. Состояния — перечни ниже.

Правило фактов: `MachineSpec.facts` автомата собирает свой снимок из `engine.view(...)` соседей и чтений тел своего
подпакета в той же транзакции; чужую строку `rsv_machine`, чужое поле `data` и чужой ключ состояния автомат не читает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from awgbot.agent.reserve.fsm.table import Due
from awgbot.agent.reserve.model import FenceWhy, MoveFail
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Moment

MoveKind = Literal["button", "dead", "rf", "code"]

# ── out (`move/out`): мои пользователи уезжают ───────────────────────────────
OutState = Literal["home", "preparing", "opening", "pointing", "handing", "confirming", "away"]
OutStep = Literal["", "pkg", "eph", "verdict"]
OutEvent = Literal["record:fact", "record:failed", "right:handed", "right:verdict", "pkg:ok", "pkg:bad",
                   "session:peer_st", "session:down", "back:home"]


@dataclass(frozen=True)
class OutView:
    state: OutState
    step: OutStep
    episode: str
    epoch: int
    since: Moment | None
    due: Due | None
    kind: MoveKind | None
    why: MoveFail | None
    tg_checked: bool


# ── back (`move/back`): мои пользователи возвращаются ────────────────────────
BackState = Literal["idle", "asking", "merging", "restarting", "taking_tg", "pointing_back", "releasing_peer",
                    "relaying", "forced"]
BackEvent = Literal["right:taken", "right:refused", "record:fact", "record:failed", "merge:done", "merge:failed",
                    "session:peer_st", "quorum:back"]


@dataclass(frozen=True)
class BackView:
    state: BackState
    episode: str
    relay_until: Moment | None
    forced: bool
    why: MoveFail | None
    can_return: bool
    hold_until: Moment | None


# ── in (`take`): пользователи второго сервера у меня ─────────────────────────
InState = Literal["idle", "opening", "cloning", "serving_wait", "holding", "record_unknown", "serving", "releasing",
                  "relaying"]
InEvent = Literal["quorum:open", "open:step", "right:ready", "guest:tg_taken", "guest:replica", "guest:released_jrn",
                  "record:fact", "session:peer_st", "zone:serving_unowned"]


@dataclass(frozen=True)
class InView:
    """Приём пользователей второго сервера. `move` — номер переезда второй стороны, который этот сервер принимает
    (растёт с каждым приёмом; 0 — не принимал): его несёт слово `state` гостевого канала её шлюзам."""
    state: InState
    episode: str
    epoch: int
    since: Moment | None
    kind: MoveKind | None
    by: Literal["key", "share", "code"] | None
    due: Due | None
    relay_until: Moment | None
    tg: Literal["forced", "wait"] | None
    keep: Literal["record", "serve", "relaunch", "tg"] | None
    why: MoveFail | None
    move: int = 0


# ── right (`right`): право отвечать в Telegram при переезде ──────────────────
RightState = Literal["mine", "handing", "handed", "away", "taking", "pult",            # основа
                     "idle", "preparing", "ready", "told", "guest_holds"]               # резерв
RightEvent = Literal["out:hand", "back:take", "out:check", "in:prepare", "guest:webhook", "guest:rearm_done",
                     "tg:poll_said", "tg:took",
                     "out:confirmed",       # переезд подтверждён: канал у второй стороны
                     "out:abort",           # переезд сорвался после передачи канала (и «забираю» кворума сорвалось)
                     "guest:tg_taken"]      # гость поставил адрес приёма


@dataclass(frozen=True)
class RightView:
    state: RightState
    since: Moment | None
    why: MoveFail | None
    tries: int
    pult_at: Moment | None
    giving: bool


# ── record (`record`): DNS-запись сервера ────────────────────────────────────
RecordState = Literal["idle", "out", "back", "in"]
RecordStep = Literal["", "set"]
RecordEvent = Literal["out:point", "back:point", "in:wait_fact", "quorum:fenced", "quorum:unfenced"]


@dataclass(frozen=True)
class RecordView:
    state: RecordState
    step: RecordStep
    to: str
    since: Moment | None
    due: Due | None
    fault: str
    watch_told: bool


# ── pair (`pair`), peer_admin (`pair/admin`), session (`session`) ────────────
PairState = Literal["none", "waiting", "connected", "accepted", "closing", "linked"]
PairEvent = Literal[
    "session:opened",                    # сессия канала пары открыта
    "session:closed",                    # сессия канала пары закрыта
    "session:unreachable",               # принявший: три подключения сессии сопряжения подряд без ответа
                                         # пригласившего — один раз на серию (удачное подключение её сбрасывает)
]


@dataclass(frozen=True)
class PairView:
    state: PairState
    role: Literal["", "inviter", "acceptor"]
    id: str
    peer: str
    expires: Moment | None
    sessions: int
    confirmed: bool


PeerAdminState = Literal["none", "named"]


@dataclass(frozen=True)
class PeerAdminView:
    named: bool
    same: bool                             # оба сервера ведёт один человек
    clash: bool                            # описатель второй стороны совпал с чужим участником


SessionState = Literal["down", "up"]


@dataclass(frozen=True)
class SessionView:
    """Сессия канала пары и последнее `st` второй стороны типом (`None` — ещё не сказала). `line_peer` — линия, которую
    назвала вторая сторона, когда сессия закрыта словом `need_release` (своим или её; пусто — линии совпадают);
    снимается первой сессией, открытой на одной линии. Пока `line_peer` не пуст, `peer_st` — последнее `st` до
    расхождения (устаревшее), а живость второй стороны считается по приёму на линке пары, как без сессии."""
    up: bool
    since: Moment | None
    down_since: Moment | None
    peer_st: St | None
    peer_st_at: Moment | None
    peer_version: str
    line_peer: str


# ── quorum_lead (`quorum/lead`), quorum_cand (`quorum/cand`), quorum_back (`quorum/qback`) ──
LeadState = Literal["off", "leading", "fenced", "tie"]
LeadEvent = Literal["out:leaving", "out:home", "back:stuck_home", "guest:takeover_rearm", "jrn:passed"]


@dataclass(frozen=True)
class Fenced:
    since: Moment
    told: bool
    start: bool                            # ограждение старта процесса (до первого большинства «да»)
    hold: bool


@dataclass(frozen=True)
class LeadView:
    state: LeadState
    fenced: Fenced | None                  # единственный носитель ограждения кворума
    adopted: int                           # принятая чужая эпоха (0 — нет)
    armed: bool
    tie_since: Moment | None
    granted: int = 0                       # эпоха, возвращённая словом второй стороны (писателю роли, код `back`)


CandState = Literal["off", "quiet", "tie", "code"]
CandEvent = Literal["in:serving", "in:failed", "in:idle"]


@dataclass(frozen=True)
class Taking:
    """Решение «забираю» кандидата: эпоха решения `e` (узлы поднимаются до e + 1), узлы, кому ушёл `qtake`
    (`nodes`), стадия — `confirm` (жду подтверждений `qtake_ok`), затем исполнение: `ask` (просьба лидеру),
    `points` (точки ключа кворума), `code` (окно аварийного кода), `opened` (процесс открытия запущен: решение уже
    не снимается); подтвердившие (`ok`), номер круга последнего `qtake` (`n`)."""
    e: int
    nodes: tuple[str, ...]
    stage: Literal["confirm", "ask", "points", "code", "opened"]
    paused: bool
    busy: int
    ok: tuple[str, ...] = ()
    n: int = 0


@dataclass(frozen=True)
class CandView:
    state: CandState
    taking: Taking | None
    tie_since: Moment | None
    code_open: bool
    code_since: Moment | None
    code_by: Literal["quorum", "link", "tie"] | None
    tries_left: int


# кандидат своей линии в отъезде: `away` — мои пользователи у второго сервера (`OutView.state` — `away`), иначе `off`.
# Решение лежит в данных строки, состояние от него не зависит: смена состояния сняла бы ждущие слова `qrel` прежнего
# решения. Событий соседей автомат не принимает: исход возврата он читает сверкой такта по `OutView` и `BackView`.
QBackState = Literal["off", "away"]


@dataclass(frozen=True)
class QBackView:
    """Что соседи вправе знать о решении «забираю своих» в отъезде. `taking` — то же `Taking`, что у `quorum_cand`,
    стадий две: `confirm` (жду подтверждений своих шлюзов) и `opened` (событие `quorum:back` ушло автомату `back`:
    решение закрывает только исход возврата). Автомат `back` берёт из него эпоху решения: свои шлюзы подняты до
    `taking.e + 1`, и право записи при возврате по кворуму берётся под эпохой не ниже неё."""
    state: QBackState
    taking: Taking | None


# ── jrn_meta (`journal`) ─────────────────────────────────────────────────────
JrnState = Literal["holder", "following", "fenced"]
# события автомату `jrn_meta` базы гостя (говорят `guest/inside` и `guest/host`)
JrnEvent = Literal[
    "guest:released",                    # передача бота журналом догнана
    "guest:takeover",                    # основа не передала бота и не на связи: взять эпоху
    "guest:takeover_rearm",              # «✍️ Вернуть запись гостю»
    "guest:jstale",                      # `jstale` держателя основы
    "guest:yield",                       # проба кворума или `qstate` с эпохой основы больше моей
    "guest:release",                     # возврат (`stop`) с журналом: эпоха — основе
    "guest:webhook_foreign",             # адрес приёма не здесь: своё ограждение `hook`
    "guest:webhook_ours",                # адрес приёма снова мой: ограждение `hook` снять
    "guest:own_fence",                   # свой хвост не перенесён: своё ограждение `tail`
    "guest:own_fence_off",               # перед повтором переноса: ограждение `tail` снять
]


@dataclass(frozen=True)
class JrnView:
    """`dropped_e`, `dropped_n` — у бывшей основы после открытия резерва аварийным кодом: под эпохой гостя
    `dropped_e` её `dropped_n` решений хвоста не раньше границы `cut` отброшено; 0 — не было.
    Сессия кладёт их в `st.jrn.mine.dropped`, второй сервер говорит событие один раз на эпоху."""
    role: JrnState
    epoch: int
    holder: Literal["self", "peer"]
    fence: tuple[FenceWhy, ...]
    applied: int
    acked: int
    capture: bool                          # захват событий триггерами работает
    dropped_e: int = 0
    dropped_n: int = 0


# ── guest: в базе гостя (`guest/inside`) и строка бота резерва (`guest/host`) ──
GuestEvent = Literal["in:ended"]


@dataclass(frozen=True)
class GuestReading:
    """Гость уступил эпоху основе и не пишет: под какой эпохой (`e`), с какого момента."""
    e: int
    at: Moment | None


@dataclass(frozen=True)
class GuestInView:
    """Гость о себе: `yielded` — уступил эпоху основе; `cut` — граница решений основы, если открыт аварийным кодом
    (момент запуска процесса открытия; кладёт процесс открытия в строку эпохи гостя); `open_tail` — хвост из
    открытия ещё не перенесён (отметка строки `guest`): уступка эпохи сейчас затёрла бы его номера, поэтому лидер
    кворума гостя чужую эпоху до переноса не принимает."""
    yielded: bool
    hook_foreign: bool
    own_fence: bool
    take_tg: bool
    cut: Moment | None = None
    open_tail: bool = False


@dataclass(frozen=True)
class GuestHostView:
    """Строка `guest` бота резерва: факт уступки (`ro`) и «✍️ Вернуть запись гостю» (`rearm_ask`, `rearm_tg`)."""
    ro: GuestReading | None
    rearm_ask: bool
    rearm_tg: bool


__all__ = ["BackEvent", "BackState", "BackView", "CandEvent", "CandState", "CandView", "Fenced", "GuestEvent",
           "GuestHostView", "GuestInView", "GuestReading", "InEvent", "InState", "InView", "JrnEvent", "JrnState",
           "JrnView",
           "LeadEvent", "LeadState", "LeadView", "OutEvent", "OutState", "OutStep", "OutView", "PairEvent",
           "PairState", "PairView", "PeerAdminState", "PeerAdminView", "QBackState", "QBackView", "RecordEvent",
           "RecordState", "RecordStep",
           "RecordView", "RightEvent", "RightState", "RightView", "SessionState", "SessionView", "Taking"]
