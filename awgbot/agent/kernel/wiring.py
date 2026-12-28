"""wiring.py — из чего сборка складывает роль: основание модуля, место порта, собранный модуль.

Здесь нет ни одного имени модуля и ни одного правила: только формы, которыми модуль называет
сборке своё, а сборка — модулю чужое. Модуль — пакет `agent/<модуль>/` с `build.py`: функция
`build(...)` с явными аргументами (основание `Base`, сторона хоста, договоры нижних соседей,
места своих портов `Bind`/`Plug`, своя «сеть наружу») отдаёт `Built` — и это единственное, что
зовёт сборка (пакет `agent/roles/`). Модуль шлюза, который исполняет ещё и общий договор сервера,
отдаёт кортеж: свой `Built` и по одному на каждый исполняемый договор под его именем на проводе
(`gw.host` — ещё `peers`; `gw.sshaccess` — ещё `sshaccess` и `firewall`). Порт
нижнего модуля объявляет нижний в своём `api.py` протоколом; исполняет его класс `serves.py`
верхнего; привязку ставит сборка строкой `put`.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from types import ModuleType
from typing import TYPE_CHECKING, Callable, Final, Generic, Literal, Mapping, Protocol, TypeVar

from awgbot.proto.errors import ApiError

from .clock import Clock
from .conf import Conf
from .db import Kernel
from .errors import KernelError
from .events import Ack, Emitter
from .sched import Job, Task, Timer

if TYPE_CHECKING:
    from .merging import Merging, MergePhase

Role = Literal["server", "gateway"]

A = TypeVar("A", covariant=True)     # `Built[Api]` годится там, где ждут `Built[object]`: поле только читается
P = TypeVar("P")


class AssemblyError(KernelError):
    """Роль не собралась: порт не привязан или привязан дважды, у операции нет правила, имя
    действия «после доставки» или такта — не своего модуля, `wake` называет модуль не ниже."""

    why = "assembly"


class Halt:
    """Остановка процесса агента: признак и побудка тех, кто ждёт до своего срока. Вызов в потоке
    исполнителя, который ждёт чужого ответа до срока (бот на новом токене называет себя — до минуты),
    пережил бы остановку: интерпретатор на выходе ждёт потоки исполнителя, и процесс добивал бы systemd
    по своему сроку. Ждущий заводит побудку (`on`); `set` будит всех разом — ожидание кончается сразу,
    как по сроку, и вызов отвечает, пока соединение клиента ещё открыто."""
    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._set = False
        self._at: float | None = None
        self._wakes: list[Callable[[], None]] = []

    def is_set(self) -> bool:
        return self._set

    @property
    def at(self) -> float | None:
        """Когда пришла остановка — по монотонным часам процесса; `None` — ещё не пришла."""
        return self._at

    def on(self, wake: Callable[[], None]) -> None:
        """Побудка на остановку; остановка уже идёт — будит сразу."""
        with self._lock:
            if not self._set:
                self._wakes.append(wake)
                return
        wake()

    def set(self, at: float | None = None) -> None:
        """Остановка: признак и все побудки (повтор — без них). `at` — когда она пришла (сигнал раньше, чем его
        увидел вход процесса), не назван — сейчас."""
        with self._lock:
            if self._set:
                return
            self._set = True
            self._at = time.monotonic() if at is None else at
            wakes, self._wakes = self._wakes, []
        for wake in wakes:
            wake()


@dataclass(frozen=True)
class Base:
    """Что конструктор модуля получает от ядра.

    `role` — роль сборки; `kernel` — соединение и транзакции; `clock` — часы; `events` —
    выпуск своих событий и сигналов (только его, чтения очереди здесь нет): вид очереди с именем модуля
    (`Queue.emitter_of`), чужую запись каталога очередь сверяет при выпуске; `conf` — чтение и
    запись своих объявленных настроек; `timer` — просьбы планировщику о своих тактах;
    `actor` — актор текущего вызова (`kernel.actor.call_actor`); `strict` — прогон тестов:
    событие не по каталогу и ключ состояния без владельца — отказ на месте; `halt` — остановка процесса:
    вызов, который ждёт чужого ответа до срока, будится ею и не держит выход процесса."""

    role: Role
    kernel: Kernel
    clock: Clock
    events: Emitter
    conf: Conf
    timer: Timer
    actor: Callable[[], str | None]
    strict: bool = False
    halt: Halt = field(default_factory=Halt)


class Bind(Generic[P]):
    """Место порта. Нижний модуль получает его конструктором; сборка ставит исполнение (класс
    `serves.py` верхнего) после того, как верхний собран, и до старта. Взять непоставленное или
    поставить второй раз — `AssemblyError`. Типизирован протоколом нижнего: `mypy --strict`
    сверяет исполнение верхнего в строке `put`."""

    def __init__(self, name: str) -> None:
        self._name: Final = name
        self._impl: P | None = None

    def put(self, impl: P) -> None:
        if self._impl is not None:
            raise AssemblyError(f"порт {self._name} привязан дважды")
        self._impl = impl

    def get(self) -> P:
        if self._impl is None:
            raise AssemblyError(f"порт {self._name} не привязан")
        return self._impl

    @property
    def bound(self) -> bool:
        return self._impl is not None


class Plug(Generic[P]):
    """Место порта, который исполняет сосед по соединению (бот): исполнение появляется, когда
    сосед подключился, и пропадает с соединением (ставит и снимает провод агента,
    `agent/serve.py`). `absent` — исполнение «соседа нет»: его объявляет владелец порта в своём
    `serves.py`, каждый вызов — отказ `unavailable` (модуль отвечает «не узнать», исход не
    выдумывает)."""

    def __init__(self, absent: P) -> None:
        self._absent: Final = absent
        self._impl: P | None = None

    def plug(self, impl: P | None) -> None:
        self._impl = impl

    def get(self) -> P:
        return self._impl if self._impl is not None else self._absent


@dataclass(frozen=True)
class Remark:
    """Замечание при запуске: код и данные к словам (числа, имена, адреса). Слова —
    `render/remarks.py` по коду. `rank` — место строки в перечне замечаний: числа розданы один
    раз одной таблицей по порядку замечаний выпуска 4.2 (у шлюза и у сервера свой) — ядро строки
    только сортирует, порядок для человека тот же. `about` — о чём строка (интерфейс, номер слота), когда один код
    говорят о разных: `key` различает замечания для «больше не показывать»; числам и текстам ошибок, которые меняются
    от старта к старту, в нём не место."""

    code: str
    rank: int
    data: Mapping[str, int | str] = field(default_factory=dict)
    about: str = ""

    @property
    def key(self) -> str:
        return f"{self.code}:{self.about}" if self.about else self.code


@dataclass(frozen=True)
class Sifted:
    """Какие замечания сказать: `told` — ключи (`Remark.key`), `mark` — отметка этого набора для «больше не показывать»."""

    told: frozenset[str]
    mark: str = "0"


class Sift(Protocol):
    def __call__(self, keys: tuple[str, ...], whole: bool) -> Sifted:
        """Отсеять заглушённые человеком; `whole` — собраны все модули: заглушённое, которого среди `keys` нет,
        исправлено — и появится снова как новое."""
        ...


class Remarks(Protocol):
    def __call__(self) -> tuple[Remark, ...]: ...


@dataclass(frozen=True)
class Start:
    """Шаг старта модуля. `name` — «модуль.шаг». Шаги идут в порядке слоёв роли, внутри модуля —
    в порядке объявления. `fatal` — отказ шага останавливает процесс (иначе строка журнала и
    следующий шаг). `after_listen` — шаг идёт после подъёма сокета агента (ему нужен клиент:
    подтверждение жизни, первое слово интерфейса); без него — до открытия диспетчера (перенос
    состояния шлюза из каталогов root). `fresh` — шаг читает метку первого запуска (установщик кладёт
    её в каталог данных): вход снимает метку, только если ни один такой шаг не упал, — иначе отметка
    первого запуска потерялась бы. Шагу доступна сторона хоста
    модуля (служба хоста к этому моменту на связи или отказывает `HostRefusal`)."""

    name: str
    run: Callable[[], None]
    fatal: bool = False
    after_listen: bool = False
    fresh: bool = False


@dataclass(frozen=True)
class Built(Generic[A]):
    """Собранный модуль.

    `name` — имя на проводе («updates», «notify.mail»); `contract` — класс `Api`; `api` —
    исполнитель: у него нет публичных методов вне `Api`. Остальное — что модуль объявляет ядру:
    `jobs` — такты (в каждом — после коммита каких нижних модулей он будится); `tasks` — долгие
    задачи (слушатель канала, сессия линка); `starts` — шаги старта; `remarks` — замечания при
    запуске; `sift` — отсев заглушённых человеком замечаний всех модулей (объявляет один); `acks` — действия «после доставки» своих событий («<модуль>.<действие>» → действие;
    имена называет каталог в `after_ack`/`after_fail`); `once` — логические имена отметок «уже
    сказано» своих событий («<модуль>.<имя>», их называет каталог в `once`); `setting_checks` —
    проверки своих ключей настроек сверх объявленных пределов (ключ → чистая функция «слово →
    значение для файла», отказ — `ApiError` владельца; её зовут и запись `settings.set`, и сверка
    файла, исправленного руками: не прошло — значение не принято); `setting_reacts` — реакции на изменение своих
    ключей (записью операции `settings.set` и правкой файла руками; своя запись владельца через
    `Conf.put` реакцию не зовёт); `merge` — шаги слияния восстанавливаемой копии (`kernel.merging`) по фазам:
    свои таблицы и файлы результата по своему правилу, вторая база — только чтением; объявляются
    замыканиями, как `starts`. Фазы идут одна за другой у всех модулей (`kernel.merging.MergePhase`)."""

    name: str
    contract: type
    api: A
    jobs: tuple[Job, ...] = ()
    tasks: tuple[Task, ...] = ()
    starts: tuple[Start, ...] = ()
    remarks: Remarks | None = None
    sift: Sift | None = None
    acks: Mapping[str, Ack] = field(default_factory=dict)
    once: frozenset[str] = frozenset()
    setting_checks: Mapping[str, Callable[[str], object]] = field(default_factory=dict)
    setting_reacts: Mapping[str, Callable[[], None]] = field(default_factory=dict)
    merge: Mapping[MergePhase, Callable[[Merging], None]] = field(default_factory=dict)


@dataclass(frozen=True)
class ModuleDef:
    """Статическое объявление модуля роли — то, что сборка, сторожа и ядро читают без создания
    модуля (`roles.defs`). `name` — имя на проводе; остальное — импортированные модули Python
    пакета (механики загрузки кода нет): `model` (его `SETTINGS`), `api` (класс `Api` с пометками
    `@rule`/`@internal`, `SERVED` — операции, которые исполняет каждая роль), `schema`
    (`store/schema.py`: `TABLES`, `HISTORIES`; у модуля, чьё хранилище — один файл `store.py` без
    подпакета, — сам `store.py`, если в нём есть `TABLES`), `events` (`events.py`: `EMITS`, `ACKS`, `ONCE`).
    У модуля без таблиц или без событий — `None`. Общий договор сервера, который на шлюзе
    исполняет модуль шлюза (`peers`, `sshaccess`, `firewall`), объявлен своими `model`/`api`; его
    таблицы и события — у исполнителя."""

    name: str
    model: ModuleType
    api: ModuleType
    schema: ModuleType | None = None
    events: ModuleType | None = None


class Writes(Protocol):
    """Порт ядра к тому, кто знает, пишет ли решения этой базы этот процесс. В 5.0.0 исполнение одно —
    `Solo` ниже: решения пишет этот процесс, `errors.WriteHeld` не возникает; второе исполнение
    придёт с резервом серверов. Читают: планировщик
    (такты-решения и такты-действия над хостом, `sched.Job.acts`) и хук диспетчера `refuse`
    (перевод `errors.WriteHeld` в отказ клиенту)."""

    def here(self) -> bool:
        """Решения этой базы пишет этот процесс."""

    def barred(self) -> bool:
        """Действия над хостом сейчас запрещены."""

    def held(self) -> ApiError:
        """Чем ответить клиенту на `WriteHeld`: `failed{why: away, peer}` — решения пишет другой
        процесс (`peer` — его имя). Код `away` —
        тот же, что у портов `Hold` модулей."""


class Solo:
    """`Writes` любой роли: пишет этот процесс, ничего не
    запрещено; `held` не зовётся (сторожа записи нет) — `AssemblyError`."""

    def here(self) -> bool:
        return True

    def barred(self) -> bool:
        return False

    def held(self) -> ApiError:
        raise AssemblyError("сторож записи не поставлен")


__all__ = ["A", "AssemblyError", "Base", "Bind", "Built", "Halt", "ModuleDef", "P", "Plug", "Remark", "Remarks", "Role", "Sift",
           "Sifted", "Solo", "Start", "Writes"]
