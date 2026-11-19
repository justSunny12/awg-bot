"""table_model.py — типы автомата `record` (DNS-запись имени пользователей): данные строки, снимок фактов, закрытый
перечень событий таблицы, тела событий соседей. Договор тела и провайдеров — `record/api.py`, `record/model.py`.

Автомат ведёт шаг записи переезда (`out`: цель — адрес второго сервера), возврата (`back`: цель — свой адрес), приёма
(`in`: запись меняет процесс открытия резерва, автомат ждёт факт), надзор записи дома (`tick:record_watch`) и
«↩️ Вернуть запись». Смена — `Call(DnsPut)` один раз первым шагом (запись меняет человек — событие с просьбой, если
нет живого сообщения хода); факт — `Call(DnsProbe)` у авторитетного сервера зоны не чаще `PROBE_S` ± 40 % сроком
строки (ровно одна запись цели: вторая A-запись увела бы половину пользователей мимо); свой адрес — `Call(OwnIp)`.
Исход пробы и резолва кладёт в строку переход по исходу, не чтение экрана. Соседям — `record:fact{RecordFact}` и
`record:failed{RecordFailed}` (`record/model.py`).

Шаг переезда: провайдер отказал — срыв сразу (`record:failed{provider}`), из записи ничего; срок `RECORD_WAIT_S`
вышел — `record:failed{timeout}` (смена была автоматической — запись на свой адрес). Шаг возврата: отказ провайдера
шаг не срывает (факт ждёт человека), свой адрес не определился дольше `OWN_UNKNOWN_TELL_S` — событие один раз на
эпизод; срок вышел — `record:failed{timeout}` (возврат идёт дальше). `down{rec}` вне переезда — отметка «вернуть
запись себе» (`RecBack`): по живому `st` второй стороны после отметки, пока она моих не несёт. Смена провайдера или
токена посреди шага — отказ `busy` (`record.T41`), ничего не пишется.

События таблицы — словарь целевой таблицы (`fsm/target/record.tsv`) в итоговой форме: начало шага — события соседей
(`out:point`, `back:point`, `in:wait_fact` — было `word:up`, `effect:tg_taken_mark`, `tick:in`), шаги по такту
`tick:out` / `tick:in` — исходами действий и сроком строки (`due`), смена провайдера и токена — переходами
`button:dns_set_provider`, `button:dns_set_token` (запись ключа `rsv_dns` — в транзакции перехода). Строки, которые
в итог не идут: `T15` (конец возврата — у `back`), `T25b`, `T26`, `T27` (поля записи эпизода приёма — у `in`), `T36`…
`T38` (сброс полей при начале хода — по приходу `out:point` / `back:point`), `T40` (петля); удаление пары (`T39`) —
событие движка `unpair` (настройка `rsv_dns` остаётся). Перечень автомата для движка — `get_args(RecordTableEvent) +
get_args(views.RecordEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.fsm.table import Due
from awgbot.agent.reserve.fsm.views import (JrnState, LeadView, MoveKind, OutState, RecordState, RecordStep,
                                            RightState)
from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.record.model import ApiFault, DnsProbed, PutWhy, RecordFacts
from awgbot.agent.reserve.res.model import Provider
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Addr4, Max, Moment

RECORD_WAIT_S: Final = 30 * 60           # шаг записи переезда и возврата: факт не позже (срок с загрузкой хоста)
REC_GRACE_S: Final = 60                  # приём: итога процесса нет дольше предела провайдера и этого — факт ждёт бот

RECORD_STATES: Final[tuple[RecordState, ...]] = ("idle", "out", "back", "in")
RECORD_STEPS: Final[tuple[RecordStep, ...]] = ("", "set")

RecordTableEvent = Literal[
    "word:down",                         # `down{rec}` второй стороны вне переезда (тело — `wire.pair.words.Down`)
    "tick:record_watch",                 # такт надзора `reserve.record_watch` (тело — `WatchTick`)
    "button:record_return",              # «↩️ Вернуть запись» (кнопка события об аномалии)
    "button:dns_set_provider",           # провайдер записи (тело — `ProviderSet`)
    "button:dns_set_token",              # токен провайдера записан в ключ (тело — `TokenSet`)
    "effect:dns_put",                    # исход `Call(DnsPut)` (`record.model.DnsPutDone`)
    "effect:dns_probe",                  # исход `Call(DnsProbe)` (`record.model.DnsProbed`)
    "effect:own_ip",                     # исход `Call(OwnIp)` (`record.model.OwnIpGot`)
]

# аномалия надзора, о которой сказано: missing — записи нет; multiple — A-записей несколько; foreign — запись на чужом
# адресе (не мой, не второго сервера)
Anomaly = Literal["missing", "multiple", "foreign"]


# ── тела событий соседей автомату `record` (`views.RecordEvent`) ─────────────
@dataclass(frozen=True)
class Point:
    """Тело `out:point` / `back:point`: шаг записи на `to` (`why` — чей шаг: `out` — переезд, цель — адрес второго
    сервера; `back` — возврат и рычаг, цель — свой адрес; `rollback` — срыв переезда: вернуть запись на свой адрес,
    если этот шаг её сменил, иначе только снять шаг). `to = None` — адрес цели не известен (свой не определился):
    шаг ждёт его резолва."""
    to: Addr4 | None
    why: PutWhy


@dataclass(frozen=True)
class WaitFact:
    """Тело `in:wait_fact`: запись меняет процесс открытия резерва; ждать факт `to` до `until` (предел провайдера
    `apply_s` + `REC_GRACE_S`, срок с загрузкой хоста); `to = None` — ожидание снять (приём сорвался или начат
    заново)."""
    to: Addr4 | None
    until: Due | None = None


# ── тела событий таблицы ─────────────────────────────────────────────────────
@dataclass(frozen=True)
class WatchTick:
    """Тело `tick:record_watch`: пора ли (такт `WATCH_S` со сдвигом; монотонные часы — шум)."""
    due: bool


@dataclass(frozen=True)
class ProviderSet:
    """Тело `button:dns_set_provider`: новый провайдер; другой — токен, логин и сервер прежнего забываются."""
    provider: Provider


@dataclass(frozen=True)
class TokenSet:
    """Тело `button:dns_set_token`: токен разобран по форме до перехода; сам токен — в ключ `rsv_dns` той же
    транзакцией (в событии и строке его нет)."""
    has_login: bool


# ── данные строки `record` ───────────────────────────────────────────────────
@dataclass(frozen=True)
class RecBack:
    """Отметка «запись у второго сервера, моих он не примет — вернуть себе»: по какому слову и когда."""
    why: Literal["down", "watch"]
    at: Moment


@dataclass(frozen=True)
class Watch:
    """Надзор записи: о какой аномалии и каком адресе сказано (пусто — запись снова своя: отметка прочь, тихо)."""
    told: Anomaly | None = None
    addr: Addr4 | None = None


@dataclass(frozen=True)
class OwnSeen:
    """Последний успешный резолв своего адреса: имя, адрес, когда (не определился — прежний остаётся)."""
    host: Host
    ip: Addr4
    at: Moment


@dataclass(frozen=True)
class RecordData:
    """Данные строки `record`: цель шага (`to`) и чей шаг (`why`); срок шага (`step_due`; `Row.due` — ближайший из
    срока шага и пробы); смена была (`set_at`) и как (`api` / `manual`); провайдер отказал на возврате (`put_fault`);
    адреса цели нет с момента (`noip_at`) и сказано ли (`noip_told`, до конца эпизода); факт подтверждён (`fact_at`);
    срок вышел (`timeout`); последняя проба (`probed`); свой адрес (`own`); надзор (`watch`); отметка «вернуть запись
    себе» (`rec_back`); приём — ждём факт до (`until`), сказано ли «не подтверждено» (`unconfirmed`)."""
    to: Addr4 | None = None
    why: PutWhy | None = None
    step_due: Due | None = None
    set_at: Moment | None = None
    how: Literal["api", "manual"] | None = None
    put_fault: ApiFault | None = None
    noip_at: Moment | None = None
    noip_told: bool = False
    fact_at: Moment | None = None
    timeout: bool = False
    probed: DnsProbed | None = None
    own: OwnSeen | None = None
    watch: Watch = Watch()
    rec_back: RecBack | None = None
    until: Due | None = None
    unconfirmed: bool = False


@dataclass(frozen=True)
class RecordTableFacts:
    """Снимок фактов `record`: пара есть; настройка без секретов и последние исход проверки и проба (`record.facts`);
    свой адрес (`own_ip`; `None` — не определился) и адрес второго сервера (`peer_ip`); мои пользователи
    (`OutView.state`), право отвечать (`RightView.state`), ограждение кворума (`LeadView`), роль журнала; последнее
    `st` второй стороны и живое ли оно после отметки `rec_back` (`peer_fresh`); адреса, по которым этот сервер видят
    вторая сторона (`st.you`) и шлюзы на связи (`slots.channel(slot).srv_ep`) — «запись доказана» (`proved`); вид
    идущего переезда (`OutView.kind`: у переезда кнопкой просьба «смени запись вручную» идёт в событии хода
    `evt_reserveSwitch_move_progress`, отдельного события нет — было «живое сообщение хода» у резерва)."""
    paired: bool
    conf: RecordFacts
    own: Addr4 | None
    peer: Addr4 | None
    out: OutState
    right: RightState
    lead: LeadView
    jrn: JrnState
    peer_st: St | None
    peer_fresh: bool
    proved: Annotated[tuple[Addr4, ...], Max(64)]
    kind: MoveKind | None


__all__ = ["Anomaly", "OwnSeen", "Point", "ProviderSet", "REC_GRACE_S", "RECORD_STATES", "RECORD_STEPS",
           "RECORD_WAIT_S", "RecBack", "RecordData", "RecordTableEvent", "RecordTableFacts", "TokenSet", "WaitFact",
           "Watch", "WatchTick"]
