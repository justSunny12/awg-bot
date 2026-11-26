"""table.py — типы каркаса автоматов резерва: строка автомата, событие, переход, действия, итог перехода.

Движок — `fsm/engine.py`; проекции автоматов и события между ними — `fsm/views.py`; таблицы переходов — `table.py`
каждого автомата (данные из `fsm/target/<ключ>.tsv`). Автомат — чистые функции над строкой, событием и снимком фактов;
сети, часов и базы внутри охран и действий нет. Строку автомата пишет только движок. Потребитель движка один —
резерв: имён резерва в движке нет, ключ автомата — перечень ниже, хранилище — протокол.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable, Generic, Literal, Mapping, Sequence, TypeVar

from awgbot.agent.channels.telegram.model import TakeStep, Want
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.pair.words import Word
from awgbot.proto.types import Moment

MachineKey = Literal["out", "back", "in", "right", "record", "pair", "session", "peer_admin",
                     "quorum_lead", "quorum_cand", "quorum_back", "jrn_meta", "guest"]


@dataclass(frozen=True)
class Due:
    """Срок: момент (экрану и после перезагрузки), отметка монотонных часов и загрузка хоста, в которой он ставился
    (`health.boot().id`). Срок той же загрузки — по `mono`; другой — событие `host_rebooted`; прыжок часов хоста срок
    не двигает."""
    at: Moment
    mono: float
    boot: str


@dataclass(frozen=True)
class Row:
    """Строка автомата. `state` — из `views.<Автомат>State`; `step` — подшаг состояния (пусто — нет); `episode` — 16
    hex (пусто — эпизода нет); `rev` — номер перехода (ключ идемпотентности действий); `why` — код последнего срыва
    (перечень автомата); `data` — датакласс эпизода автомата (JSON в базе; неизвестный ключ при чтении — отказ)."""
    machine: MachineKey
    state: str
    step: str
    episode: str
    epoch: int
    rev: int
    entered: Moment
    due: Due | None
    tries: int
    why: str
    data: object


@dataclass(frozen=True)
class Event:
    """Событие автомату: `kind` — из перечня событий автомата (`views.<Автомат>Event` для событий соседей; события
    слов, тактов и кнопок — в его таблице); `body` — типом события."""
    kind: str
    body: object = None


# ── действия: исполняются после фиксации, не меньше одного раза, по ключу `machine:episode:rev:n` ──
@dataclass(frozen=True)
class PairSay:
    """Слово второй стороне; эпизодное — ждёт `ack`, повтор 5·2ⁿ с до 60 с, пока сессия жива. Исход —
    `effect:pair_said` (тело — вид слова): эпизодное подтверждено, прочее ушло в сессию; до того исхода нет.
    Действия автомата идут по одному: слово без исхода держит за собой следующие. `once` — одна попытка (не
    эпизодному слову): не ушло в сессию — исход `effect:pair_lost` (тело — вид слова), действие закрыто, очередь
    не ждёт. Так идут слова, которые автомат повторяет сам по своим срокам либо которые после срока не нужны."""
    word: Word
    once: bool = False


@dataclass(frozen=True)
class GwSay:
    """Слово шлюзу: своему (`mine` — каналом конфигурации, `slots.say`) или шлюзу основы по гостевому каналу.
    Исход — `effect:gw_said` (тело — `(slot, вид слова)`): слово ушло в сессию шлюза; сессии нет — исхода нет.
    `once` — одна попытка: сессии нет — исход `effect:gw_lost` (то же тело), действие закрыто, очередь автомата не
    ждёт шлюза без канала."""
    slot: int
    word: GwWord
    mine: bool = True
    once: bool = False


@dataclass(frozen=True)
class GuestSay:
    """Вызов стороны гостевого экземпляра по локальному каналу (`guest/ctl/api.GuestSide`): имя метода и его
    аргументы типами. Исход — `effect:guest_<op>` (тело — ответ метода); гость не ответил — исхода нет."""
    op: str
    args: Mapping[str, object]


@dataclass(frozen=True)
class Host:
    """Вызов стороны хоста подпакета (`zone/_host`, `pair/_host`, `take/_host`, `quorum/_host`) — типизированный
    объект вызова подпакета (например `ZoneServe(…)`, `PairRekey(…)`)."""
    op: object


@dataclass(frozen=True)
class Tg:
    """Операция модуля канала Telegram: `prepare`, `hand`, `take`, `check`, `want` (желаемое Telegram — `want_put`).
    `step` и `tell_at` — аргументы `take` (шаг пары, по которому идёт счёт попыток; на какой попытке сказать «не
    удаётся забрать», 0 — не говорить); вторую сторону для `prepare` называет исполнитель. Исход — `effect:tg_<op>`
    (тело — ответ операции)."""
    op: Literal["prepare", "hand", "take", "check", "want"]
    epoch: int = 0
    forced: bool = False
    want: Want | None = None
    step: TakeStep = ""
    tell_at: int = 0


@dataclass(frozen=True)
class Call:
    """Вызов соседа по договору с исходом-событием (`DnsPut`, `DnsProbe`, `OwnIp`, `Merge`, `PkgBuild`, …)."""
    op: object


@dataclass(frozen=True)
class Restart:
    """Перезапуск службы агента (`unit.restart` стороной хоста движка)."""
    part: Literal["agent"]


Effect = PairSay | GwSay | GuestSay | Host | Tg | Call | Restart


# ── в транзакции перехода (не действия) ──────────────────────────────────────
@dataclass(frozen=True)
class Emit:
    kind: str                              # имя каталога `evt_reserve*` / `evt_channel_*` / `sig_reserve_*`
    variant: str
    fields: Mapping[str, object]


@dataclass(frozen=True)
class Send:
    """Событие другому автомату — той же транзакцией."""
    machine: MachineKey
    event: Event


JrnRoleAfter = Literal["", "holder", "following", "fenced"]


@dataclass(frozen=True)
class Next:
    """Итог перехода: новая строка, действия, события каталога, события соседям, роль журнала после перехода (пусто —
    переход права записи не меняет) и код факта передачи (`jrn_meta.why`, диагностика)."""
    row: Row
    effects: Sequence[Effect] = ()
    emits: Sequence[Emit] = ()
    sends: Sequence[Send] = ()
    role: JrnRoleAfter = ""
    role_why: str = ""


F = TypeVar("F")


@dataclass(frozen=True)
class Transition(Generic[F]):
    """Строка таблицы переходов — данные. `id` — номер целевой таблицы (`out.T07d`); `src` — состояния (и шаг через
    «/»), пусто — любое; `note` — помета целевой таблицы (`chg`, `new`, `form`, `unreach`)."""
    id: str
    src: tuple[str, ...]
    event: str
    guard: Callable[[Row, Event, F], bool]
    do: Callable[[Row, Event, F], Next]
    note: Literal["", "chg", "new", "form", "unreach"] = ""


@dataclass(frozen=True)
class MachineSpec(Generic[F]):
    """Автомат целиком: ключ, состояния, события, таблица, сборщик снимка фактов (чтения `View` соседей и хранилищ
    своего подпакета внутри той же транзакции), начальная строка, датакласс `Row.data`."""
    key: MachineKey
    states: tuple[str, ...]
    events: tuple[str, ...]
    table: Sequence[Transition[F]]
    facts: Callable[[sqlite3.Cursor], F]
    initial: Callable[[], Row]
    data: type


__all__ = ["Call", "Due", "Effect", "Emit", "Event", "F", "GuestSay", "GwSay", "Host", "JrnRoleAfter", "MachineKey",
           "MachineSpec", "Next", "PairSay", "Restart", "Row", "Send", "Tg", "Transition"]
