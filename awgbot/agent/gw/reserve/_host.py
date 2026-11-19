"""_host.py — сторона хоста gw.reserve: линк к резерву, зонды кворума, сокеты, которые процессу агента открывает
служба хоста.

Отказ службы хоста — `kernel.host.HostRefused` как есть: тело решает, что он значит («не узнать» — поле `None`, отказ
подъёма — повтор тактом). Исход исполнителя — `core.model.Ran`: решения — по `end`, `how`, `why`, вывод скриптов агент не
разбирает. Исполнение — `Core` над клиентом службы хоста; тестам — по протоколу `Host`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.kernel.host import HostClient
from awgbot.agent.wire.quorum.words import DEFAULT_PORT
from awgbot.core.link import api as link_api
from awgbot.core.link.model import Conf, RsvPutHow, RsvPutStep, RsvState, RsvTgHow, RsvUpHow, Transfer
from awgbot.core.model import Ran
from awgbot.core.net import api as net_api
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.model import Probe, QuoEnv, QuoHow, QuoState, QuoUpHow
from awgbot.proto.types import Addr4, Fd, IfName, Net4, Port

# сторона зондов шлюза: каталог конфигов и пространство служба хоста знает по роли; своего ответчика у шлюза нет —
# порт среды — умолчание (порт ответчика линии идёт аргументом `quo_up`)
QUO_ENV: Final = QuoEnv("gateway", Port(DEFAULT_PORT))


class Host(Protocol):
    def rsv_state(self) -> RsvState:
        """Линк к резерву со слов хоста без запуска скрипта (`link.gw_rsv_state`)."""
        ...

    def rsv_transfer(self) -> Transfer:
        """Счётчики линка к резерву (`link.gw_rsv_transfer`)."""
        ...

    def rsv_up(self, conf: Conf, admin_ips: tuple[Addr4, ...]) -> Ran[RsvUpHow]:
        """Поднять линк к резерву по конфигу (`link.gw_rsv_up`, скрипт)."""
        ...

    def rsv_put(self, step: RsvPutStep, sources: tuple[Net4, ...] = ()) -> Ran[RsvPutHow]:
        """Пересылка открыть/закрыть, линк снять (`link.gw_rsv_put`, скрипт)."""
        ...

    def rsv_tg(self, on: bool) -> Ran[RsvTgHow]:
        """Выход Bot API части бота через линк к резерву (`link.gw_rsv_tg`, скрипт)."""
        ...

    def quo_state(self) -> QuoState:
        """Зонды кворума шлюза (`zone.quo_state`)."""
        ...

    def quo_up(self, name: IfName, probe: Probe, port: Port | None) -> Ran[QuoUpHow]:
        """Поднять или обновить зонд (`zone.quo_up`)."""
        ...

    def quo_down(self, name: IfName) -> Ran[QuoHow]:
        """Снять зонд (`zone.quo_down`)."""
        ...

    def quo_wipe(self) -> Ran[QuoHow]:
        """Все зонды и пространство — прочь (`zone.quo_wipe`)."""
        ...

    def probe_socket(self, addr: Addr4) -> Fd:
        """UDP-сокет зонда в пространстве зондов на своём адресе зонда (`net.socket(quo_probe)`)."""
        ...

    def uplink_socket(self, iface: IfName) -> Fd:
        """UDP-сокет через интерфейс аплинка без своего адреса (`net.socket(uplink_dns)`): проба аплинка во время
        обхода Telegram."""
        ...


class Core:
    """`Host` над клиентом службы хоста."""

    def __init__(self, host: HostClient) -> None:
        self._link: Final = host.of("link", link_api.Api)
        self._zone: Final = host.of("zone", zone_api.Api)
        self._net: Final = host.of("net", net_api.Api)

    def rsv_state(self) -> RsvState:
        return self._link.gw_rsv_state()

    def rsv_transfer(self) -> Transfer:
        return self._link.gw_rsv_transfer()

    def rsv_up(self, conf: Conf, admin_ips: tuple[Addr4, ...]) -> Ran[RsvUpHow]:
        return self._link.gw_rsv_up(conf, admin_ips)

    def rsv_put(self, step: RsvPutStep, sources: tuple[Net4, ...] = ()) -> Ran[RsvPutHow]:
        return self._link.gw_rsv_put(step, sources)

    def rsv_tg(self, on: bool) -> Ran[RsvTgHow]:
        return self._link.gw_rsv_tg(on)

    def quo_state(self) -> QuoState:
        return self._zone.quo_state(QUO_ENV)

    def quo_up(self, name: IfName, probe: Probe, port: Port | None) -> Ran[QuoUpHow]:
        return self._zone.quo_up(QUO_ENV, name, probe, port)

    def quo_down(self, name: IfName) -> Ran[QuoHow]:
        return self._zone.quo_down(QUO_ENV, name)

    def quo_wipe(self) -> Ran[QuoHow]:
        return self._zone.quo_wipe(QUO_ENV)

    def probe_socket(self, addr: Addr4) -> Fd:
        return self._net.socket("quo_probe", addr=addr)

    def uplink_socket(self, iface: IfName) -> Fd:
        return self._net.socket("uplink_dns", iface=iface)


__all__ = ["Core", "Host", "QUO_ENV"]
