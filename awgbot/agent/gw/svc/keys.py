"""keys.py — ключи состояния сервисов соседних сетей на шлюзе: те же, что писали
прежние сборки (литералами: их видит сторож реестра владения)."""
from __future__ import annotations

from typing import Final

_SVC_LOCAL_KEY: Final = "gw_svc_local"          # свой список после обзора, JSON
_SVC_PEER_KEY: Final = "gw_peer_svc"            # применённый чужой: {"hash", "items"}
_SVC_PEER_ERR_KEY: Final = "gw_peer_svc_err"    # последняя ошибка применения
_SVC_NUDGE_KEY: Final = "gw_peer_svc_nudge"     # как _OWN_NUDGE_KEY, для записей SMB
_SVC_PENDING_KEY: Final = "gw_peer_svc_pending"  # не применённое из-за обвязки: {"hash","items"} — повтор
