"""_ports.py — что набору нужно от соседей, которые ещё в прежнем слое.

Слоты и сессии канала (`Slots`), установка (`Setup`), своя установка — список
выпусков, потолок поколения, условие на шлюзы (`SelfUpdate`), резерв (`Reserve`),
слова прежнего слоя, которыми записаны причины и ожидания (`Words`), память
процесса набора (`Memory`), метка отката сервера сторожем (`Marks`: функции
меток прежнего пути в момент вызова) и шаги, которые живут в прежнем слое или
подменяются тестами на его экземпляре (`Hooks`: ход и его чтение у гостевого
экземпляра, шаг сервера над собой, старт хода для «🔁 Повторить»).

Каждая операция — ровно то, что зовёт тело; настройки, подмены и память читаются
в момент вызова. Строки слотов и выпуски — прежние объекты. Ход и состояние шлюза —
прежние словари: шаги прежнего слоя правят тот же объект, что держит тело.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, ContextManager, Protocol, Sequence

from awgbot.agent.updates.fleet._common import Out
from awgbot.agent.updates.model import Reason

Rec = dict[str, Any]
Row = Any                    # строка слота прежнего слоя: id, device_id, label


class Slots(Protocol):
    """Слоты шлюзов, их сессии канала, смена ключей линка и сопряжение."""

    def rows(self) -> Sequence[Row]: ...

    def row(self, slot: int) -> Row | None: ...

    def device(self, device: int) -> Any:
        """Устройство слота; нет — `None`."""

    def session(self, slot: int) -> Rec | None:
        """Живая сессия канала; нет — пусто."""

    def snapshot(self, slot: int) -> Rec: ...

    def caps(self, slot: int) -> Sequence[str]: ...

    def name(self, row: Row) -> str: ...

    def seen(self, slot: int) -> str:
        """Когда шлюз последний раз был на связи (момент строкой; пусто — нет)."""

    def active(self) -> Row | None: ...

    def bot(self, slot: int) -> Rec:
        """Бот шлюза слота: `username`, `name` (пусто — неизвестно)."""

    def rekey_active(self, slot: int) -> bool: ...

    def join_active(self) -> bool: ...

    def state_key(self, slot: int) -> str:
        """Ключ состояния шлюза в наборе — по реестру слотовых ключей."""


class Setup(Protocol):
    """Установка — читается при каждом обращении."""

    def installed(self) -> str: ...

    def guest(self) -> bool: ...


class SelfUpdate(Protocol):
    """Своя установка: сохранённый список выпусков, потолок поколения ядра и
    условие ступени сервера на версии шлюзов."""

    def cached(self) -> list[Any] | None:
        """Сохранённый список (выпуски по возрастанию, годится и список прежней
        версии) или `None` — проверки не было."""

    def ceiling(self) -> int | None: ...

    def gate(self, peers: Sequence[tuple[int, str, str]]) -> Any:
        """Условие ступени по участникам (слот, имя, версия); нет условий — `None`."""


class Reserve(Protocol):
    """Пара серверов."""

    def refuse_if_away(self) -> None:
        """Отказ прежними словами, пока пользователи не дома; пары нет — ничего."""

    def refuse_update_if_waiting(self) -> None:
        """Отказ прежними словами, пока ждём правки или свой хвост; пары нет — ничего."""

    def refusal(self) -> Rec | None:
        """Почему действие над хостом отказано — данные отказа договора
        (`why`, `peer`, `wait`); отказа нет — `None`."""

    def pair_after(self, tag: str, floor: str) -> str:
        """Что перестанет работать в паре после перехода на выпуск — прежними
        словами; пусто — ничего или пары нет."""

    def after(self, tag: str, floor: str) -> Rec:
        """То же данными (`out`, `in`, `line`, `back`, `name`, версии); пусто — ничего."""

    def barred(self) -> bool:
        """Сервер лишён кворума: решений не исполняет; кворума нет — `False`."""


class Words(Protocol):
    """Слова прежнего слоя, которыми набор записывает причины и ожидания: ход и
    состояние шлюза хранят их текстом, журнал и живое сообщение показывают тот же."""

    def reason(self, reason: Reason) -> str: ...

    def reason_of(self, text: str, main: bool) -> Reason | None:
        """Причина по записанным словам (`main` — не удался сервер AWG); пусто — `None`."""

    def wait(self, why: str, name: str = "", target: str = "") -> str:
        """Почему ход стоит: `releases`, `outside` (имя шлюза и цель его команды),
        `reconnect`; пусто — не стоит."""


class Memory(Protocol):
    """Память процесса набора — одна на процесс, а не на сборку агента: замок
    такта, момент запуска процесса и записанные в журнал причины ожидания."""

    def lock(self) -> ContextManager[Any]: ...

    def started(self) -> datetime: ...

    def wait_noted(self) -> dict[str, str]: ...


class Marks(Protocol):
    """Метка отката сервера сторожем в каталоге данных (`update-rolled-back`)."""

    def rolled_mark(self) -> Rec:
        """Прочитать, не убирая; нет или не читается — пусто."""

    def rolled_minutes(self, mark: Rec) -> int | None:
        """Окно сторожа из метки; нет или не по правилу — `None`."""

    def rolled_mark_take(self, mark: Rec, tag: str) -> bool:
        """Дописать в метку `taken` и версию; `False` — не записано."""

    def drop_rolled_mark(self, at: str) -> None:
        """Убрать метку, только ту же (`at`)."""

    def rolled_pending(self) -> bool: ...


class Hooks(Protocol):
    """Шаги набора, которые живут в прежнем слое или подменяются на его экземпляре."""

    def run(self) -> Rec:
        """Ход набора; у гостевого экземпляра — отказ прежними словами."""

    def releases(self) -> list[Any] | None:
        """Список выпусков набора (его подменяют на экземпляре прежнего слоя)."""

    def server_wait(self, run: Rec, out: Out) -> bool:
        """Сервер посреди своего шага (ждём факта) или шаг только что не удался
        (`out` уже несёт откат)."""

    def server_mark(self, run: Rec, kind: str, want: str) -> None: ...

    def server_settled(self) -> bool: ...

    def start(self, tag: Any) -> str:
        """Начать ход к `tag` прежним методом (у гостевого экземпляра — отказ);
        пусто — начат, иначе код."""


@dataclass(frozen=True)
class Ports:
    slots: Slots
    setup: Setup
    selfupdate: SelfUpdate
    reserve: Reserve
    words: Words
    memory: Memory
    hooks: Hooks
    marks: Marks
