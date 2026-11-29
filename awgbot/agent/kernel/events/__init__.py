"""events — очередь событий агента: выпуск по каталогу, хранение, доставка; сигналы интерфейсам.

Техника ядра без предметного: сверка выпуска с каталогом (`proto/events.toml`), нить и замена
ждущего (ключ нити считает очередь по записи каталога, а не место выпуска), «один раз»
(`dedup`), срок жизни, хранение `ev_outbox`, подтверждение с действием «после доставки» в одной
транзакции, письмо по сроку через почтальона, сводка после простоя, уборка. Тела — `queue.py`,
`outbox.py`, `items.py` и `signals.py` (кольцо сигналов и ожидание повода).

Кто что видит:
- модуль — только `Emitter` (поле `Base.events`): выпустить своё событие, снять свою нить,
  назвать свой сигнал. Сторож: выпуск вне модулей — закрытый перечень из одного места ядра
  (сбор замечаний при запуске `kernel/starts.py` → `evt_health_startup_remarks`);
- модуль `notify.eventq` — чтения и подтверждения подписчиков (`Events` ниже, кроме выпуска);
- вход процесса — подписка действий «после доставки» (`on_ack`), почтальон (`mail_by`),
  положение интерфейса установки (`own_channel_by`: «свой канал есть», «интерфейса нет»).

Внутренних сигналов и реакций модулей в очереди нет: модуль узнаёт о записи
нижнего тем, что его такт разбужен (`sched.Job.wake`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Final, Mapping, Protocol, Sequence

from awgbot.proto.eventq import Channel, Outcome, State, To, Urgency
from awgbot.proto.events_records import Record

SIGNALS_KEPT: Final = 256                    # сигналов в памяти процесса
PAGE: Final = 50                             # строк за выдачу подписчику


class EmitError(ValueError):
    """Событие или сигнал не по каталогу — в строгом режиме (тесты) отказ на месте; в работе
    событие уходит администратору запасным шаблоном, сигнал — строкой журнала."""


class Emitter(Protocol):
    """Что получает модуль в `Base.events`. Выпускать вправе только записи каталога, чей
    `owner` — этот модуль (сторож: `events.EMITS` модуля ⊆ записей с его `owner`)."""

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
        `live_end` записи (варианта). Ответ — номера строк (пусто — уже говорилось)."""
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
    `mail_now` или `mail_always`, и адресат — администратор)."""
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
    подтверждения; отказ — строка не принята, подписчик повторит подтверждение. `eager` — у
    установки без своего интерфейса исполняется при выпуске (подтверждать некому); такое
    действие безвредно при повторе: у шлюза без бота и у шлюза с ботом, чей администратор
    ещё не открыл диалог (`own_channel_by`)."""
    run: Callable[[Row], None]
    eager: bool = False


class Mailer(Protocol):
    """Почтальон очереди — исполнение порта `notify.eventq.Mailer` модулем `notify.mail`."""

    def alert(self, text: str, queued_at: str, nobot: bool) -> bool: ...


class Events(Protocol):
    """Очередь процесса — входу процесса и модулю `notify.eventq`."""

    @property
    def emitter(self) -> Emitter: ...

    # вход процесса
    def on_ack(self, name: str, ack: Ack) -> None:
        """Подписать действие «после доставки»; имя не из каталога или чужого модуля —
        `AssemblyError` сборки."""

    def records(self) -> Mapping[str, Record]:
        """События каталога, по которому сверяется эта очередь: подписку действий сборка сверяет с ним же."""
        ...

    def mail_by(self, mailer: Mailer) -> None: ...

    def own_channel_by(self, own: Callable[[], bool], *, absent: Callable[[], bool]) -> None:
        """Положение интерфейса установки — два признака, оба спрашиваются при выпуске
        (три положения шлюза — `gw/mon/api.py`):

        - `absent()` — интерфейса нет (шлюз без бота: адаптер выключен). Событие людям ждать
          подписчика не ложится, ждущей очереди нет: запись с письмом «сразу» (`mail_now`, с
          учётом варианта) уходит письмом при выпуске; эскалация по сроку (`escalate`) не
          действует; прочее — строкой журнала процесса при выпуске;
        - `own()` — свой канал есть (адаптер включён и администратор открыл диалог). Ложь —
          действия «после доставки» с `eager` исполняются при выпуске; события ждут подписчика и
          письмо идёт по общим правилам (шлюз с ботом до /start).

        Сервер: `own` — всегда истина, `absent` — всегда ложь (адаптера может и не быть —
        «настроить позже»: события ждут подписчика по своим срокам, срочное уходит письмом по
        эскалации; это не «интерфейса нет»)."""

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
                ) -> tuple[tuple[Row, ...], tuple[tuple[To, Mapping[str, int], tuple[int, ...], int], ...]]:
        """Ждущие строки подписчика по порядку выпуска и сводки после простоя («кому, группы,
        строки, сколько ушло письмом»). Не пишет: вышедшие по сроку отбрасывает на лету. Строки
        адресатам, для которых `held` — истина, не отдаются и в сводку не входят (правило «диалог
        открыт» модуля `notify.eventq`; само правило — у него)."""
        ...

    def signals(self, after: int) -> tuple[Signal, ...]:
        """Сигналы с номером больше `after` (последние `SIGNALS_KEPT`)."""
        ...

    def settle(self, channel: Channel, seqs: Sequence[int], outcome: Outcome) -> int:
        """Исход доставки строк (`notify.eventq.ack`); ответ — сколько приняли исход."""
        ...

    def recent(self, last: int, area: str = "", before: int = 0) -> tuple[Row, ...]: ...

    def pending(self, roles: Sequence[str] = ("admin",)) -> tuple[Row, ...]: ...

    def waiting_count(self, role: str = "admin") -> int:
        """Сколько событий ждёт адресатов роли; при `absent()` — 0 (события не ждут)."""
        ...

    # такты ядра
    def escalate(self) -> int: ...

    def purge(self) -> int: ...


# исполнение `Events` — после форм выше: тела пакета берут их отсюда
from .queue import Queue  # noqa: E402

__all__ = ["Ack", "EmitError", "Emitter", "Events", "Mailer", "PAGE", "Queue", "Row", "SIGNALS_KEPT", "Signal"]
