"""_ports.py — что модулю маршрутизации нужно от соседей, которые ещё в прежнем слое.

Каждая операция — ровно то, что зовёт тело; переедут соседи (слоты и их линки,
резерв, устройства и профили) — порт заменится их договором в сборке. Строки
слотов, устройств и профилей — прежние объекты строк: тело читает у них только
поля, которые читало прежде.

Хост — объекты прежних фасадов (таблица транзита, зонды и списки — `routing`,
настройки установки — `settings`): тело зовёт их функции по имени в момент
вызова, подмена функции фасада доходит до модуля.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ContextManager, Protocol, Sequence

from awgbot.agent.routing.live import Live

Gw = Any                                                 # строка слота (`id`, `link_if`, `mark`, `preferred`, …)
Dev = Any                                                # строка устройства
Client = Any                                             # строка профиля


class ProvisionFailed(Exception):
    """Развёртывание обвязки не удалось; текст — слова службы хоста."""


class SwitchLock(Protocol):
    """Замок переключения: такт берёт его блоком `with`, рука — с ожиданием и отказом."""

    def acquire(self, blocking: bool = ..., timeout: float = ...) -> bool: ...

    def release(self) -> None: ...

    def __enter__(self) -> Any: ...

    def __exit__(self, *exc: Any) -> Any: ...


class Facade(Protocol):
    """Таблица транзита, политика слотов, зонды и списки резолвера на хосте."""
    RoutingError: type[Exception]
    PROBE_OK: str
    PROBE_NO_PATH: str
    PROBE_DOWN: str

    @property
    def mutation_lock(self) -> ContextManager[Any]: ...

    @property
    def switch_lock(self) -> SwitchLock: ...

    def available(self) -> bool: ...

    def self_check(self) -> tuple[bool, str]: ...

    def invalidate_self_check(self) -> None: ...

    def switch_active(self, iface: str) -> None: ...

    def set_marking_enabled(self, on: bool) -> None: ...

    def rebuild_chain(self, pairs: Sequence[tuple[str, str]]) -> None: ...

    def base_set(self) -> str: ...

    def src_all(self) -> str: ...

    def src_set(self, profile: int) -> str: ...

    def user_set(self, profile: int) -> str: ...

    def snapshot_sets(self, only: Sequence[str] | None = None) -> dict[str, Any] | None: ...

    def ensure_set(self, name: str, kind: str, exists: bool = False) -> None: ...

    def replace_members(self, name: str, kind: str, members: Sequence[str], current: Any = None) -> None: ...

    def list_sets(self) -> list[str]: ...

    def destroy_set(self, name: str) -> None: ...

    def put_domain_lists(self, lists: Sequence[tuple[str, Sequence[str]]]) -> bool: ...

    def fetch(self, url: str) -> tuple[str | None, str, int]: ...

    def ask_dnsmasq(self, server: str, domain: str, timeout: float) -> bool: ...

    def probe_gateway(self, targets: Any, port: int = ..., *, timeout: float = ..., iface: str = "",
                      mark: Any = ...) -> str: ...

    def link_handshake_age(self, iface: str = "") -> int | None: ...

    def link_peer_state(self, iface: str = "") -> dict[str, Any] | None: ...


class Settings(Protocol):
    """Горячие настройки установки (`app.routing.*`) — как их отдаёт прежний слой."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def get_bool(self, key: str, default: Any = None) -> bool: ...

    def get_int(self, key: str, default: int = 0) -> int: ...

    def set_value(self, key: str, value: Any) -> Any: ...


class Host(Protocol):
    """Остальное на хосте: резолвер пользователей, загрузка ядра, развёртывание обвязки,
    часы досева, разброс сроков и улики активного слота."""

    def listen_addrs(self) -> list[str]: ...

    def boot_id(self) -> str: ...

    def provision(self) -> str:
        """Развернуть обвязку и поднять линк; отказ — `ProvisionFailed` со словами службы хоста."""

    def monotonic(self) -> float: ...

    def jitter(self, base: float) -> float: ...

    def evidence(self, threshold: int) -> Any:
        """Улики прохождения трафика по счётчикам линка (одна механика с агентом шлюза)."""


class Slots(Protocol):
    """Модуль слотов, пока он в прежнем слое: строки слотов, предпочтительный, политика
    слотов, адреса локальных сетей, имена слотов в текстах."""

    def preferred(self) -> Gw | None: ...

    def gateways(self) -> list[Gw]: ...

    def slot(self, slot: int | None) -> Gw:
        """Слот по номеру (без номера — первый, слотов нет — заглушка на линке обвязки);
        номера нет — `ServiceError` словами слотов."""

    def ensure_policy(self) -> None:
        """Политики маршрута слотов; отказ — исключение `routing.RoutingError` фасада."""

    def ping_forget(self, slot: int) -> None: ...

    def lan_map_tick(self, slot_policy: bool | None = None) -> None:
        """Адреса в туннеле локальных сетей; `None` — политика слотов по умолчанию соседа."""

    def link(self, gw: Gw) -> str:
        """Имя слота ссылкой на карточку (готовая разметка)."""

    def display(self, gw: Gw) -> str:
        """«Имя (подпись)» слота для человека, сырое: экранирует показ."""

    def display_h(self, gw: Gw) -> str: ...

    def card_link(self, gw: Gw) -> str: ...

    def virtual(self, gw: Gw) -> bool | None:
        """Виртуальный ли слот; `None` — прежний слой этого не знает."""

    def minus(self, slot: int, rx: int, tx: int) -> tuple[int, int]:
        """Счётчики линка за вычетом канала конфигурации этого слота."""

    def replacing(self, slot: int | None) -> bool:
        """Слот в замене устройства (сопряжение)."""


