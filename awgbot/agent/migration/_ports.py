"""_ports.py — что переезду нужно от соседей, которые ещё в прежнем слое.

Устройства и когорта (`Devices`), пиры интерфейсов (`Peers`), адрес в ядре
(`Gate`), резолвер пользователей (`Resolver`), SSH-доступ (`SshAccess`), слоты
шлюзов (`Slots`), резерв (`Reserve`), поколение ядра AWG (`Generation`), служба
хоста и конфиги интерфейсов на диске (`Host`), настройки установки (`Setup`) и
шаги самого переезда, которые прежний слой даёт подменить на своём экземпляре
(`Hooks`).

Каждая операция — ровно то, что зовёт тело; настройки и подмены читаются в момент
вызова. Строки устройств и профилей — прежние объекты строк. Отказ фасада хоста,
который тело ловит, приходит исключением модуля с теми же словами; отказ, который
уходил вызывающему, — исключением фасада как есть.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Protocol, Sequence

Rec = dict[str, Any]


class HostError(Exception):
    """Фасад хоста отказал там, где тело это ловит (пир не снят, адрес не закрыт,
    интерфейс не опрошен или не погашен). Текст — слова отказа фасада."""


class IfaceFailed(HostError):
    """Второй интерфейс не поднят: служба хоста отказала словами."""


class ScriptFailed(IfaceFailed):
    """Второй интерфейс не поднят: скрипт установщика отказал, текст — его вывод."""


class Conflict(Exception):
    """База не приняла строку двойника (отказ уникальности). `cause` — исходный отказ
    базы: по нему резерв узнаёт свой отказ следования."""

    def __init__(self, text: str, cause: BaseException) -> None:
        super().__init__(text)
        self.cause = cause


class Devices(Protocol):
    """Устройства, профили и когорта — прежний слой базы."""

    def service_client_id(self) -> Any: ...

    def all(self) -> Sequence[Any]:
        """Все устройства, обе стороны пар."""

    def of_profile(self, profile: int) -> Sequence[Any]:
        """Видимые устройства профиля."""

    def device(self, device: int) -> Any: ...

    def client(self, profile: int) -> Any: ...

    def cohort_ids(self) -> set[int]: ...

    def cohort_set(self, ids: list[int]) -> None: ...

    def cohort_clear(self) -> None: ...

    def twins_by_origin(self) -> dict[int, int]: ...

    def twin_duplicates(self) -> dict[int, list[int]]: ...

    def ensure_twin_unique(self) -> None: ...

    def pending_twins(self) -> Sequence[Any]: ...

    def claim_first_handshake(self, device: int, ts: Any) -> bool: ...

    def allocate_ip(self, *, subnet_prefix: str, occupied_extra: Any, start_host: int, end_host: Any) -> str: ...

    def create_twin(self, profile: int, name: str, public_key: str, psk: str, address: str, *, private_key: str,
                    traffic_limit: Any, iface: str, twin_of: int, block_reason: int) -> int:
        """Строка двойника; отказ уникальности — `Conflict`."""

    def update(self, device: int, **fields: Any) -> None: ...

    def delete(self, device: int, archive_reason: str | None) -> None: ...

    def set_holder(self, device: int, holder: Any) -> None: ...

    def move_friend(self, source: int, target: int) -> None: ...

    def merge_traffic(self, source: int, target: int) -> None: ...

    def transaction(self) -> ContextManager[Any]: ...


class Peers(Protocol):
    """Пиры интерфейсов AWG — служба хоста."""

    def mutation_lock(self) -> ContextManager[Any]:
        """Замок мутаций пиров — тот же, под которым выдаются устройства."""

    def iface_of(self, raw: Any) -> str: ...

    def occupied(self, iface: str) -> Any: ...

    def keypair(self) -> tuple[str, str]: ...

    def psk(self, iface: str) -> str:
        """Ключ интерфейса; отказ — исключением фасада как есть."""

    def server_params(self, iface: str) -> Rec:
        """Параметры интерфейса; отказ — `HostError`."""

    def add(self, public_key: str, psk: str, address: str, iface: str) -> None:
        """Отказ — исключением фасада как есть."""

    def remove(self, public_key: str, iface: str) -> None:
        """Отказ — `HostError`."""

    def dump(self, iface: str) -> Sequence[Rec]:
        """Пиры интерфейса с рукопожатиями; отказ — `HostError`."""


class Gate(Protocol):
    """Адрес в ядре — служба хоста; отказ — `HostError`."""

    def close(self, address: str) -> None: ...

    def open(self, address: str) -> None: ...


class Resolver(Protocol):
    def on_start(self, prefix: str) -> Any: ...

    def on_cancel(self) -> Any: ...

    def on_promote(self, prefix: str) -> Any: ...


class SshAccess(Protocol):
    def reconcile(self) -> Any: ...


class Slots(Protocol):
    """Слот шлюза, чья строка — исходное устройство пары."""

    def by_device(self, device: int) -> Any: ...

    def move(self, slot: int, device: int) -> None: ...

    def device_moved(self, slot: int, old_public_key: str, new_public_key: str) -> None:
        """Удержание настроек шлюза — за новым ключом; соседа нет — ничего."""


class Reserve(Protocol):
    def refuse_if_away(self) -> None:
        """Отказ, пока пользователи на резерве; резерва нет — ничего."""

    def away(self) -> bool:
        """Мои пользователи у второго сервера пары (иначе отказ `refuse_if_away` —
        оттого, что у меня его пользователи)."""

    def peer(self) -> str:
        """Имя второго сервера пары — для слов отказа резерва; пары нет — пусто."""

    def refusal(self, error: BaseException) -> BaseException | None:
        """Отказ следования по отказу базы; не он или резерва нет — `None`."""


class Generation(Protocol):
    """Поколение ядра AWG — файл поколения прежнего фасада."""

    def target(self) -> int: ...

    def applied(self) -> int: ...

    def protocol_id(self) -> str: ...

    def write_state(self, **fields: int) -> None: ...


class Host(Protocol):
    """Служба хоста и конфиги интерфейсов на диске."""

    def define(self, iface: str, prefix: str, port: int | None) -> str:
        """Поднять интерфейс; отказ — `ScriptFailed` или `IfaceFailed`."""

    def retire(self, iface: str) -> None:
        """Опустить и снять с автозагрузки; отказ — `HostError`."""

    def awg_prune(self) -> tuple[bool, str]: ...

    def conf_names(self, conf_dir: str) -> set[str] | None:
        """Имена интерфейсов по конфигам каталога; каталога нет — `None`."""

    def conf_texts(self, conf_dir: str) -> str:
        """Все конфиги каталога одной строкой (что прочиталось до отказа чтения)."""

    def conf_unlink(self, conf_dir: str, iface: str) -> None:
        """Убрать конфиг интерфейса; отказ — `OSError`."""


class Setup(Protocol):
    """Настройки установки — читаются при каждом обращении."""

    def migration_interface(self) -> str: ...

    def migration_subnet_prefix(self) -> str: ...

    def awg_dir(self) -> str: ...

    def awg_interface(self) -> str: ...

    def subnet_prefix(self) -> str: ...

    def server_port(self) -> Any: ...

    def ip_host_start(self) -> Any: ...

    def ip_host_end(self) -> Any: ...

    def set_value(self, key: str, value: Any) -> Any: ...

    def get_int(self, key: str, default: int) -> int: ...

    def guest(self) -> bool:
        """Это гостевой экземпляр второго сервера."""


class Hooks(Protocol):
    """Шаги переезда, которые прежний слой даёт подменить на своём экземпляре."""

    def available(self) -> bool: ...

    def running(self) -> bool: ...

    def blocked_reason(self) -> str: ...

    def retire_interface(self, iface: str) -> None: ...

    def prune_old_kernel_builds(self) -> None: ...

    def promote(self) -> str: ...


def _nobody(profile: int | None) -> int:
    return 0


@dataclass(frozen=True)
class Ports:
    """`participant` — участник профиля (0 — профиля нет или он ничей): адресат
    поздравления с переездом; не назван — поздравлять некого."""
    devices: Devices
    peers: Peers
    gate: Gate
    resolver: Resolver
    sshaccess: SshAccess
    slots: Slots
    reserve: Reserve
    generation: Generation
    host: Host
    setup: Setup
    hooks: Hooks
    participant: Callable[[int | None], int] = _nobody
