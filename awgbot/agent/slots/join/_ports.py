"""_ports.py — что сопряжению шлюза нужно от соседей, которые ещё в прежнем слое.

Каждая операция — ровно то, что зовёт тело; переедут соседи (строки слотов,
смена ключей, канал, устройства) — порт заменится их договором в сборке.
Строки слотов и устройств — прежние объекты строк: тело читает у них только
названные здесь поля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol, Sequence

Rec = dict[str, Any]


class PolicyError(Exception):
    """Обвязка маршрута слота на хосте отказала (политика, самопроверка): тело пишет
    это в журнал и идёт дальше. Текст — слова отказа обвязки."""


class Gw(Protocol):
    """Строка слота."""
    @property
    def id(self) -> int: ...
    @property
    def device_id(self) -> int: ...
    @property
    def link_if(self) -> str: ...
    @property
    def link_port(self) -> int: ...
    @property
    def link_cidr(self) -> str: ...


class Dev(Protocol):
    """Строка устройства."""
    @property
    def id(self) -> int: ...
    @property
    def client_id(self) -> int: ...
    @property
    def name(self) -> str: ...
    @property
    def private_key(self) -> str | None: ...
    @property
    def routing_on(self) -> bool: ...


class Profile(Protocol):
    @property
    def id(self) -> int: ...


class Made(Protocol):
    """Итог заведения устройства."""
    @property
    def device_id(self) -> int: ...


class Release(Protocol):
    @property
    def tag(self) -> str: ...


class Devices(Protocol):
    def get(self, device: int) -> Dev | None: ...

    def add(self, profile: int, name: str) -> Made: ...

    def remove(self, device: int) -> object: ...


class Identity(Protocol):
    def admin(self) -> Profile | None:
        """Профиль администратора; `None` — ещё не создан."""


class Host(Protocol):
    """Хост и файлы линка. Отказ скрипта линка и сборки токена — `ServiceError` со словами."""

    def link_script(self, mode: str, env: Rec) -> None: ...

    def drop_policy(self, slot: int, link_if: str) -> None:
        """Снять политику маршрута слота; отказ — `PolicyError`."""

    def invalidate_self_check(self) -> None:
        """Самопроверка обвязки — заново; отказ — `PolicyError`."""

    def peer_endpoint(self, link_if: str) -> str | None:
        """Адрес, с которого шлюз пришёл на линк (по рукопожатию)."""

    def token(self, slot: Any, join_id: str, *, version: str = "", expires: str = "") -> str:
        """Токен подключения из конфигов линка на ключах токена."""

    def stamped(self, link_if: str) -> bool:
        """В конфиге линка штамп «сопряжение» (карантин)."""


class Slots(Protocol):
    """Остальной модуль слотов, пока он в прежнем слое."""

    def gateway(self, slot: int) -> Gw | None: ...

    def gateways(self) -> Sequence[Gw]: ...

    def by_device(self, device: int) -> Gw | None: ...

    def update(self, slot: int, *, device_id: int) -> None: ...

    def delete(self, slot: int) -> None: ...

    def env(self, slot: Any) -> Rec:
        """Окружение скрипта линка для строки слота или слота без строки."""

    def rekey(self, slot: int) -> Rec:
        """Смена ключей линка слота (пусто — не идёт)."""

    def rekey_abort(self, slot: Any) -> None: ...

    def rekey_stage(self, slot: int, *, auto: str) -> None: ...

    def rekey_next_body(self, slot: int) -> Rec | None: ...

    def link_forget(self, slot: int) -> None:
        """Снимок, сессия и документ прежней установки слота — прочь."""

    def snapshot(self, slot: int) -> Rec | None: ...

    def firewall_refresh(self, strict: bool = False) -> None:
        """Перерисовать файервол сервера; `strict` — отказ исключением `ServiceError`."""

    def ensure_policy(self) -> None:
        """Политики маршрута слотов — как должны быть; отказ — `PolicyError`."""

    def channel_touch(self) -> None:
        """Документ каналу — заново (подсети соседей)."""

    def name(self, gw: Gw) -> str: ...

    def slot_add(self, device: int, link_if: str, port: int, cidr: str, *, slot: int) -> None: ...

    def device_replace(self, slot: int, device: int) -> None: ...

    def set_routing_device(self, device: int, on: bool) -> None: ...

    def slot_forget(self, slot: int) -> None: ...

    def bot_token(self, slot: int) -> str | None: ...

    def bot_identity(self, slot: int) -> Rec | None: ...

    def token_mark(self, slot: int, token: str) -> None:
        """Отметка «этот токен бота едет шлюзу разделом документа»."""

    def bot_choice(self, slot: int, off: bool) -> None:
        """Решение администратора о боте шлюза слота: `off` — шлюз без бота (токен слота
        уходит с сервера); иначе решение «без бота» снимается."""


class Fleet(Protocol):
    """Набор обновлений сервера и шлюзов."""

    def running(self) -> bool: ...

    def gw_target(self) -> Release | None: ...

    def releases(self) -> Sequence[object] | None: ...

    def server_release_build(self) -> bool: ...


class Hooks(Protocol):
    """Шаги тела, которые прежний слой даёт подменить на своём экземпляре: тело зовёт
    их через этот порт, а прежний метод с тем же именем — тело модуля напрямую."""

    def all(self) -> list[Rec]: ...

    def next_slot(self) -> tuple[int, str, int, str]: ...

    def kit(self) -> bool: ...

    def new_id(self) -> str: ...


class Listener(Protocol):
    """Слушатель канала процесса: шаги сессии сопряжения, которые операции договора делают сами (прежде
    их делал экран после операции). Зовутся из потока исполнителя операции; слушателя нет или он не
    ответил в срок — шаг не сделан, тело идёт дальше (так было и у экрана без поднятого слушателя)."""

    def wrong(self, slot: int, left: int) -> None:
        """Шлюзу живой сессии — «код не совпал» с числом оставшихся попыток."""

    def accepted(self, slot: int) -> None:
        """Код верный: живой сессии — секреты (`join_ok`) и новые ключи линка."""

    def refused(self, slot: int, why: str) -> None:
        """Шлюзу живой сессии — отказ с причиной; сессия сопряжения закрывается."""

    def ensure(self) -> None:
        """Слушатель процесса после новой заявки — поднять или перевесить (адрес линка заявки); не ждёт."""

    def rebind(self) -> None:
        """Слушатели по адресам линков после возврата — адрес закрытой заявки прочь."""


@dataclass(frozen=True)
class Conf:
    """Настройки установки — как записаны (числа приводит тело, там же, где прежде)."""
    gateways_max: int
    link_ports: Sequence[int]
    link_cidrs: Sequence[str]
    gw_interface: str
    lan_slots: int                                       # слотов в пространстве адресов локальных сетей
    updates_repo: str
    installed_version: str
    admin_id: int
    server_bot: str                                      # имя бота сервера AWG
    guest: bool                                          # это гостевой экземпляр второго сервера
    admin: Sequence[Rec] = ()                            # описатель администратора: его привязки, основная первой
    adapters: Sequence[Rec] = ()                         # адаптеры сервера `{"p", "handle", "name"}`; пусто — бота нет


@dataclass(frozen=True)
class Ports:
    """`hooks` не названы — тело зовёт свои шаги само; `listener` не назван — слушателя канала нет."""
    devices: Devices
    identity: Identity
    host: Host
    slots: Slots
    fleet: Fleet
    conf: Callable[[], Conf]
    hooks: Hooks | None = None
    listener: Listener | None = None
