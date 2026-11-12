"""keys.py — журнал и ключи состояния модуля хоста шлюза.

Ключи — те же, что писали прежние сборки (литералами: их видит сторож реестра
владения); журнал — прежний, `awgbot.gateway`.
"""
from __future__ import annotations

import logging
from typing import Final

log: Final = logging.getLogger("awgbot.gateway")

# метка выпуска применённого файла первого применения (ISSUED_AT)
_BUNDLE_ISSUED_KEY: Final = "gw_bundle_issued_at"
