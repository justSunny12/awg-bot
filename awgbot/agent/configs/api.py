"""api.py — договор модуля configs: конфиг устройства.

Конфиг собирается заново при каждом запросе — из ключей устройства и
нынешних параметров того интерфейса, на котором стоит его пир: у двойника
переезда свои порт, ключ сервера и обфускация. Устройствам профиля
администратора (кроме стоящих в слотах шлюзов) в конфиг идут резолвер
администратора, если он поставлен, и сети адресов локальных сетей шлюзов.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId
from awgbot.agent.configs.model import Config
from awgbot.proto.ops import read


class Api(Protocol):
    @read
    def of_device(self, device: DeviceId) -> Config:
        """Конфиг устройства — человеку. Нет устройства — `failed{why:
        no_device}`; стоит в слоте шлюза — `failed{why: gateway}`; закрытого
        ключа у сервера нет — `failed{why: no_key}`, на гостевом экземпляре —
        `failed{why: later}` (конфиг покажет основной сервер после возврата)."""

    @read
    def of_gateway(self, device: DeviceId) -> Config:
        """Конфиг устройства в слоте шлюза — только для набора шлюза: человеку
        он не выдаётся. Отказы те же, кроме `gateway`."""
