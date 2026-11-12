"""coldstart.py — холодный старт: выбор активного слота при старте, замечания при
запуске — прежние имена над модулем маршрутизации агента (`agent/routing/_coldstart.py`);
замечания — готовой разметкой (`Markup`), как прежде."""

from __future__ import annotations

from typing import Optional

from awgbot.agent.routing.ops import Routing as _R
from awgbot.util.textfmt.base import Markup


class RoutingColdStartMixin:
    """Холодный старт: выбор активного слота при старте."""
    _RT_BOOT_KEY = _R._RT_BOOT_KEY

    def routing_cold_start(self) -> Optional[object]:
        return self.agent.routing.routing_cold_start()

    def routing_startup_warnings(self) -> list[str]:
        """Замечания preflight по слотам — готовой разметкой (`Markup`): имена шлюзов
        экранированы, у активного — ссылка на карточку; сборщик замечаний их второй
        раз не экранирует."""
        return [Markup(w) for w in self.agent.routing.routing_startup_lines()]
