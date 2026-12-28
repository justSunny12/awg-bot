"""needs.py — порты модуля devices: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import ByAdmin, Lane, Moving, Relocating
from awgbot.proto.types import Addr4, IfName, WgKey, WgPriv


class Peering(Protocol):
    """Пир на хосте — порт; исполнение — `peers/serves.py::Peering` над операциями модуля
    `peers` (`iface_names`, `iface`, `params(iface).psk`, `occupied`, `put`, `drop`). Отказ службы хоста —
    `kernel.host.HostRefused` (клиенту — `unavailable{via: "core", op, code, why, detail}`)."""

    def lanes(self) -> list[Lane]:
        """Интерфейсы устройств: основной первым, затем интерфейс окна переезда, пока он есть. Мгновенно:
        служба хоста не спрашивается."""

    def prefix(self, iface: IfName) -> str:
        """Первые три октета подсети пользователей интерфейса («10.8.1») — выдаче адреса: со слов службы
        хоста, её отказ — по настройкам. Интерфейса уже нет — `failed{why: no_iface}`."""

    def psk(self, iface: IfName) -> WgPriv:
        """Общий ключ интерфейса — новому пиру."""

    def occupied(self, iface: IfName) -> list[Addr4]:
        """Адреса, занятые пирами конфига (в том числе теми, кого в базе нет)."""

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        """Поставить пир; `False` — такой уже стоит. Прежний основной после переезда (новые пиры на нём не
        рождаются) — `failed{why: no_iface}`."""

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        """Снять пир; `False` — не было, а также на прежнем основном (служба хоста о нём не спрашивается: его
        гасят целиком)."""


class Lifecycle(Protocol):
    """Строки других модулей по устройству — порт: так снятие устройства стирает всё связанное с
    ним, как прежний каскад базы. Место порта — перечень исполнений (`Bind[tuple[Lifecycle, ...]]`
    конструктора), в порядке слоёв: каждый модуль, у которого есть строки решений по устройству
    (`blocks/serves.py`, `traffic/serves.py`, `slots/serves.py`, `routing/serves.py`); строки, которым
    владелец назначил каскад внешнего ключа (базы опроса трафика;
    строка счётчиков, которую завёл опрос; когорта переезда — по прежнему правилу), уходят с записью
    сами. Все методы зовутся в транзакции записи устройства.
    Исполнение не отказывает из-за того, что у него есть данные по записи: `device_leaving` их
    убирает (с архивом, где он положен); сбой исполнения откатывает запись целиком."""

    def device_born(self, device: DeviceId, profile: ProfileId) -> None:
        """Запись заведена (новое устройство или двойник): что положено ей от владельца —
        записать сразу (причины блокировки профиля)."""

    def device_moved(self, device: DeviceId, donor: ProfileId, why: Moving) -> None:
        """Владелец записи сменился (`donor` — прежний): свои строки — по новому владельцу."""

    def device_leaving(self, device: DeviceId, archive: bool) -> None:
        """Запись снимается (пир уже снят): свои строки по ней — в архив и прочь. `archive=False` —
        устройства не было (пир не встал, откат составного действия — `discard`): строки прочь без
        архива."""

    def slot_left(self, device: DeviceId) -> None:
        """Запись вышла из слота шлюза (вторая запись пары — отдельным вызовом); само устройство остаётся."""


class Relocation(Protocol):
    """Окно переезда — порт к модулю переезда (исполнение — `migration/serves.py`)."""

    def state(self) -> Relocating: ...

    def twin(self, device: DeviceId) -> DeviceId:
        """Родить двойника новому устройству (есть — он); отказ — `ApiError` переезда."""


class Reserved(Protocol):
    """Адреса, которые нельзя выдать, хотя записи с ними нет, — порт к слотам (адреса, которым
    ещё доверяют шлюзы; исполнение — `slots/serves.py` над `slots.trusted_addresses`)."""

    def __call__(self) -> set[Addr4]: ...


class Blocking(Protocol):
    """Блокировки глазами передачи и входа в слот шлюза — порт к блокировкам (исполнение — `blocks/serves.py`).
    Зовётся в транзакции записи устройства: блокировка, поставленная рядом, ждёт её конца."""

    def by_admin(self, device: DeviceId) -> ByAdmin | None:
        """Закрыл ли устройство администратор (само или вместе с профилем) и знает ли об этом владелец."""

    def lift_own(self, device: DeviceId) -> None:
        """Снять блокировку, которую поставил сам владелец: с принятым кодом такая блокировка значит «держатель закрыл»,
        и оставшаяся приписалась бы другу. Прочие причины остаются; молча — владелец предупреждён подтверждением."""

    def lift_all(self, device: DeviceId) -> None:
        """Устройство стало шлюзом — снять все причины: шлюз не блокируется ни одной, а закрытый прежде адрес
        остался бы закрытым навсегда (сверка адресов шлюзов не трогает)."""


__all__ = ["Blocking", "Lifecycle", "Peering", "Relocation", "Reserved"]