class Reserve(Protocol):
    """Сторона резерва: виртуальные слоты, согласие на запасной РФ-доступ. Ответ
    `None` — у прежнего слоя такой стороны нет (как прежнее `hasattr`)."""

    def is_spare(self, gw: Gw) -> bool | None: ...

    def guest_spare(self) -> Gw | None:
        """Запасной слот гостя на резерве («шлюзы резерва»); `None` — его нет или нет стороны."""

    def peer_slot(self) -> Gw | None:
        """Слот хоста «шлюзы второго сервера»; `None` — его нет или нет стороны."""

    def spare_verdict(self, gw: Gw, active: bool) -> str: ...

    def spare_yields(self, akey: int | None, ups: dict[Any, int]) -> bool | None: ...

    def is_peer_slot(self, gw: Gw) -> bool | None: ...

    def no_backup_why(self) -> str | None: ...

    def peer_name(self) -> str: ...


class Devices(Protocol):
    """Устройства и профили (таблицы модулей устройств и профилей) — прежними выборками.
    `admin` — профиль администратора (ответ идентичности) или `None`."""

    def client(self, profile: int) -> Client | None: ...

    def clients(self) -> list[Client]: ...

    def owned(self, profile: int) -> list[Dev]:
        """Устройства профиля — по строке на устройство, переданные тоже."""

    def held(self, profile: int) -> list[Dev]: ...

    def lent_out(self, profile: int) -> list[Dev]: ...

    def counts(self, profile: int, admin: int | None) -> tuple[int, int]: ...

    def subject(self, profile: int, admin: int | None) -> list[Dev]: ...

    def active_addresses(self, admin: int | None) -> dict[int, list[str]]: ...

    def allowed_ids(self, admin: int | None) -> list[int]: ...

    def allow(self, profile: int, allowed: bool) -> None:
        """Разрешение профиля — флагом строки профиля."""

    def owner_devices_on(self, profile: int) -> None:
        """Режим на всех устройствах владельца, переданных тоже."""

    def device(self, device: int) -> Dev | None: ...

    def pair(self, dev: Dev) -> list[Dev]:
        """Устройство и его двойник окна переезда."""

    def set_on(self, device: int, on: bool) -> None: ...

    def link(self, client: Client) -> str:
        """Имя человека ссылкой (готовая разметка)."""

    def participant(self, profile: int) -> int:
        """Участник профиля — адресат события человеку; профиля нет или он ничей — 0."""


class Identity(Protocol):
    def admin(self) -> Client | None:
        """Профиль администратора; `None` — ещё не создан."""


class Hooks(Protocol):
    """Шаги тела, которые прежний слой даёт подменить на своём экземпляре: тело зовёт
    их через этот порт, а прежний метод с тем же именем — тело модуля напрямую."""

    def probe_slot(self, gw: Gw, active: bool) -> str: ...

    def read_cache(self, kind: str) -> list[str]: ...

    def idle_probe_interval(self) -> float: ...

    def standby_interval(self) -> int: ...

    def window_size(self) -> int: ...

    def reconcile(self) -> None: ...

    def available(self) -> bool: ...

    def engaged(self) -> bool: ...

    def probe(self) -> str: ...


class ActiveHooks(Protocol):
    """Шаги активного слота, которые прежний слой даёт подменить на своём экземпляре
    (состав слотов, ожидание замка переключения, «линк в порядке»): тело зовёт их через
    этот порт, а прежний метод с тем же именем — тело модуля напрямую. Отдельно от
    `Hooks`: сборка, назвавшая только шаги живости, своего состава слотов не теряет."""

    def rt_slots(self) -> list[Gw]: ...

    def switch_wait(self) -> float:
        """Сколько кнопка ждёт замок переключения, занятый автоматом (с)."""

    def link_ok(self) -> bool: ...


@dataclass(frozen=True)
class Conf:
    """Настройки установки — как записаны; читаются при каждом обращении."""
    admin_id: int                                        # кому слать уведомления администратору (Telegram)
    data_dir: Path                                       # где лежит кэш скачанных списков
    lists_urls: tuple[str, ...]                          # источники общих списков
    enabled: bool                                        # обвязка в конфиге установки названа
    gw_interface: str
    set_src_prefix: str
    set_user_prefix: str
    guest: bool                                          # это гостевой экземпляр второго сервера


@dataclass(frozen=True)
class Ports:
    """`hooks`, `active_hooks` не названы — тело зовёт свои шаги само; `live` не
    названа — память процесса своя у модуля."""
    routing: Facade
    settings: Settings
    host: Host
    slots: Slots
    reserve: Reserve
    devices: Devices
    identity: Identity
    conf: Callable[[], Conf]
    denylist: Callable[[], Sequence[str]]
    hooks: Hooks | None = None
    live: Live | None = None
    active_hooks: ActiveHooks | None = None
