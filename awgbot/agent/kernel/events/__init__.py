"""events — очередь событий агента: выпуск по каталогу, хранение, доставка; сигналы интерфейсам.

Техника ядра без предметного: сверка выпуска с каталогом (`proto/events.toml`), нить и замена
ждущего (ключ нити считает очередь по записи каталога, а не место выпуска), «один раз»
(`dedup`: пока такое же ждёт или за ним долг действия), срок жизни, хранение `ev_outbox`,
подтверждение с действием «после доставки» в одной транзакции (действие отказало — долгом строки),
письмо по сроку через почтальона, сводка после простоя, уборка; приём события другой установки (шлюза) в
очередь сервера. Тела — `queue.py`, `outbox.py`, `letters.py` (письма почтальону), `digest.py` (сводка),
`adopt.py` (приём события источника), `items.py` и `signals.py` (кольцо сигналов и ожидание повода).

Кто что видит:
- модуль — только `Emitter` (поле `Base.events`): выпустить своё событие, снять свою нить,
  назвать свой сигнал. Сторож: выпуск вне модулей — закрытый перечень из одного места ядра
  (сбор замечаний при запуске `kernel/starts.py` → `evt_health_startup_remarks`);
- модуль `notify.eventq` — чтения и подтверждения подписчиков, приём события шлюза и снятие ждущих
  событий снятого слота (`Events` ниже, кроме выпуска);
- вход процесса — подписка действий «после доставки» (`on_ack`), почтальон (`mail_by`),
  положение интерфейса установки (`own_channel_by`: «свой канал есть»).

Внутренних сигналов и реакций модулей в очереди нет: модуль узнаёт о записи
нижнего тем, что его такт разбужен (`sched.Job.wake`).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Collection, Final, Mapping, Protocol, Sequence

from awgbot.proto.eventq import Adopted, Channel, Outcome, State, To, Urgency
from awgbot.proto.events_records import Record

_log = logging.getLogger("awgbot.kernel.events")

SIGNALS_KEPT: Final = 256                    # сигналов в памяти процесса
PAGE: Final = 50                             # строк за выдачу подписчику
KERNEL: Final = "kernel"                     # владелец записей ядра в каталоге — «agent.kernel»


class EmitError(ValueError):
    """Событие или сигнал не по каталогу — в строгом режиме (тесты) отказ на месте; в работе
    событие уходит администратору запасным шаблоном, сигнал — строкой журнала."""


class Emitter(Protocol):
    """Что получает модуль в `Base.events`. Выпускать вправе только записи каталога, чей
    `owner` — этот модуль: проверяет очередь на месте выпуска (вид `Events.emitter_of` с именем
    модуля; чужая запись в строгом режиме — `EmitError`, в работе — строка журнала и выпуск как
    есть), а сторож — что `events.EMITS` модуля ровно записи с его `owner`."""

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> tuple[int, ...]:
        """Выпустить событие в транзакции вызывающего (вне транзакции — своей, с замком записи с
        первой строки: «один раз» и замещение нити двух потоков не гоняются; в транзакции модуля
        замок — решение модуля: нужна та же гарантия — его транзакция `tx(immediate=True)`). `to` —
        адресаты (роль и участник), не названы — администратор; `quiet` — понизить срочность до
        «без звука» (повтор уже сказанного), повысить её место выпуска не может; `actions` —
        оставить из допустимых кнопок только эти. Ключи `thread`, `dedup`, `live` очередь
        считает по шаблонам записи из `fields`; закрывает ли событие обновляемое сообщение —
        `live_end` записи (варианта). Нить: свежее событие замещает ждущие несрочные события нити у
        своего адресата; отбой (`clears`) снимает ждущие события нити у всех адресатов. `dedup`: такое
        же событие (имя и ключ), пока оно ждёт у адресата (не снято, срок не вышел) или за ним долг
        действия, не выпускается — остаётся прежнее. Ответ — номера строк (пусто — такое же ждёт)."""
        ...

    def withdraw(self, thread: str, to: To | None = None) -> int:
        """Снять ждущие события нити (условие кончилось само). Ответ — сколько снято."""
        ...

    def signal(self, name: str, fields: Mapping[str, object] | None = None) -> None:
        """Сигнал клиентам интерфейса — запись каталога `sig_<область>_<что>`: уходит
        подписчикам после коммита транзакции, в которой назван (откат — не уходит); вне
        транзакции — сразу. В базу не ложится."""


@dataclass(frozen=True)
class Row:
    """Строка очереди, как её хранит ядро; модуль `notify.eventq` переводит её в типы своего
    договора. `fields` — поля события по схеме каталога; `live` — ключ обновляемого сообщения
    (пусто — новым сообщением); `by_mail` — событие вправе уйти письмом (каталог: эскалация,
    `mail_now` или `mail_always`, и адресат — администратор); `src` — источник строки: слот шлюза, чьё событие
    принято (`Queue.adopt`), 0 — событие этой установки; `got` — момент приёма строки источника (у своих пусто)."""
    seq: int
    eid: int
    at: str
    kind: str
    variant: str
    to: To
    urgency: Urgency
    fields: Mapping[str, object]
    thread: str = ""
    until: str = ""
    state: State = "new"
    acked_by: str = ""
    mailed: str = ""
    flaw: str = ""
    actions: tuple[str, ...] = ()
    live: str = ""
    live_end: bool = False
    by_mail: bool = False
    src: int = 0
    got: str = ""


@dataclass(frozen=True)
class Fold:
    """Сводка после простоя (`Events.waiting`): несрочные ждущие строки одного адресата от одного источника.
    `src` — источник строк (слот шлюза; 0 — события этой установки): события разных источников в одну сводку не
    сводятся; `groups` — сколько строк в каждой группе сводки каталога; `seqs` — строки, которым сводка даёт общий
    исход; `mailed` — сколько из них уже ушло письмом; `top` — старшая срочность свёрнутых строк (`silent` <
    `normal` < `critical`)."""
    to: To
    src: int
    groups: Mapping[str, int]
    seqs: tuple[int, ...]
    mailed: int
    top: Urgency


@dataclass(frozen=True)
class Signal:
    """Сигнал из кольца процесса: номер с единицы от старта процесса, имя записи каталога,
    поля."""
    n: int
    name: str
    fields: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Ack:
    """Действие «после доставки» события (имя — в каталоге, `after_ack`/`after_fail`;
    объявляет модуль-владелец в `ACKS` своего `events.py`). Исполняется в транзакции
    подтверждения; отказало — исход остаётся, действие становится долгом строки и его повторит
    такт писем (`escalate`), пока оно не исполнится: действие обязано быть безвредным при
    повторе. Запись строки с действием в каталоге — без срока (`ttl = "none"`). `eager` — у
    установки без своего канала исполняется при выпуске (подтверждать некому); такое
    действие безвредно при повторе: у шлюза, чей администратор ещё не открыл диалог с ботом
    или чей бот не работает (`own_channel_by`)."""
    run: Callable[[Row], None]
    eager: bool = False


class Mailer(Protocol):
    """Почтальон очереди — исполнение порта `notify.eventq.Mailer` модулем `notify.mail`."""

    def alert(self, text: str, queued_at: str) -> bool: ...


class Events(Protocol):
    """Очередь процесса — входу процесса и модулю `notify.eventq`."""

    @property
    def emitter(self) -> Emitter:
        """Выпуск без сверки владельца — подписчикам (снятие нити) и тестам очереди."""
        ...

    def emitter_of(self, owner: str) -> Emitter:
        """Выпускающий модуля `owner` (имя на проводе; ядро — `KERNEL`): запись каталога другого
        владельца в строгом режиме — `EmitError` на месте, в работе — строка журнала и выпуск как
        есть (событие не теряется)."""
        ...

    # вход процесса
    def on_ack(self, name: str, ack: Ack) -> None:
        """Подписать действие «после доставки»; имя не из каталога или чужого модуля —
        `AssemblyError` сборки."""

    def records(self) -> Mapping[str, Record]:
        """События каталога, по которому сверяется эта очередь: подписку действий сборка сверяет с ним же."""
        ...

    def mail_by(self, mailer: Mailer) -> None: ...

    def own_channel_by(self, own: Callable[[], bool]) -> None:
        """Положение интерфейса установки — один признак, спрашивается при выпуске (два положения
        шлюза — `gw/mon/api.py`): `own()` — свой канал есть (адаптер включён и администратор открыл
        диалог с нынешним ботом). Ложь — действия «после доставки» с `eager` исполняются при выпуске;
        события ждут подписчика, письмо идёт по общим правилам (эскалация по сроку, переключатель
        ящика) — так и у шлюза до «Запустить», и у шлюза, чей бот не работает (адаптер выключен).

        Сервер: `own` — всегда истина (адаптера может и не быть — «настроить позже»: события ждут
        подписчика по своим срокам, срочное уходит письмом по эскалации)."""

    # модулю notify.eventq
    def mark(self) -> int:
        """Номер повода ожидания сейчас. Подписчик читает его ДО чтения очереди и отдаёт `wait`:
        повод между чтением и ожиданием не теряется."""
        ...

    def wait(self, seconds: float, *, since: int) -> bool:
        """Ждать не дольше `seconds`, пока номер повода не сменится с `since` (`mark`): событие
        людям выпущено и закоммичено, назван сигнал либо закоммичена транзакция `identity` (отметка
        «диалог открыт» могла открыть придержанную строку — правило `notify.eventq`). `True` —
        номер сменился (в том числе до вызова). Условная переменная, не опрос."""
        ...

    def poke(self) -> None:
        """Повод ожидающим без события и сигнала: остановка процесса будит длинный опрос подписчика."""

    def waiting(self, channel: Channel, *, limit: int = PAGE, kinds: Sequence[str] = (),
                digest: bool = True, held: Callable[[To], bool] | None = None,
                ) -> tuple[tuple[Row, ...], tuple[Fold, ...]]:
        """Ждущие строки подписчика по порядку выпуска и сводки после простоя (`Fold`: по адресату и
        источнику строк). Не пишет: вышедшие по сроку отбрасывает на лету. Строки
        адресатам, для которых `held` — истина, не отдаются и в сводку не входят (правило «диалог
        открыт» модуля `notify.eventq`; само правило — у него)."""
        ...

    def signals(self, after: int) -> tuple[Signal, ...]:
        """Сигналы с номером больше `after` (последние `SIGNALS_KEPT`). Номера в пределах жизни процесса
        идут подряд, с единицы; первый номер ответа больше `after` + 1 — сигналы пропущены (подписчик
        отстал больше кольца): подписчик сбрасывает всю память, как после нового привета."""
        ...

    def settle(self, channel: Channel, seqs: Sequence[int], outcome: Outcome) -> int:
        """Исход доставки строк (`notify.eventq.ack`); ответ — сколько приняли исход. Действие по исходу
        отказало — исход всё равно принят, действие — долгом строки (`Ack`); строка, не принявшая исход,
        уже не ждала — повторять нечего."""
        ...

    def recent(self, last: int, area: str = "", before: int = 0) -> tuple[Row, ...]: ...

    def pending(self, roles: Sequence[str] = ("admin",)) -> tuple[Row, ...]: ...

    def waiting_count(self, role: str = "admin") -> int:
        """Сколько событий ждёт адресатов роли."""
        ...

    def adopt(self, src: int, key: str, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
              age: float = 0, left: float | None = None, quiet: bool = False, mailed: bool = False,
              actions: Sequence[str] = (), owners: Collection[str] = ()) -> Adopted:
        """Принять событие другой установки — слота шлюза `src` (1…64; номер — из сессии вызывающего, не из
        слова) — строкой администратору (правила — `adopt.py`): `key` — ключ повтора источника (тот же ключ того
        же источника второй строки не даёт); `age` — сколько секунд событию, `left` — сколько секунд ему жить (нет
        — без срока); `quiet` — понизить срочность каталога до «без звука»; `mailed` — письмо по нему уже ушло;
        `actions` — кнопки, оставленные источником (из допустимых каталогом); `owners` — модули источника, чьи
        записи он вправе прислать. Ключи нити, «один раз» и обновляемого сообщения — в пространстве источника;
        действий владельца «после доставки» у строки источника нет. Запись не годна источнику — строка с
        изъяном. Ответ: `put` — строка легла (после коммита — повод ожидания), `known` — такой ключ повтора уже
        был, `same` — такое же событие ещё ждёт. Аргументы не по форме — `ValueError`, строки нет. Транзакция —
        как у выпуска."""
        ...

    def forget(self, src: int) -> int:
        """Снять все ждущие строки источника `src` (слот шлюза снят): состояние «вытеснено», действий нет.
        Подтверждённые, снятые и их ключи повтора остаются на срок хранения. `src` вне 1…64 — `ValueError`
        (нулём снялись бы события этой установки). Пишется в транзакции вызывающего. Ответ — сколько снято."""
        ...

    # такты ядра
    def escalate(self) -> int: ...

    def purge(self) -> int: ...


OWNER_PREFIX: Final = "agent."               # владелец записи каталога — «agent.<имя модуля на проводе>»


class Owned:
    """Выпускающий модуля `owner` (имя на проводе; ядро — `KERNEL`) над выпуском очереди `to` — то, что модуль
    получает в `Base.events` (`Queue.emitter_of`). Владельца записи сверяет очередь на месте выпуска: имя
    события бывает вычисляемым, и по строкам кода чужой выпуск не доказать. Чужая запись в строгом режиме —
    `EmitError`, в работе — строка журнала и выпуск как есть: молча событие не пропадает. `owner_of(name)` —
    владелец записи каталога очереди; `None` — имени в каталоге нет, остальное решает сверка выпуска очереди.
    Снятие нити не сверяется: ключ нити — не запись каталога."""

    def __init__(self, to: Emitter, owner: str, *, owner_of: Callable[[str], str | None], strict: bool) -> None:
        self._to: Final = to
        self._owner: Final = owner
        self._owner_of: Final = owner_of
        self._strict: Final = strict

    @property
    def owner(self) -> str:
        return self._owner

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> tuple[int, ...]:
        self._check("событие", kind)
        return self._to.emit(kind, variant, fields, to=to, quiet=quiet, actions=actions)

    def withdraw(self, thread: str, to: To | None = None) -> int:
        return self._to.withdraw(thread, to)

    def signal(self, name: str, fields: Mapping[str, object] | None = None) -> None:
        self._check("сигнал", name)
        self._to.signal(name, fields)

    def _check(self, what: str, name: str) -> None:
        owner = self._owner_of(name)
        if owner is None or owner == OWNER_PREFIX + self._owner:
            return
        if self._strict:
            raise EmitError(f"{what} {name} в каталоге за {owner}, выпускает модуль {self._owner}")
        _log.error("%s %s в каталоге за %s, выпускает модуль %s — выпущено как есть", what, name, owner,
                   self._owner)


# исполнение `Events` — после форм выше: тела пакета берут их отсюда
from .queue import Queue  # noqa: E402

__all__ = ["Ack", "EmitError", "Emitter", "Events", "Fold", "KERNEL", "Mailer", "OWNER_PREFIX", "Owned", "PAGE", "Queue",
           "Row", "SIGNALS_KEPT", "Signal"]
