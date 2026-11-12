"""keys.py — ключи состояния монитора шлюза: те же, что писали прежние сборки
(литералами: их видит сторож реестра владения)."""
from __future__ import annotations

from typing import Final

_SERVER_NAME_KEY: Final = "gw_server_name"     # имя сервера AWG из документа конфигурации
_TRAFFIC_KEY: Final = "gw_traffic"             # месячный итог трафика линка
_SNAPSHOT_KEY: Final = "gw_status"             # снимок последнего тика для панели
