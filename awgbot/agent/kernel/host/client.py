"""client.py — вызывающая сторона к службе хоста: один объект на процесс агента.

Берут клиента только стороны хоста модулей (`agent/<модуль>/_host/core.py`; сторож — закрытый
перечень импортёров `kernel.host`). Агент импортирует из службы хоста только договоры
`awgbot.core.<модуль>.api`, `.model`, общий `awgbot/core/model.py` (исход `Ran[H]`: агент решает по
`end`, `how`, `why`, `warns`, вывод не разбирает) и — только вход процесса `agent/main.py` —
`awgbot/core/guest.py` (сборка службы хоста для зоны). Модульного глобала, `use()` и чтения
`config.GUEST` нет: подставной клиент тестам — аргументом (`tests/corekit.core_over`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from awgbot.core.guest import GuestHost

T = TypeVar("T")

CONNECTIONS = 4                       # соединений обычных вызовов


class HostClient:
    """Клиент службы хоста. Перезапуск службы хоста вызов пережидает
    (`proto/transport/patient.py`); частью в привете называет ту, что служба хоста разрешит
    классу процесса по его юниту (класс `agent`)."""

    @classmethod
    def connect(cls, path: str, *, connections: int = CONNECTIONS) -> "HostClient":
        """Над сокетом службы хоста (сервер, шлюз). Сверх `connections` — одно отдельное
        соединение под длинное чтение (`iface.conf_wait`, срок 10 с): ожидание не занимает соединений обычных вызовов."""
        ...

    @classmethod
    def local(cls, guest: "GuestHost") -> "HostClient":
        """Над сборкой службы хоста для зоны — гостевой экземпляр (`core/guest.py::build`): те
        же договоры `iface`, `fw`, `host`, `route` в своём процессе, без сокета. Модуля службы
        хоста нет в сборке зоны — `HostRefused(denied{why: class})`. Сторона хоста модуля агента
        у гостя та же, что у сервера."""
        ...

    def of(self, module: str, api: type[T]) -> T:
        """Договор модуля службы хоста (`awgbot.core.<модуль>.api.Api`): заглушка по сокету
        либо исполнитель сборки зоны. Отказ любого вызова — `HostRefused`."""
        ...

    def waiting(self, module: str, api: type[T]) -> T:
        """То же по отдельному соединению длинного чтения (у процесса — один такой вызов за раз:
        его держит долгая задача стороны хоста `peers`)."""
        ...

    def close(self) -> None: ...


__all__ = ["CONNECTIONS", "HostClient"]
