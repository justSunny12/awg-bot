"""table_model.py — типы автоматов переезда и возврата моих пользователей (`move`: `out`, `back`): данные строк, снимки
фактов, закрытые перечни событий таблиц, тела событий, объекты вызова слияния и тела их исходов, итоги трафика через
второй сервер, сроки. Виды экранов прежней формы — `move/model.py` (не этот файл).

Переезд (`out`): кнопкой или просьбой кворума (`ask`) — свежий пакет (`Call(PkgBuild)`, `pkg:ok`) → `go_req` →
разовый ключ процесса открытия резерва (`open_eph`) → `go{sealed}` → клоны подняты (`up`) → запись на второй сервер
(`out:point` → `record:fact`) → передача бота (`out:hand` → `right:handed`; реплика или `released{epoch, last}`
журналом) → подтверждение (`taken` или слово Telegram — `right:verdict`). Срыв на любом шаге — домой: `back`
второй стороне (кроме шага пакета и `down`), запись взад (`out:point{rollback}`), после `go` — новый `K` и пакет
(`Call(KeysForeign | KeysNewK)`). В отъезд по факту из дома — по живому `st` второй стороны (`in = serving`),
принятой эпохе кворума или слову Telegram «вебхук у второй стороны».

Возврат (`back`): сам «сразу» (здоров `reserve.healthy_seconds` подряд, рычаг `immediate`), кнопкой, по просьбе
второй стороны (`evict`) или рычагом «вернуть без второго сервера» (`forced`: запись на себя и взятие канала сразу,
слияние — когда второй сервер вернётся). `back_req` → `released` (реплика — `Call(Merge)` → `Restart` → взятие канала;
журналом — догон `jneed` и взятие без слияния) → запись на себя (`back:point`) → `back` → `relay{until}` → `wiped`.
Слияние — `backups.merge_return` (исходы — события `merge:done`, `merge:failed` из `views.BackEvent`); после слияния
— перезапуск агента (`Restart`, исход `effect:restart`; срыва нет: повтор через `RESTART_RETRY_S`), по старту —
`start:back_restart`.

События таблиц — словари целевых таблиц (`fsm/target/out.tsv`, `back.tsv`) в итоговой форме: шаги по такту
`tick:out` — событиями соседей (`views.OutEvent`, `views.BackEvent`) и сроком строки (`due`, срок другой загрузки
хоста — событие движка `host_rebooted`), исходы прежнего порта канала (`effect:release_build`, `effect:set_poll`,
`seed:rsv_update`, `effect:tg_taken_mark`, `effect:stuck_home`, `effect:take`) — события `right:*`, аварийный возврат
по кворуму (`back.T02b`; было `tick:quorum_back`) — событие `quorum:back` автомата `quorum_back`, конец возврата для
`out` (`out.T25`) — `back:home`. Строки, которые в
итог не идут: `out.T24a`, `T24b` (начальная строка при сопряжении — строки автоматов уже начальные после удаления
пары), `out.T24c`, `back.T23` (удаление пары — событие движка `unpair`), `back.T21` (число непереданного хвоста — у
журнала, `word:released_jrn` автомату `jrn_meta`). Перечни автоматов для движка — `get_args(OutTableEvent) +
get_args(views.OutEvent)`, `get_args(BackTableEvent) + get_args(views.BackEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.backups.model import LostRow
from awgbot.agent.reserve.acts.model import Delivery
from awgbot.agent.reserve.fsm.table import Due
from awgbot.agent.reserve.fsm.views import (BackState, BackView, JrnView, LeadView, MoveKind, OutState, OutStep,
                                            OutView, RecordView, RightView)
from awgbot.agent.reserve.model import (EpisodeId, ForceRefusal, MergeWhy, MoveFail, MoveRefusal, OpenFail,
                                        ReturnRefusal, TakeBlock)
from awgbot.agent.reserve.package.model import PkgSent
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Ask, Down, Evict, Relay, Taken, Up, Wiped
from awgbot.proto.types import Addr4, Bytes, Max, Min, Moment, SysText

# ── сроки (шаг — срок строки с загрузкой хоста) ──────────────────────────────
PKG_WAIT_S: Final = 120                  # свежий пакет до `go_req`
EPH_WAIT_S: Final = 60                   # разовый ключ процесса открытия после `go_req`
UP_WAIT_S: Final = 300                   # второй сервер поднял клоны
RELEASE_WAIT_S: Final = 300              # передача бота; `taken` после `released`; возврат — `released` после `back_req`
RELEASE_RETRY_S: Final = 30              # передача бота не прошла — повтор `out:hand` не чаще, до срока шага
VERDICT_WAIT_S: Final = 120              # `taken` нет: проверка Telegram — столько ждать её слова
VERDICT_TRIES: Final = 3                 # проверок без вердикта — срыв
FORCED_ST_WAIT_S: Final = 60             # срок шага вышел, а `st` второй стороны прежний — ждать свежий не дольше
LOST_BACK_S: Final = 60                  # дома: второй сервер держит мой сорвавшийся эпизод — повтор `back`
MERGE_WAIT_S: Final = 300                # слияние не завершилось — шаг `back_req` заново
RESTART_RETRY_S: Final = 60              # после слияния: перезапуск агента — повтор не чаще (срыва нет)
RELAY_WAIT_S: Final = 600                # `wiped` после `back`
CATCHUP_S: Final = 300                   # возврат журналом: догон `jneed` — не дольше
JNEED_S: Final = 10                      # догон: просьба `jneed` — не чаще
FORCE_OFFLINE_S: Final = 10 * 60         # «вернуть без второго сервера» — не раньше, чем он не на связи столько
RETURN_NOTIFY_DELAY_S: Final = 600       # после возврата: уведомление пользователям — не раньше

OUT_STATES: Final[tuple[OutState, ...]] = ("home", "preparing", "opening", "pointing", "handing", "confirming",
                                           "away")
OUT_STEPS: Final[tuple[OutStep, ...]] = ("", "pkg", "eph", "verdict")
BACK_STATES: Final[tuple[BackState, ...]] = ("idle", "asking", "merging", "restarting", "taking_tg",
                                             "pointing_back", "releasing_peer", "relaying", "forced")

OutTableEvent = Literal[
    "button:move_start",                 # «🔀 Переезд на …»: предусловия проверены до перехода (тело — `MoveStart`)
    "word:ask",                          # просьба кандидата кворума (тело — `wire.pair.words.Ask`)
    "word:open_eph",                     # разовый ключ процесса открытия второй стороны (тело — `OpenEphIn`)
    "word:up",                           # клоны подняты (тело — `wire.pair.words.Up`)
    "word:taken",                        # второй сервер взял бота (тело — `wire.pair.words.Taken`)
    "word:down",                         # приём сорвался (тело — `wire.pair.words.Down`)
    "effect_done",                       # исход `Call(PkgBuild)`: пакет ушёл (`package.model.PkgGone`)
    "effect:keys",                       # исход `Call(KeysAct)` (`pair.keys.model.KeysDone`)
]
BackTableEvent = Literal[
    "button:return_start",               # «↩️ Вернуть пользователей» и возврат «сразу» (тело — `ReturnStart`)
    "word:evict",                        # просьба второй стороны забрать пользователей (тело — `wire.pair.words.Evict`)
    "button:force_home",                 # рычаг «вернуть без второго сервера» (тело — `ForceIn`)
    "word:released",                     # реплика второй стороны собрана из частей (тело — `ReleasedRep`)
    "word:released_jrn",                 # право записи журналом (тело — `ReleasedJrn`)
    "word:relay",                        # второй сервер пересылает хвост соединений (тело — `wire.pair.words.Relay`)
    "word:wiped",                        # второй сервер снял хранилище гостя (тело — `wire.pair.words.Wiped`)
    "word:jrn",                          # догон журнала: события второй стороны применены (тело — `JrnCaught`)
    "start:back_restart",                # шаг старта модуля: перезапуск посреди возврата (`restarting`, `merging`)
    "effect:restart",                    # исход `Restart(agent)`: перезапуск заказан службе хоста
    "effect:keys",                       # исход `Call(KeysAct)` (`pair.keys.model.KeysDone`)
]


# ── тела событий `out` ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class MoveStart:
    """Тело `button:move_start`: кто начал (`button` — кнопка; кворум приходит словом `ask`)."""
    kind: Literal["button"] = "button"


@dataclass(frozen=True)
class OpenEphIn:
    """Тело `word:open_eph`: эпизод, номер слова, поколение пакета, номер открытия; `sealed` — конверт `K` к разовому
    ключу процесса (`package.Seal.seal_k_to`, шифротекст hex — уйдёт словом `go`), собран до перехода; ключ не
    годится — `None` (срыв `eph_bad`)."""
    ep: EpisodeId
    n: Annotated[int, Min(1)]
    gen: Annotated[int, Min(0)]
    oid: Annotated[str, Max(16)]
    sealed: Annotated[str, Max(384)] | None


AskIn = Ask                              # тело `word:ask`
UpIn = Up                                # тело `word:up`
TakenIn = Taken                          # тело `word:taken`
DownIn = Down                            # тело `word:down`


@dataclass(frozen=True)
class OutData:
    """Данные строки `out`: вид переезда; поколение и момент пакета эпизода; номер открытия второй стороны (`oid`);
    `go` ушёл (`go_sent` — после него срыв даёт новый `K` и пакет); эпоха передачи бота; последняя выдача передачи
    (`hand_at`); `released` отдан (`released_at`); проверок Telegram без вердикта (`checks`); окно свежего `st` после
    срока шага (`st_wait`); последний срыв и код второй стороны (`peer_code`, `sub` — `TakeBlock` / `OpenFail` к нему,
    текст системы — `detail`); чем начат отъезд по факту (`by`: точки кворума или слово Telegram) и отметки дома
    (`home_since`); слово Telegram, которое больше не ведёт (`webhook_rem`); последний повтор потерянного `back`
    (`back_at`)."""
    kind: MoveKind | None = None
    gen: Annotated[int, Min(0)] = 0
    pkg_at: Moment | None = None
    oid: Annotated[str, Max(16)] = ""
    go_sent: bool = False
    epoch: Annotated[int, Min(0)] = 0
    hand_at: Moment | None = None
    released_at: Moment | None = None
    checks: Annotated[int, Min(0), Max(VERDICT_TRIES)] = 0
    st_wait: Due | None = None
    fail: MoveFail | None = None
    peer_code: MoveFail | None = None
    sub: TakeBlock | OpenFail | None = None
    detail: SysText = ""
    by: Literal["share", "webhook"] | None = None
    home_since: Moment | None = None
    webhook_rem: Moment | None = None
    back_at: Moment | None = None


@dataclass(frozen=True)
class OutFacts:
    """Снимок фактов `out`: пара есть, вторая сторона на связи и её последнее `st` (живое ли после момента перехода —
    `st_fresh`); почему переезд сейчас нельзя (`MoveRefusal` и направление к нему — проверка `move.refusals`, та же,
    что у кнопки); пакет у второй стороны подтверждён свежим (`PkgSent` и снимок вне базы не менялся, журнал весь
    подтверждён — `pkg_fresh`); адрес второго сервера для записи (`record.peer_ip`) и свой (`record.own_ip`); журнал,
    право отвечать, запись, лидер кворума (принятая эпоха), возврат (`BackView`: рычаг ждёт слияния)."""
    paired: bool
    peer_alive: bool
    peer_st: St | None
    st_fresh: bool
    refusal: MoveRefusal | None
    direction: Direction | None
    pkg: PkgSent | None
    pkg_fresh: bool
    target: Addr4 | None
    own: Addr4 | None
    jrn: JrnView
    right: RightView
    record: RecordView
    lead: LeadView
    back: BackView


# ── тела событий `back` ──────────────────────────────────────────────────────
ReturnWhy = Literal["auto", "button", "evict", "force"]


@dataclass(frozen=True)
class ReturnStart:
    """Тело `button:return_start`: кто начал — кнопка у основы (`button`) или такт «сразу» (`auto`)."""
    why: Literal["auto", "button"]


@dataclass(frozen=True)
class ForceIn:
    """Тело `button:force_home`: что сервис доставки говорит о получателе (`None` — не ответил: не отказ), откуда
    рычаг (`chat` — диалог, `cli` — `awg-bot reserve home --force` через агента). Аварийный возврат по кворуму —
    событие `quorum:back` (без условия «не на связи 10 минут» и без слова Telegram)."""
    seen: Delivery | None
    by: Literal["chat", "cli"]


@dataclass(frozen=True)
class ReleasedRep:
    """Тело `word:released` (репликой): эпизод, номер слова, поколение пакета; реплика собрана из частей и лежит у
    подпакета (байты — не в событии): пустая (`empty` — второй сервер потерял гостя) или с отпечатком `fp` (та же
    реплика уже слита — без слияния)."""
    ep: EpisodeId
    n: Annotated[int, Min(1)]
    gen: Annotated[int, Min(0)]
    empty: bool
    fp: Annotated[str, Max(64)] = ""


@dataclass(frozen=True)
class ReleasedJrn:
    """Тело `word:released_jrn`: эпизод, номер слова, эпоха и последний номер журнала гостя; `unmoved` — записей
    хвоста из открытия гость не перенёс (вне возврата — в отметку С9 журнала)."""
    ep: EpisodeId
    n: Annotated[int, Min(1)]
    epoch: Annotated[int, Min(0)]
    last: Annotated[int, Min(0)]
    unmoved: Annotated[int, Min(0)] | None = None


@dataclass(frozen=True)
class JrnCaught:
    """Тело `word:jrn` автомату `back` (шлёт журнал, применив события второй стороны): последний применённый номер."""
    applied: Annotated[int, Min(0)]


EvictIn = Evict                          # тело `word:evict`
RelayIn = Relay                          # тело `word:relay`
WipedIn = Wiped                          # тело `word:wiped`


@dataclass(frozen=True)
class Catchup:
    """Догон журнала возврата: эпоха и последний номер из `released`, срок догона, последняя просьба `jneed`."""
    epoch: Annotated[int, Min(0)]
    last: Annotated[int, Min(0)]
    due: Due
    asked_at: Moment | None = None


@dataclass(frozen=True)
class BackData:
    """Данные строки `back`: почему возврат (`why`); рычаг выдан и ждёт слияния (`forced`, когда — `force_at`, сказано
    ли «не удаётся забрать» — `take_told`); код слияния и повтор той же ошибки (`merge_code`, `merge_blocked`, текст
    системы — `merge_detail`); гость второй стороны остановлен (`guest_stopped`); догон журнала; `back` ушёл
    (`back_at`), пересылка хвоста до (`relay_until` — экрану); последний заказ перезапуска (`restart_at`); с какого
    момента здоров подряд в этой загрузке (`healthy_since`, загрузка — `healthy_boot`); можно ли вернуть «сразу»;
    до какого момента возврат «сразу» держит интервал (`hold_until`)."""
    why: ReturnWhy | None = None
    forced: bool = False
    force_at: Moment | None = None
    take_told: bool = False
    merge_code: MergeWhy | None = None
    merge_detail: SysText = ""
    merge_blocked: bool = False
    guest_stopped: bool = False
    catchup: Catchup | None = None
    back_at: Moment | None = None
    relay_until: Moment | None = None
    restart_at: Moment | None = None
    healthy_since: Moment | None = None
    healthy_boot: Annotated[str, Max(64)] = ""
    can_return: bool = False
    hold_until: Moment | None = None


@dataclass(frozen=True)
class BackFacts:
    """Снимок фактов `back`: пара есть; вторая сторона на связи (сессия жива, живость не `down`; закрыта словом
    `need_release` — не на связи), с какого момента нет (`down_since`; после `need_release` — от закрытия сессии), её
    последнее `st` и живое ли оно после начала возврата (`st_fresh`); журнал гостя на её диске новее перенесённого
    (`disk_waiting` — по `st.jrn.keep.gj_*`); мои пользователи (`OutView`); отказы кнопки и рычага (те же проверки,
    что у `move.refusals`); здоров ли сейчас; рычаг возврата (`reserve.return`); интервал между переключениями
    (`reserve.min_interval_minutes`); журнал (применённое — догон); слито ли поколение пакета эпизода
    (`backups.merged()`); слияние идёт в этом процессе (`merging`); свой адрес (`record.own_ip`) и запись (`RecordView`);
    право отвечать (`RightView`)."""
    paired: bool
    peer_alive: bool
    down_since: Moment | None
    peer_st: St | None
    st_fresh: bool
    disk_waiting: bool
    out: OutView
    back_refusal: ReturnRefusal | None
    force_refusal: ForceRefusal | None
    healthy: bool
    immediate: bool
    interval_s: Annotated[int, Min(0)]
    jrn: JrnView
    merged: Annotated[int, Min(0)] | None
    merging: bool
    own: Addr4 | None
    record: RecordView
    right: RightView


# ── действие слияния: `Call(op=Merge)` автомата `back`; исполнитель — `Move.execute` ──
@dataclass(frozen=True)
class Merge:
    """Слить реплику эпизода (`gen` — поколение пакета: номер эпизода у `backups`) в живую базу против снимка
    (`backups.merge_return`); `no_delete` — снимок не настоящий: удалённое на резерве не выводится. Решения в это время
    никто не пишет (такты решений придержаны). Исход — `merge:done{MergeDone}` / `merge:failed{MergeFailed}`."""
    gen: Annotated[int, Min(1)]
    no_delete: bool


@dataclass(frozen=True)
class MergeDone:
    """Тело `merge:done`: отчёт слияния `backups.model.MergeReport` полями (исход лежит в очереди действий кодеком
    каркаса: список отчёта — кортежем); строки основы, не вставшие, — событиями `lost_row`."""
    profiles: Annotated[int, Min(0)]
    devices: Annotated[int, Min(0)]
    extensions: Annotated[int, Min(0)]
    blocks: Annotated[int, Min(0)]
    lost: Annotated[tuple[LostRow, ...], Max(256)]
    month_archived: Annotated[int, Min(0)]


@dataclass(frozen=True)
class MergeFailed:
    """Тело `merge:failed`: код слияния (`unruled`, `orphans`; иной отказ — `None` и текст системы)."""
    code: MergeWhy | None
    detail: SysText = ""


MERGE_DONE: Final = "merge:done"
MERGE_FAILED: Final = "merge:failed"
EV_RESTART: Final = "effect:restart"


# ── тела событий соседей автомату `back` (`views.BackEvent`) ─────────────────
@dataclass(frozen=True)
class QuorumBack:
    """Тело `quorum:back` (шлёт `quorum_back` — кандидат своей линии в отъезде): бот у второго сервера не видят
    больше половины дольше `T_up`, и свои шлюзы подтвердили «забираю» — видят `y` из `v`. Слова `qtake` своим шлюзам
    уже ушли, `qrel` при срыве шлёт тот же автомат: строка `back` их не шлёт. Событие идёт той же транзакцией и
    только при `out` — `away` и `back` — `idle`; условий «не на связи 10 минут» и слова Telegram у него нет. Эпоха
    решения — `views.QBackView.taking.e`: свои шлюзы подняты до e + 1, право записи возврат берёт под эпохой не ниже
    e + 1. Возврат не пошёл и строка вернулась в `idle` при `out` — `away` — `quorum_back` снимает решение сам."""
    y: Annotated[int, Min(0)]
    v: Annotated[int, Min(0)]


# ── предусловия кнопок хода (`Move.refusals`) ────────────────────────────────
@dataclass(frozen=True)
class Refusals:
    """Почему нельзя начать переезд, возврат кнопкой и рычаг (`None` — можно) и данные к кодам: направление к
    `move = direction`, минуты к `force = too_soon`."""
    move: MoveRefusal | None
    move_dir: Direction | None
    back: ReturnRefusal | None
    force: ForceRefusal | None
    force_minutes: Annotated[int, Min(0)] = 0


# ── итоги трафика через второй сервер (`move/traffic`, ключ `rsv_traffic`) ───
@dataclass(frozen=True)
class TrafficAcc:
    """Накопитель направления за месяц: месяц, приросты (↓ `rx`, ↑ `tx`), прошлые значения счётчиков клона (только
    `in`: прирост — разность)."""
    month: Annotated[str, Min(7), Max(7)]
    rx: Bytes
    tx: Bytes
    last_rx: Bytes = Bytes(0)
    last_tx: Bytes = Bytes(0)


@dataclass(frozen=True)
class TrafficNow:
    """Итог текущего месяца в обе стороны (ресурс `Package`): `out` — мои пользователи через второй сервер, `in` — его
    через меня; накопитель не этого месяца — нули."""
    month: Annotated[str, Min(7), Max(7)]
    out_up: Bytes
    out_down: Bytes
    in_up: Bytes
    in_down: Bytes


__all__ = ["AskIn", "BACK_STATES", "BackData", "BackFacts", "BackTableEvent", "CATCHUP_S", "Catchup",
           "DownIn", "EPH_WAIT_S", "EV_RESTART", "EvictIn", "FORCED_ST_WAIT_S", "FORCE_OFFLINE_S", "ForceIn",
           "JNEED_S", "JrnCaught", "LOST_BACK_S", "MERGE_DONE", "MERGE_FAILED", "MERGE_WAIT_S", "Merge", "MergeDone",
           "MergeFailed", "MoveStart", "OUT_STATES", "OUT_STEPS", "OpenEphIn", "OutData", "OutFacts", "OutTableEvent",
           "PKG_WAIT_S", "QuorumBack", "RELAY_WAIT_S", "RELEASE_RETRY_S", "RELEASE_WAIT_S", "RESTART_RETRY_S",
           "RETURN_NOTIFY_DELAY_S", "Refusals", "RelayIn", "ReleasedJrn", "ReleasedRep", "ReturnStart", "ReturnWhy",
           "TakenIn", "TrafficAcc", "TrafficNow", "UP_WAIT_S", "UpIn", "VERDICT_TRIES",
           "VERDICT_WAIT_S", "WipedIn"]
