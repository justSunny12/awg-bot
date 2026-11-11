"""model.py — типы договора модуля configs."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.access.model import DeviceId
from awgbot.proto.types import Max, Min

ConfText = Annotated[str, Min(1), Max(8192)]             # текст конфига AWG
VpnLink = Annotated[str, Min(1), Max(16384)]             # ссылка `vpn://` для приложения


@dataclass(frozen=True)
class Config:
    """Конфиг устройства в двух видах. В обоих — закрытый ключ: ответ не
    хранится и в журнал не пишется."""
    device: DeviceId
    conf: ConfText
    vpn: VpnLink


# причины отказов `failed{why}`
NO_DEVICE: Final = "no_device"
GATEWAY: Final = "gateway"                               # устройству в слоте шлюза ссылку не выдают
NO_KEY: Final = "no_key"                                 # закрытого ключа у сервера нет: пир заведён не им
LATER: Final = "later"                                   # гостевой экземпляр: ключей выданных устройств у него нет
