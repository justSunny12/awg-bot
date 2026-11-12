"""reconcile.py — реконсиляция таблиц и источники списков: прежние имена над модулем
маршрутизации агента (`agent/routing/_tables.py`, `_sources.py`).
"""

from __future__ import annotations

from awgbot.agent.routing import _sources, _tables
from awgbot.agent.routing.ops import Routing as _R
from awgbot.domain.services.types import Notification


class RoutingReconcileMixin:
    """Реконсиляция таблиц и источники списков."""
    _RT_LISTS_KEY = _R._RT_LISTS_KEY
    _RT_INFRA_BAD = _R._RT_INFRA_BAD
    _RT_INFRA_ANNOUNCED = _R._RT_INFRA_ANNOUNCED
    _RT_SRC_N = _sources._RT_SRC_N
    _RT_SRC_BAD = _sources._RT_SRC_BAD
    _RT_SRC_ERR = _sources._RT_SRC_ERR
    _RT_SRC_FAILS = _sources._RT_SRC_FAILS
    _RT_SRC_SAID = _sources._RT_SRC_SAID
    _RT_SRC_TRIES = _sources._RT_SRC_TRIES
    _RT_SRC_RETRY_SECS = _sources._RT_SRC_RETRY_SECS
    _routing_src_key = staticmethod(_sources._routing_src_key)

    def reconcile_routing(self) -> None:
        self.agent.routing.own_reconcile_routing()

    def _routing_stand_down(self) -> None:
        _tables._routing_stand_down(self.agent.routing)

    def _routing_apply(self) -> None:
        _tables._routing_apply(self.agent.routing)

    def _routing_cache(self, kind: str):
        return _tables._routing_cache(self.agent.routing, kind)

    def _routing_write_cache(self, kind: str, items) -> None:
        self.agent.routing._routing_write_cache(kind, items)

    def _routing_read_cache(self, kind: str) -> list[str]:
        return self.agent.routing.own_routing_read_cache(kind)

    def routing_infra_alerts(self) -> list[Notification]:
        return self.agent.routing.routing_infra_alerts()

    def _routing_note_source(self, url: str, count: int, err: str = "", code: int = 200) -> bool:
        return _sources._routing_note_source(self.agent.routing, url, count, err, code)

    def routing_source_alerts(self) -> list[Notification]:
        return self.agent.routing.routing_source_alerts()

    def routing_update_lists(self, force: bool = False) -> int:
        return self.agent.routing.routing_update_lists(force)


    def routing_lists_info(self) -> dict:
        return self.agent.routing.routing_lists_info()
