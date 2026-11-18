"""api.py — договор модуля configs: конфиг устройства и адреса сервера.

Конфиг устройства нигде не хранится — производное: собирается заново при каждом запросе (конфиг интерфейса сервера —
тоже производное, его пересборку ведёт служба хоста по операциям `peers`) — из ключей устройства и нынешних параметров того интерфейса, на котором
стоит его пир: у двойника переезда свои порт, ключ сервера, обфускация, резолвер и идентификатор протокола (порт
`Generation`). Устройствам профиля администратора (кроме стоящих в слотах шлюзов) в конфиг идут резолвер
администратора, если он поставлен и отвечает (`resolver.admin`), и пространство адресов локальных сетей шлюзов (порт
`Lan`). Сети и `/32` резолвера дописываются к `AllowedIPs`, только если база их не покрывает.

Адреса сервера — настройки этого модуля: `app.network.server_host` (адрес для пользователей; уходит в конфиги и
ссылки) и `app.network.self_host` (свой непереключаемый адрес — линкам шлюзов и паре). Модули выше читают их
операциями ниже; об изменении узнают пробуждением своего такта (`Job.wake` с `configs`: правка настройки модуля —
«запись модуля»).

Модуль объявляет ядру (`configs/build.py` → `Built`): проверки настроек `app.network.server_host`,
`app.client_config.server_name`. Тактов, событий и стороны хоста нет.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import HANDS, DeviceId, internal, rule
from awgbot.agent.configs.model import Config, Host, Keepalive, ProtocolId, ServerName
from awgbot.proto.ops import act, read
from awgbot.proto.types import IfName, Net4


class Lan(Protocol):
    """Порт у configs; привязка — `slots`. Пространство адресов локальных сетей в туннеле: конфиг собирается в одном
    чтении — событием не снять."""

    def nets(self) -> list[Net4]:
        """Сети пространства; пусто — адреса в туннеле выключены или пространство неисправно."""


class Generation(Protocol):
    """Порт у configs; привязка — `migration` (`migration/serves.py`)."""

    def protocol_id(self, iface: IfName) -> ProtocolId | None:
        """Идентификатор протокола для пиров этого интерфейса; `None` — как у установки (`app.awg.protocol_id`)."""


class Api(Protocol):
    @read(secret=True)
    @rule(HANDS, owning="device", arg="device")
    def of_device(self, device: DeviceId) -> Config:
        """Конфиг устройства — человеку. Ключи устройства — `devices.secret`; открытый ключ сервера, общий ключ
        (`PresharedKey`), порт и параметры протокола — интерфейса пира (`peers.params(iface)`): общий ключ один на
        интерфейс, как у пира в модели службы хоста. Нет устройства — `failed{why: no_device}`; стоит в слоте шлюза —
        `failed{why: gateway}`; закрытого ключа у сервера нет — `failed{why: no_key}`, на гостевом экземпляре —
        `failed{why: later}`. Ходит к службе хоста (параметры интерфейса — из памяти `peers`)."""

    @read(secret=True)
    @internal
    def of_gateway(self, device: DeviceId) -> Config:
        """Конфиг устройства в слоте шлюза — разделу `uplink` документа шлюза (ключи линка к нему добавляют слоты):
        человеку он не выдаётся. Текст — уже в форме аплинка шлюза: без строки `DNS` (иначе resolvconf шлюза увёл
        бы в туннель DNS всей машины) и с `Table = off` (маршрутами шлюза правит политика по метке); ссылка `vpn://`
        — как у устройства. Отказы те же, кроме `gateway`."""

    @read
    @internal
    def server_host(self) -> Host:
        """Адрес сервера для пользователей (`app.network.server_host`); пусто — не задан. Мгновенная."""

    @read
    @internal
    def own_host(self) -> Host:
        """Собственный адрес сервера — линкам шлюзов и линку пары: `app.network.self_host`, если задан и похож на
        адрес, иначе адрес для пользователей; пусто — не задан ни один. Мгновенная."""

    @read
    @internal
    def server_name(self) -> ServerName:
        """Имя сервера в приложении (`app.client_config.server_name`). Мгновенная."""

    @read
    @internal
    def keepalive(self) -> Keepalive:
        """Период поддержания связи пиров (`app.client_config.keepalive_seconds`), как его печатает конфиг."""

    @act
    @internal
    def protocol_put(self, value: ProtocolId) -> bool:
        """Идентификатор протокола установки (`app.awg.protocol_id`) — на финале переезда сменой поколения:
        такими рождаются все следующие устройства. `False` — тот же. Действует после перезапуска службы (ключ
        читается на старте)."""


_ALL: Final = frozenset({"of_device", "of_gateway", "server_host", "own_host", "server_name", "keepalive",
                         "protocol_put"})
SERVED: Final = {"server": _ALL, "gateway": frozenset(),
                 "guest": frozenset({"of_device", "server_host", "own_host", "server_name", "keepalive"})}

