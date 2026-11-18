"""model.py — типы договора модуля configs: конфиг устройства и адреса сервера в нём.

Конфиг собирается заново при каждом запросе — из ключей устройства (`devices.secret`) и нынешних параметров того
интерфейса, на котором стоит его пир (`peers.params`), адресов DNS (`resolver.dns_for`, `resolver.admin`) и
настроек этого модуля. Ответ — секрет: не хранится и в журнал не пишется.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Max, Min

ConfText = Annotated[str, Min(1), Max(8192)]             # текст конфига AWG
VpnLink = Annotated[str, Min(1), Max(16384)]             # ссылка `vpn://` для приложения
Host = Annotated[str, Max(253)]                          # IP-адрес или доменное имя сервера; пусто — не задан
ServerName = Annotated[str, Max(64)]                     # имя сервера в приложении
Keepalive = Annotated[str, Max(16)]                      # «25» или диапазон «25-35», как его печатает конфиг
ProtocolId = Annotated[str, Min(1), Max(32)]             # идентификатор протокола приложения: «amnezia-awg2»


@dataclass(frozen=True)
class Config:
    """Конфиг устройства в двух видах: текст и ссылка `vpn://`. В обоих — закрытый ключ."""
    device: DeviceId
    conf: ConfText
    vpn: VpnLink


# порядок параметров протокола в конфиге устройства и те, что печатаются только непустыми
OBF_ORDER: Final = ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4", "I1", "I2", "I3", "I4", "I5",
                    "HeaderProtectionKey", "ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout",
                    "RejectAfterTime", "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers", "DisableCookies")
OBF_OPTIONAL: Final = frozenset(OBF_ORDER[16:])

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_DEVICE: Final = "no_device"
GATEWAY: Final = "gateway"                               # устройству в слоте шлюза конфиг человеку не выдаётся
NO_KEY: Final = "no_key"                                 # закрытого ключа у сервера нет: пир заведён не им
LATER: Final = "later"                                   # гостевой экземпляр: ключей выданных устройств у него нет

# ── настройки ────────────────────────────────────────────────────────────────
# проверки адреса и имени
# сервера (`_server_host`, `_server_name`) — `Built.setting_checks`; `allowed_ips` и `protocol_id` читаются на старте
_NET: Final = "agent/network.yaml"
SERVER_HOST: Final = Setting("app.network.server_host", "", Limits("str", form="host", max=253), _NET, screen=True)
SELF_HOST: Final = Setting("app.network.self_host", "", Limits("str", form="host", max=253), _NET)
SERVER_NAME: Final = Setting("app.client_config.server_name", "Сервер 1", Limits("str", form="name", max=64), _NET,
                             screen=True)
MTU: Final = Setting("app.client_config.mtu", 1376, Limits("int", 1280, 1500), _NET, screen=True)
KEEPALIVE: Final = Setting("app.client_config.keepalive_seconds", "25-35", Limits("str", max=16), _NET)
ALLOWED_IPS: Final = Setting("app.client_config.allowed_ips", "0.0.0.0/0, ::/0", Limits("str", max=512), _NET,
                             hot=False)
PROTOCOL_ID: Final = Setting("app.awg.protocol_id", "amnezia-awg2", Limits("str", max=32), _NET, hot=False)
SETTINGS: Final = (SERVER_HOST, SELF_HOST, SERVER_NAME, MTU, KEEPALIVE, ALLOWED_IPS, PROTOCOL_ID)
