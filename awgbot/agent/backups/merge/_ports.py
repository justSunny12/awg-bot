"""_ports.py — часть пакета merge (см. __init__): что слиянию нужно от соседей,
которые ещё в прежнем слое.

Общие для пары имена строк (`PairRows`) — свой номер строки, ссылки на него,
уникальные значения и условие общих строк: их же читают журнал пары и реплика
пакета, и слияние обязано судить о строках так же. Слиянию копии с хостом
(`Ports`) сверх того нужны: место плана (`Site`, см. `plan`), сторожа метки копии
(`Label`), реестр слотовых ключей (`SlotKeys`), аккаунты привязки профилей по
соединению (`Profiles`), разбор и сборка конфига интерфейса AWG по блокам пиров
(`Confs`), биты причин блокировки в масках строк (`Bits`) и прежний слой над
собранной базой — пересчёт сроков (`Pass`). Строки профилей — прежние объекты
строк слоя базы.

Каждая операция — ровно то, что зовёт тело; значения читаются в момент вызова.
Соседей отдаёт вызывающий: слиянию возврата — сборка модуля копий (`Ports.rows`
модуля), слиянию копии — вход `awg-bot restore`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence, TypedDict

from awgbot.agent.kernel.state import Con

from ..plan import Site

Cond = tuple[str, str] | None          # условие ссылки: (колонка, значение) той же строки
Ref = tuple[str, str, Cond]            # (таблица, колонка, условие)


class PairRows(Protocol):
    """Что операторы всей базы обязаны знать о строках одинаково."""

    @property
    def OWN_ID(self) -> tuple[str, ...]:
        """Таблицы со своим номером строки — в порядке переноса (родитель раньше)."""

    @property
    def REFS(self) -> Mapping[str, tuple[Ref, ...]]:
        """Ссылки на номер: родитель → (таблица, колонка, условие)."""

    @property
    def UNIQUE(self) -> Mapping[str, tuple[tuple[str, ...], ...]]:
        """Уникальные значения (колонка или несколько вместе), за которые спорят стороны."""

    def refs_from(self, table: str) -> list[Ref]:
        """Ссылки из строк таблицы: (родитель, колонка, условие)."""

    def ref_holds(self, cond: Cond, values: Mapping[str, object]) -> bool:
        """Ссылка с условием действует в этой строке."""

    def rows_sql(self, table: str) -> str:
        """Условие общей для пары строки текстом SQL; пусто — общие все строки."""


class Label(Protocol):
    """Метка копии в распакованном каталоге и её сторожа."""

    @property
    def META_NAME(self) -> str:
        """Путь файла метки от корня распакованной копии."""

    def check(self, meta: dict[str, object] | None, *, chat: bool, db: bytes | None) -> str:
        """Пусто — копия годится, иначе причина словами."""

    def copy_base(self, copy_dir: str) -> bytes | None:
        """База распакованной копии байтами — правилу приёма; файла нет — `None`."""


class SlotKeys(Protocol):
    """Реестр слотовых ключей состояния: что восстановление берёт у слота, который
    есть и сейчас."""

    @property
    def CURRENT(self) -> str:
        """Пометка: ключ описывает стоящее на шлюзе — остаётся текущим."""

    @property
    def OFFER(self) -> str:
        """Пометка: данные человека — из копии, предложением шлюзу."""

    @property
    def KEYS(self) -> Mapping[str, object]:
        """Все имена реестра."""

    def names(self, *, merge: str | None = None) -> tuple[str, ...]:
        """Имена реестра по пометке восстановления."""

    def key(self, name: str, slot_id: int) -> str:
        """Ключ состояния слота по имени реестра."""


class Profiles(Protocol):
    def tgs(self, con: Con) -> Mapping[int, tuple[int | None, str]]:
        """{номер профиля: (номер аккаунта привязки или `None`, имя профиля)} — все профили базы `con`."""


class Peer(TypedDict):
    """Блок пира в конфиге интерфейса."""

    pubkey: str | None                 # ключ пира; блок без строки ключа — `None`
    lines: list[str]                   # строки блока как в файле


class Confs(Protocol):
    """Конфиг интерфейса AWG по блокам пиров."""

    def split(self, text: str) -> tuple[str, list[Peer]]:
        """(заголовок — раздел интерфейса как в файле, блоки пиров)."""

    def build(self, header: str, peers: list[Peer]) -> str: ...


@dataclass(frozen=True)
class Bits:
    """Биты причин блокировки в масках строк базы (их знает модуль блокировок)."""

    device_own: int                    # устройство: превышен лимит самого устройства
    device_total: int                  # устройство: исчерпан лимит профиля-владельца
    client_total: int                  # профиль: исчерпан его лимит


class DeviceRow(Protocol):
    """Строка устройства прежнего слоя базы — что читает пересчёт."""

    @property
    def id(self) -> int: ...

    @property
    def is_gateway(self) -> bool: ...

    @property
    def twin_of(self) -> int | None: ...

    @property
    def traffic_limit(self) -> int | None: ...

    @property
    def traffic_rx_month(self) -> int: ...

    @property
    def traffic_tx_month(self) -> int: ...


class Base(Protocol):
    """Слой базы над файлом — чтения и записи строк, которые зовёт пересчёт."""

    def get_state(self, key: str) -> str | None: ...

    def list_clients(self, *, include_service: bool) -> Sequence[Any]:
        """Профили — прежними объектами строк: пересчёт читает номер, состояние
        активации и подписки, аккаунт привязки, лимит и бонус."""

    def list_devices(self, client_id: int, *, all_rows: bool) -> Sequence[DeviceRow]: ...

    def device_mask_apply(self, device_id: int, *, or_bits: int) -> object: ...

    def client_mask_apply(self, client_id: int, *, or_bits: int) -> object: ...

    def add_traffic_notified(self, client_id: int, mark: str) -> object: ...

    def _connection(self) -> Con: ...

    def close(self) -> None: ...


class Pass(Protocol):
    """Прежний слой над файлом базы, собранной слиянием."""

    def open(self, db_path: str) -> Base:
        """Слой базы над файлом."""

    def check_expiry(self, db: Base) -> None:
        """Проход сроков подписок прежнего слоя на этой базе: DROP в ядро не
        ставится (его накладывает restore по списку из итога), уведомления
        выбрасываются."""


@dataclass(frozen=True)
class Ports:
    """Соседи слияния копии с хостом."""

    site: Site
    label: Label
    slotkeys: SlotKeys
    profiles: Profiles
    confs: Confs
    bits: Bits
    legacy: Pass
