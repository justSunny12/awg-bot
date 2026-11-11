"""ops.py — исполнение договора модуля configs.

Конфиг собирается заново при каждом запросе и нигде не хранится: ключи
устройства — у модуля устройств, параметры интерфейса пира — у службы хоста,
настройки установки — снимком `Site` от сборки (читается при каждой выдаче).
Соседи, которые ещё не переехали в модули, приходят узкими портами.
"""
from __future__ import annotations

from typing import Callable, Final, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.configs import build
from awgbot.agent.configs.model import GATEWAY, LATER, NO_KEY, Config
from awgbot.agent.devices.model import Secret
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName


class Devices(Protocol):
    """Ключи устройства — порт к модулю устройств (подмножество его договора)."""

    def secret(self, device: DeviceId) -> Secret:
        """Ключи устройства; нет его — `failed{why: no_device}`."""


class Params(Protocol):
    """Параметры интерфейса, на котором стоит пир, — порт к службе хоста."""

    def of(self, iface: IfName) -> build.Iface:
        """Обфускация, порт, ключ сервера и общий ключ интерфейса — нынешние."""


class AdminDns(Protocol):
    """Резолвер администратора на этом сервере — порт к службе хоста."""

    def serving(self) -> bool:
        """Резолвер поставлен и отвечает."""

    def addr(self) -> str:
        """Адрес резолвера в туннеле."""


class Lan(Protocol):
    """Адреса локальных сетей шлюзов в туннеле — порт к модулю маршрутизации."""

    def nets(self) -> list[str]:
        """Сети пространства адресов в туннеле; пусто — адреса в туннеле выключены."""


class AdminProfile(Protocol):
    """Чей профиль — порт к модулю профилей."""

    def is_admin(self, profile: ProfileId) -> bool:
        """Профиль — профиль администратора установки."""


def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


class Configs:
    def __init__(self, *, devices: Devices, params: Params, site: Callable[[], build.Site], admin_dns: AdminDns,
                 lan: Lan, admin_profile: AdminProfile, guest: bool) -> None:
        """`site` — настройки установки, читаются при каждой выдаче: правка из
        чата попадает в следующий же конфиг. `guest` — это гостевой экземпляр
        на втором сервере: закрытых ключей выданных устройств у него нет."""
        self._devices: Final = devices
        self._params: Final = params
        self._site: Final = site
        self._admin_dns: Final = admin_dns
        self._lan: Final = lan
        self._admin_profile: Final = admin_profile
        self._guest: Final = guest

    def of_device(self, device: DeviceId) -> Config:
        return self._issue(device, human=True)

    def of_gateway(self, device: DeviceId) -> Config:
        return self._issue(device, human=False)

    def extras(self, profile: ProfileId, gateway: bool) -> tuple[str, list[str]]:
        """Резолвер администратора и сети локальных сетей шлюзов — то, что
        конфиг устройства профиля несёт сверх общего. Только устройствам
        профиля администратора, кроме стоящих в слотах шлюзов (их DNS — апстрим
        dnsmasq шлюза); прочим — пусто.

        Резолвер — только если он поставлен (режим host со своим резолвером), а
        не по тумблеру «SMB в туннеле»: конфиг, выданный при выключенном, увидит
        имена сразу после включения, без повторной выдачи. Лежит — адрес не
        выдаётся: устройство осталось бы без DNS. Сети пространства — всегда,
        от слотов и резолвера не зависят: конфиг на руках переживёт и новые
        шлюзы, и включение резолвера (он в служебной /16 пространства).

        Одно место на обе выдачи: и конфиг по запросу, и конфиг нового
        устройства, который прежний слой собирает сам."""
        if gateway or not self._admin_profile.is_admin(profile):
            return "", []
        dns = self._admin_dns.addr() if self._admin_dns.serving() else ""
        return dns, self._lan.nets()

    def _issue(self, device: DeviceId, *, human: bool) -> Config:
        s = self._devices.secret(device)
        if human and s.gateway:
            raise _failed(GATEWAY)
        if not s.private_key:
            # на втором сервере закрытых ключей выданных устройств нет (в реплику
            # они не едут): конфигурацию покажет основной после возврата
            raise _failed(LATER if self._guest else NO_KEY)
        # Параметры — у ТОГО интерфейса, где живёт пир. Общие отдали бы конфигу
        # двойника старый порт, старый серверный ключ и старую обфускацию:
        # превью выглядит нормально, а не подключается никто.
        params = self._params.of(s.iface)
        admin_dns, nets = self.extras(s.profile, s.gateway)
        out = build.generate(self._site(), s.private_key, s.public_key, s.address, params, iface=s.iface,
                             admin_dns=admin_dns, extra_nets=nets)
        return Config(device=device, conf=out["conf"], vpn=out["vpn"])
