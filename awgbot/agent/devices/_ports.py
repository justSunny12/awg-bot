"""ports.py — что модулю devices нужно от службы хоста и соседей, которые ещё не
переехали: узкие порты, их отдаёт сборка (`Ports`).

Отказ службы хоста порт отдаёт исключением `Refused` с её ответом — модуль
решает, что это значит для операции. Запись, которую база не приняла, — `Taken`:
адрес или ключ заняты, либо решения сейчас пишет второй сервер пары (тогда в
`refused` — отказ, которым о нём говорит прежний слой).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, ContextManager, Final, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.identity.model import ParticipantId
from awgbot.agent.users.model import DeviceLimit, Name, Owned, Profile
from awgbot.proto.types import Addr4, Bytes, IfName, WgKey


class Refused(Exception):
    """Служба хоста не выполнила просьбу порта; текст — её ответ."""


class Taken(Exception):
    """База не приняла запись устройства. `refused` — отказ прежнего слоя, если
    решения сейчас пишет второй сервер пары; `None` — адрес или ключ заняты."""

    def __init__(self, text: str, refused: Exception | None = None) -> None:
        super().__init__(text)
        self.refused: Final = refused


class Host(Protocol):
    """Пиры интерфейсов — служба хоста."""

    def keypair(self) -> tuple[WgKey, WgKey]:
        """Новая пара ключей: (закрытый, открытый)."""

    def psk(self) -> WgKey:
        """Общий ключ основного интерфейса — для нового пира."""

    def occupied(self) -> set[Addr4]:
        """Адреса пиров живого конфига основного интерфейса, в том числе тех, кого в базе нет."""

    def iface(self, raw: str) -> IfName:
        """Имя интерфейса записи: пустое в базе — основной (он может смениться)."""

    def peer_add(self, public_key: WgKey, preshared_key: WgKey, address: Addr4, iface: IfName | None = None) -> None:
        """Поставить пир; `iface` не назван — на основной интерфейс. Отказ — `Refused`."""

    def peer_remove(self, public_key: WgKey, iface: IfName) -> None:
        """Снять пир с интерфейса. Отказ — `Refused`."""

    def block(self, address: Addr4) -> None:
        """Закрыть адрес в ядре (повтор — без изменений). Отказ — `Refused`."""

    def unblock(self, address: Addr4) -> None:
        """Снять блокировку адреса в ядре. Отказ — `Refused`."""


class Mutations(Protocol):
    """Замок правок конфигов интерфейсов — один на всех, кто их правит."""

    def lock(self) -> ContextManager[None]:
        """Адрес, запись и пир нового устройства — под ним: иначе два добавления
        разом получили бы один адрес, а правка конфига потеряла бы пир."""


class Rows(Protocol):
    """Запись устройства вместе со строкой его счётчиков (модуль трафика)."""

    def new(self, profile: ProfileId, name: str, public_key: WgKey, preshared_key: WgKey, address: Addr4,
            private_key: WgKey | None, iface: str, blocked: int = 0) -> DeviceId:
        """Завести запись и строку счётчиков одной транзакцией; `blocked` — маска
        причин, с которой запись рождается. Не принята — `Taken`."""

    def rebase(self, device: DeviceId) -> None:
        """Пир записи пересоздан с новыми ключами — счётчики ядра у него с нуля:
        база дельты трафика тоже с нуля (иначе объём после пересоздания терялся бы
        на величину прежней базы). Внутри транзакции вызывающего."""

    def drop(self, device: DeviceId, reason: str | None) -> None:
        """Убрать запись (строка счётчиков уходит с ней). `reason` — причина архива:
        снимок и эпизод передачи — в историю; `None` — без архива (откат)."""


class Gateways(Protocol):
    """Слоты шлюзов — модуль слотов."""

    def devices(self) -> set[DeviceId]:
        """Устройства, стоящие в слотах (двойник такого — тоже в слоте)."""

    def trusted(self) -> set[Addr4]:
        """Адреса, которым ещё доверяют шлюзы: их нельзя выдать новому устройству."""


class Migration(Protocol):
    """Переезд на новый интерфейс — модуль переезда."""

    def running(self) -> bool:
        """Окно переезда открыто: новое устройство заводится парой."""

    def visible(self) -> bool:
        """Какой записью пары жить спискам: `True` — новой (идёт переезд)."""

    def restart_pending(self) -> bool:
        """Переезд завершён и ждёт перезапуска: настройки ещё от погашенного интерфейса."""

    def twin(self, device: DeviceId) -> DeviceId:
        """Родить двойника устройству (есть — он); не родился — исключение."""


class Routing(Protocol):
    """Доступ через шлюзы — модуль маршрутизации."""

    def sync(self) -> None:
        """Сверить наборы адресов с флагами устройств."""


class Users(Protocol):
    """Профили — порт к модулю профилей (подмножество его договора)."""

    def get(self, profile: ProfileId) -> Profile: ...

    def service(self) -> ProfileId: ...

    def of_participant(self, participant: ParticipantId) -> Owned: ...

    def holder_ensure(self, participant: ParticipantId, name: Name) -> Profile: ...

    def limit_put(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool = False,
                  plain: bool = False) -> Profile: ...


# Предел трафика устройства — операция `limit_device_put` модуля трафика: её отдаёт сборка
LimitPut = Callable[[DeviceId, Bytes], object]


class Blocks(Protocol):
    """Причины блокировки — порт к модулю блокировок."""

    def device_inherit(self, device: DeviceId) -> list[Reason]: ...

    def owed(self, profile: ProfileId) -> list[Reason]: ...

    def device_moved(self, device: DeviceId, donor: list[Reason]) -> list[Reason]: ...


@dataclass(frozen=True)
class Pool:
    """Пул адресов основного интерфейса: `<prefix>.<start>` … `<prefix>.<end>`."""
    prefix: str
    start: int
    end: int


def _nothing() -> None:
    return None


@dataclass(frozen=True)
class Ports:
    """`pool` — пул адресов, читается при каждом добавлении; `unknown` — имя записи
    пира, которого сервер не заводил (его видит администратор). `admin_added` — у
    профиля администратора новое устройство: SSH к хосту из туннеля и записи
    резолвера администратора (SMB в туннеле) — сразу, а не с ближайшего такта:
    человек импортирует конфиг и подключается в ту же минуту (их модули —
    файервол и слоты — ещё у прежнего слоя)."""
    host: Host
    mutations: Mutations
    rows: Rows
    gateways: Gateways
    migration: Migration
    routing: Routing
    pool: Callable[[], Pool]
    unknown: Callable[[Addr4], str]
    admin_added: Callable[[], None] = _nothing
