"""_host — сторона хоста модуля gw.sshaccess: sshd шлюза (`host.*`), файл `firewall.env` и наборы с динамикой
таблицы обвязки (`fw.gw_local`, `fw.gw_local_put`, `fw.gw_set_put`), локальная сеть внешнего интерфейса
(`route.default_route`, `route.link_routes`, `route.link_routes6`), вторые владельцы правил (`host.fw_rivals`).

Чтения отвечают, что на хосте по факту; отказ службы хоста — `kernel.host.HostRefused` как есть: «не узнать» —
не «sshd не запущен», не «владельца нет», не «подсети нет». Смена порта sshd — задание службы хоста
(`host.sshd_port_put` → ожидание итога → `host.port_put_result`). Исполнение — `core.Core` над клиентом службы
хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.fw.model import GwDynSet, GwLocal
from awgbot.core.host.model import PortHolder, PortPut, Rivals, SshdOwner
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran


class Host(Protocol):
    def listening(self) -> Sequence[int]:
        """Порты, которые sshd слушает сейчас, по возрастанию; пусто — sshd не запущен."""
        ...

    def owner(self) -> SshdOwner:
        """Владелец конфига sshd."""
        ...

    def omv_rules(self) -> int:
        """Сколько правил файервола задано в OMV."""
        ...

    def port_busy(self, port: int) -> PortHolder | None:
        """Кто слушает порт; `None` — свободен."""
        ...

    def port_put(self, port: int) -> tuple[Ran[JobHow], PortPut | None]:
        """Перевести sshd на порт заданием и дождаться итога; данные итога — когда задание не удалось
        (`None` — их не прочитать)."""
        ...

    def rivals(self) -> Rivals:
        """Вторые владельцы правил файервола."""
        ...

    def local(self) -> GwLocal:
        """`firewall.env` как записан (ключа нет — поле `None`)."""
        ...

    def local_put(self, patch: GwLocal) -> bool:
        """Записать названные поля `firewall.env`; ответ — менялся ли файл."""
        ...

    def set_put(self, name: GwDynSet, elems: Sequence[str]) -> bool:
        """Набор с динамикой таблицы обвязки — состав целиком; ответ — менялось ли в ядре."""
        ...

    def default_dev(self) -> str | None:
        """Интерфейс маршрута по умолчанию — внешний интерфейс шлюза; маршрута нет — `None`. Операция обвязки
        (`route.default_route`) читается здесь напрямую, потому что `gw.host.Plumbing` интерфейс локальной сети не
        называет."""
        ...

    def link_routes(self, dev: str) -> Sequence[str]:
        """Подсети IPv4 маршрутов `scope link` интерфейса."""
        ...

    def link_routes6(self, dev: str) -> Sequence[str]:
        """Префиксы IPv6 сегмента интерфейса."""
        ...


__all__ = ["Host"]
