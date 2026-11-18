"""ops.py — исполнение договора модуля configs: конфиг устройства и адреса сервера.

Конфиг собирается заново при каждом запросе и нигде не хранится: ключи устройства — `devices.secret`,
параметры интерфейса пира — `peers.params` (память на 10 минут у `peers`), адреса DNS —
`resolver.dns_for` и `resolver.admin`, идентификатор протокола для интерфейса пира — порт
`Generation`, пространство адресов локальных сетей — порт `Lan`, прочее — свои настройки (читаются при
каждой выдаче).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.configs import hosts, vpn
from awgbot.agent.configs.api import Generation, Lan
from awgbot.agent.configs.awgconf import gateway_uplink
from awgbot.agent.configs.model import (ALLOWED_IPS, GATEWAY, KEEPALIVE, LATER, MTU, NO_KEY, OBF_ORDER,
                                        PROTOCOL_ID, SELF_HOST, SERVER_HOST, SERVER_NAME, Config, Host, Keepalive,
                                        ProtocolId, ServerName)
from awgbot.agent.configs.text import Iface, Site
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Secret
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.users import api as users_api
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName


def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


class Configs:
    def __init__(self, *, conf: Conf, devices: devices_api.Api, users: users_api.Api, peers: peers_api.Ifaces,
                 resolver: resolver_api.Api, lan: Bind[Lan], generation: Bind[Generation], guest: bool) -> None:
        """`guest` — гостевой экземпляр на втором сервере: закрытых ключей выданных устройств у него нет."""
        self._conf: Final = conf
        self._devices: Final = devices
        self._users: Final = users
        self._peers: Final = peers
        self._resolver: Final = resolver
        self._lan: Final = lan
        self._generation: Final = generation
        self._guest: Final = guest

    # ── конфиг устройства ────────────────────────────────────────────────────

    def of_device(self, device: DeviceId) -> Config:
        return self._issue(device, human=True)

    def of_gateway(self, device: DeviceId) -> Config:
        return self._issue(device, human=False)

    def _admin_of(self, s: Secret) -> bool:
        try:
            return bool(self._users.get(s.profile).admin)
        except ApiError as e:
            if e.name == "failed":                   # профиля нет — не администратора
                return False
            raise

    def _extras(self, s: Secret) -> tuple[str, list[str]]:
        """Резолвер администратора и сети локальных сетей шлюзов — то, что конфиг несёт сверх общего. Только
        устройствам профиля администратора, кроме стоящих в слотах шлюзов (их DNS — апстрим резолвера
        шлюза); прочим — пусто.

        Резолвер — только если он поставлен и отвечает, а не по тумблеру «SMB в туннеле»: конфиг, выданный
        при выключенном, увидит имена сразу после включения, без повторной выдачи. Лежит — адрес не
        выдаётся: устройство осталось бы без DNS. Сети пространства — всегда, от слотов и резолвера не
        зависят: конфиг на руках переживёт и новые шлюзы, и включение резолвера (он в служебной /16
        пространства)."""
        if s.gateway or not self._admin_of(s):
            return "", []
        admin = self._resolver.admin()
        dns = str(admin.addr) if admin.installed and admin.serving else ""
        return dns, [str(n) for n in self._lan.get().nets()]

    def _site(self, iface: IfName) -> Site:
        dns = self._resolver.dns_for(iface)
        protocol = self._generation.get().protocol_id(iface) or str(self._conf.get(PROTOCOL_ID))
        return Site(host=str(self._conf.get(SERVER_HOST) or ""), server_name=str(self._conf.get(SERVER_NAME) or ""),
                    # пустой второй адрес — пустым полем, как печатал выпуск 4.2 («DNS = a, »)
                    dns1=str(dns.dns1), dns2=str(dns.dns2 or ""), mtu=str(self._conf.get(MTU)),
                    keepalive=str(self._conf.get(KEEPALIVE)), allowed_ips=str(self._conf.get(ALLOWED_IPS)),
                    protocol_id=protocol)

    def _issue(self, device: DeviceId, *, human: bool) -> Config:
        s = self._devices.secret(device)
        if human and s.gateway:
            raise _failed(GATEWAY)
        if not s.private_key:
            # на втором сервере закрытых ключей выданных устройств нет (в реплику они не едут):
            # конфигурацию покажет основной после возврата
            raise _failed(LATER if self._guest else NO_KEY)
        # Параметры — у ТОГО интерфейса, где живёт пир. Общие отдали бы конфигу двойника старый порт,
        # старый серверный ключ и старую обфускацию: превью выглядит нормально, а не подключается никто.
        p = self._peers.params(s.iface)
        opts = {o.key: o.value for o in p.opts}
        params = Iface(obfuscation={k: opts.get(k, "") for k in OBF_ORDER}, port=int(p.port or 0),
                       server_pubkey=str(p.pub), psk=str(p.psk))
        admin_dns, nets = self._extras(s)
        conf, link = vpn.generate(self._site(s.iface), str(s.private_key), str(s.public_key), str(s.address), params,
                                  admin_dns=admin_dns, extra_nets=nets)
        if not human:
            conf = gateway_uplink(conf)              # машине-шлюзу: без DNS и с `Table = off`
        return Config(device=device, conf=conf, vpn=link)

    # ── адреса сервера ───────────────────────────────────────────────────────

    def server_host(self) -> Host:
        return str(self._conf.get(SERVER_HOST) or "").strip()

    def own_host(self) -> Host:
        return hosts.own_host(str(self._conf.get(SELF_HOST) or ""), str(self._conf.get(SERVER_HOST) or ""))

    def server_name(self) -> ServerName:
        return str(self._conf.get(SERVER_NAME) or "")

    def keepalive(self) -> Keepalive:
        return str(self._conf.get(KEEPALIVE))

    def protocol_put(self, value: ProtocolId) -> bool:
        if str(self._conf.get(PROTOCOL_ID)) == str(value):
            return False
        self._conf.put(PROTOCOL_ID, str(value))
        return True


__all__ = ["Configs"]
