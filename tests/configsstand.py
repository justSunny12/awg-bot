"""Стенд модуля конфигов агента: настоящий `Configs` над подставными соседями.

Что есть на стенде:
- профиль администратора 1, пользователь — профиль 50;
- устройства: 10 — у пользователя на основном интерфейсе `awg0`; 11 — его же
  двойник переезда на `awg1`; 12 — у администратора; 13 — у администратора в
  слоте шлюза; 14 — пир без закрытого ключа (заведён не сервером);
- у интерфейсов свои параметры: порт, ключ сервера, обфускация.

Ключи — заглушки DUMMY, адреса — из диапазонов документации и подсетей
пользователей. Каждое обращение к соседу пишется в `calls` по порядку.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from awgbot.agent.configs.build import Iface, Site
from awgbot.agent.configs.model import NO_DEVICE
from awgbot.agent.configs.ops import Configs
from awgbot.agent.devices.model import Secret
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, WgKey

ADMIN_PROFILE = 1
USER_PROFILE = 50
USER_DEVICE = 10
TWIN_DEVICE = 11
ADMIN_DEVICE = 12
ADMIN_GATEWAY = 13
KEYLESS_DEVICE = 14
MAIN_IF = IfName("awg0")
MIGRATION_IF = IfName("awg1")
ADMIN_DNS = "10.255.53.53"
SPACE = "10.240.0.0/12"
SPLIT = "10.8.1.0/24, 192.168.1.0/24"


def _secret(device: int, profile: int, address: str, iface: IfName = MAIN_IF, *, keyed: bool = True,
            gateway: bool = False) -> Secret:
    return Secret(device=device, private_key=WgKey(f"DUMMY-PRIV-{device}") if keyed else None,
                  public_key=WgKey(f"DUMMY-PUB-{device}"), preshared_key=WgKey("DUMMY-PSK"),
                  address=Addr4(address), iface=iface, profile=profile, gateway=gateway)


SITE = Site(host="203.0.113.10", server_name="Сервер", dns1="1.1.1.1", dns2="1.0.0.1", mtu="1376",
            keepalive="25", allowed_ips="0.0.0.0/0, ::/0", protocol_id="amnezia-awg2")
IFACES = {
    MAIN_IF: Iface(obfuscation={"Jc": "4", "Jmin": "40", "Jmax": "70", "I2": ""}, port=43125,
                   server_pubkey="DUMMY-SRV-0", psk="DUMMY-PSK"),
    MIGRATION_IF: Iface(obfuscation={"Jc": "5", "Jmin": "50", "Jmax": "80"}, port=51820,
                        server_pubkey="DUMMY-SRV-1", psk="DUMMY-PSK"),
}


class _AdminDns:
    def __init__(self, stand: "ConfigsStand") -> None:
        self._stand = stand

    def serving(self) -> bool:
        self._stand.calls.append(("serving", None))
        return self._stand.serving

    def addr(self) -> str:
        self._stand.calls.append(("addr", None))
        return ADMIN_DNS


@dataclass
class ConfigsStand:
    guest: bool = False
    site: Site = SITE
    serving: bool = True
    lan: list[str] = field(default_factory=lambda: [SPACE])
    admins: set[int] = field(default_factory=lambda: {ADMIN_PROFILE})
    secrets: dict[int, Secret] = field(default_factory=lambda: {
        USER_DEVICE: _secret(USER_DEVICE, USER_PROFILE, "10.8.1.4"),
        TWIN_DEVICE: _secret(TWIN_DEVICE, USER_PROFILE, "10.9.1.4", MIGRATION_IF),
        ADMIN_DEVICE: _secret(ADMIN_DEVICE, ADMIN_PROFILE, "10.8.1.2"),
        ADMIN_GATEWAY: _secret(ADMIN_GATEWAY, ADMIN_PROFILE, "10.8.1.3", gateway=True),
        KEYLESS_DEVICE: _secret(KEYLESS_DEVICE, USER_PROFILE, "10.8.1.9", keyed=False),
    })
    calls: list[tuple[str, object]] = field(default_factory=list)

    # ── соседи ──────────────────────────────────────────────────────────────
    def secret(self, device: int) -> Secret:
        self.calls.append(("secret", device))
        if device not in self.secrets:
            raise ApiError("failed", {"why": NO_DEVICE})
        return self.secrets[device]

    def of(self, iface: IfName) -> Iface:
        self.calls.append(("params", iface))
        return IFACES[iface]

    def is_admin(self, profile: int) -> bool:
        self.calls.append(("is_admin", profile))
        return profile in self.admins

    def nets(self) -> list[str]:
        self.calls.append(("lan", None))
        return list(self.lan)

    def read_site(self) -> Site:
        self.calls.append(("site", None))
        return self.site

    def configs(self) -> Configs:
        return Configs(devices=self, params=self, site=self.read_site, admin_dns=_AdminDns(self), lan=self,
                       admin_profile=self, guest=self.guest)

    def split(self) -> None:
        """Раздельный туннель: AllowedIPs не покрывает весь IPv4."""
        self.site = replace(self.site, allowed_ips=SPLIT)
