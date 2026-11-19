"""wiring.py — из чего сборка складывает роль: основание модуля, место порта, собранный модуль.

Здесь нет ни одного имени модуля и ни одного правила: только формы, которыми модуль называет
сборке своё, а сборка — модулю чужое. Модуль — пакет `agent/<модуль>/` с `build.py`: функция
`build(...)` с явными аргументами (основание `Base`, сторона хоста, договоры нижних соседей,
места своих портов `Bind`/`Plug`, своя «сеть наружу») отдаёт `Built` — и это единственное, что
зовёт сборка (`agent/roles.py`). Модуль шлюза, который исполняет ещё и общий договор сервера,
отдаёт кортеж: свой `Built` и по одному на каждый исполняемый договор под его именем на проводе
(`gw.host` — ещё `peers`; `gw.sshaccess` — ещё `sshaccess` и `firewall`). Порт
нижнего модуля объявляет нижний в своём `api.py` протоколом; исполняет его класс `serves.py`
верхнего; привязку ставит сборка строкой `put`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import ModuleType
from typing import Callable, Final, Generic, Literal, Mapping, Protocol, TypeVar

from awgbot.proto.errors import ApiError

from .clock import Clock
from .conf import Conf
from .db import Kernel
from .errors import KernelError
from .events import Ack, Emitter
from .sched import Job, Task, Timer

Role = Literal["server", "gateway", "guest"]

A = TypeVar("A", covariant=True)     # `Built[Api]` годится там, где ждут `Built[object]`: поле только читается
P = TypeVar("P")


class AssemblyError(KernelError):
    """Роль не собралась: порт не привязан или привязан дважды, у операции нет правила, имя
    действия «после доставки» или такта — не своего модуля, `wake` называет модуль не ниже."""

    why = "assembly"


@dataclass(frozen=True)
class Base:
    """Что конструктор модуля получает от ядра.

    `role` — роль сборки; `kernel` — соединение и транзакции; `clock` — часы; `events` —
    выпуск своих событий и сигналов (только его, чтения очереди здесь нет); `conf` — чтение и
    запись своих объявленных настроек; `timer` — просьбы планировщику о своих тактах;
    `actor` — актор текущего вызова (`kernel.actor.call_actor`); `strict` — прогон тестов:
    событие не по каталогу и ключ состояния без владельца — отказ на месте."""

    role: Role
    kernel: Kernel
    clock: Clock
    events: Emitter
    conf: Conf
    timer: Timer
    actor: Callable[[], str | None]
    strict: bool = False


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
    только сортирует, порядок для человека тот же."""

    code: str
    rank: int
    data: Mapping[str, int | str] = field(default_factory=dict)


class Remarks(Protocol):
    def __call__(self) -> tuple[Remark, ...]: ...


@dataclass(frozen=True)
class Start:
    """Шаг старта модуля. `name` — «модуль.шаг». Шаги идут в порядке слоёв роли, внутри модуля —
    в порядке объявления. `fatal` — отказ шага останавливает процесс (иначе строка журнала и
    следующий шаг). `after_listen` — шаг идёт после подъёма сокета агента (ему нужен клиент:
    подтверждение жизни, первое слово интерфейса); без него — до открытия диспетчера (сверка
    ограждения резерва, перенос состояния шлюза из каталогов root). Шагу доступна сторона хоста
    модуля (служба хоста к этому моменту на связи или отказывает `HostRefusal`)."""

    name: str
    run: Callable[[], None]
    fatal: bool = False
    after_listen: bool = False


@dataclass(frozen=True)
class Built(Generic[A]):
    """Собранный модуль.

    `name` — имя на проводе («updates», «notify.mail»); `contract` — класс `Api`; `api` —
    исполнитель: у него нет публичных методов вне `Api`. Остальное — что модуль объявляет ядру:
    `jobs` — такты (в каждом — после коммита каких нижних модулей он будится); `tasks` — долгие
    задачи (слушатель канала, сессия линка); `starts` — шаги старта; `remarks` — замечания при
    запуске; `acks` — действия «после доставки» своих событий («<модуль>.<действие>» → действие;
    имена называет каталог в `after_ack`/`after_fail`); `once` — логические имена отметок «уже
    сказано» своих событий («<модуль>.<имя>», их называет каталог в `once`); `setting_checks` —
    проверки своих ключей настроек сверх объявленных пределов (ключ → чистая функция «слово →
    значение для файла», отказ — `ApiError` владельца; её зовут и запись `settings.set`, и сверка
    файла, исправленного руками: не прошло — значение не принято); `setting_reacts` — реакции на изменение своих
    ключей (записью операции `settings.set` и правкой файла руками; своя запись владельца через
    `Conf.put` реакцию не зовёт)."""

    name: str
    contract: type
    api: A
    jobs: tuple[Job, ...] = ()
    tasks: tuple[Task, ...] = ()
    starts: tuple[Start, ...] = ()
    remarks: Remarks | None = None
    acks: Mapping[str, Ack] = field(default_factory=dict)
    once: frozenset[str] = frozenset()
    setting_checks: Mapping[str, Callable[[str], object]] = field(default_factory=dict)
    setting_reacts: Mapping[str, Callable[[], None]] = field(default_factory=dict)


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
    """Порт ядра к тому, кто знает положение сервера в паре. Исполняет `reserve`
    (`reserve/serves.py` над `standing()`); у ролей без пары — `Solo` ниже. Читают: планировщик
    (такты-решения и такты-действия над хостом, `sched.Job.acts`) и хук диспетчера `refuse`
    (перевод `errors.WriteHeld` в отказ клиенту)."""

    def here(self) -> bool:
        """Решения этой базы пишет этот процесс."""

    def barred(self) -> bool:
        """Действия над хостом сейчас запрещены (сервер лишён кворума)."""

    def held(self) -> ApiError:
        """Чем ответить клиенту на `WriteHeld`: `failed{why: away, peer}` — решения пишет второй
        сервер (`peer` — его имя); `denied{why: fenced, fence}` — сервер ограждён. Код `away` —
        тот же, что у портов `Hold` модулей."""


class Solo:
    """`Writes` роли без пары (шлюз, сервер без второго): пишет этот процесс, ничего не
    запрещено; `held` не зовётся (сторожа записи без пары нет) — `AssemblyError`."""

    def here(self) -> bool:
        return True

    def barred(self) -> bool:
        return False

    def held(self) -> ApiError:
        raise AssemblyError("сторож записи без пары")


__all__ = ["A", "AssemblyError", "Base", "Bind", "Built", "ModuleDef", "P", "Plug", "Remark", "Remarks", "Role", "Solo",
           "Start", "Writes"]
