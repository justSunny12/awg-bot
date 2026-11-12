"""access.py — обвязка, доступ профилям и устройствам, личный список доменов:
прежние имена над модулем маршрутизации агента (`agent/routing/_access.py`,
`_domains.py`). Своей логики нет; ответ «добавить пачкой» — прежним типом.

Часы досева — здесь (`monotonic`): тесты подменяют `time` этого модуля, а модуль
агента спрашивает их портом хоста.
"""

from __future__ import annotations

import time
from typing import Optional

from awgbot.agent.routing import _access, _texts
from awgbot.agent.routing.ops import Routing as _R
from awgbot.domain.services.types import Notification, RoutingAddResult


def monotonic() -> float:
    """Часы досева набора — общий предел на весь досев считается по ним."""
    return time.monotonic()


class RoutingAccessMixin:
    """Обвязка, доступ профилям и устройствам, личный список доменов."""

    _RT_LINK_KEY = _R._RT_LINK_KEY
    _RT_STREAK_KEY = _R._RT_STREAK_KEY
    _RT_UP_STREAK = _R._RT_UP_STREAK
    _RT_ANNOUNCED_KEY = _R._RT_ANNOUNCED_KEY
    _RT_LISTS_NEXT_KEY = _R._RT_LISTS_NEXT_KEY
    _RT_LINK_IF = _access._RT_LINK_IF
    _rt_effect_line = staticmethod(_texts._rt_effect_line)

    def _txt_rt_gw_down(self, active=None, also=()) -> str:
        return _texts._txt_rt_gw_down(self.agent.routing, active, also)

    def routing_provisioned(self) -> bool:
        return self.agent.routing.routing_provisioned()

    def routing_provision(self) -> str:
        return self.agent.routing.routing_provision()

    def routing_status(self) -> tuple[bool, str]:
        return self.agent.routing.routing_status()

    def routing_available(self) -> bool:
        return self.agent.routing.own_routing_available()

    def routing_grantable_clients(self) -> list:
        return self.agent.routing.routing_grantable_clients()

    def routing_allowed_for(self, client) -> bool:
        return self.agent.routing.routing_allowed_for(client)

    def routing_client_visible(self, client) -> bool:
        return self.agent.routing.routing_client_visible(client)

    def routing_device_counts(self, client_id: int) -> tuple[int, int]:
        return self.agent.routing.routing_device_counts(client_id)

    def routing_devices(self, client_id: int) -> list:
        return self.agent.routing.routing_devices(client_id)

    def routing_lent_out(self, client_id: int) -> list:
        return self.agent.routing.routing_lent_out(client_id)

    def routing_profile_on(self, client_id: int) -> bool:
        return self.agent.routing.routing_profile_on(client_id)

    def routing_health_for_client(self, client) -> Optional[bool]:
        return self.agent.routing.routing_health_for_client(client)

    def set_routing_allowed(self, client_id: int, allowed: bool) -> list["Notification"]:
        """Разрешение админа одному профилю — то же, что set_routing_allowed_many
        с одним профилем (одна логика выдачи и отзыва на оба пути)."""
        return self.agent.routing.set_routing_allowed_many([client_id], allowed)

    def set_routing_allowed_many(self, client_ids, allowed: bool) -> list["Notification"]:
        return self.agent.routing.set_routing_allowed_many(client_ids, allowed)

    def set_routing_device(self, device_id: int, on: bool) -> None:
        self.agent.routing.set_routing_device(device_id, on)

    def set_routing_devices(self, changes: dict) -> int:
        return self.agent.routing.set_routing_devices(changes)

    # ── Личный список доменов ────────────────────────────────────────────────

    def routing_domains(self, client_id: int) -> list[str]:
        return self.agent.routing.routing_domains(client_id)

    def routing_add_domains(self, client_id: int, text: str) -> "RoutingAddResult":
        got = self.agent.routing.routing_add_domains(client_id, text)
        return RoutingAddResult(added=got.added, rejected=[(chunk, why) for chunk, why, _code in got.rejected],
                                over_limit=got.over_limit, limit=got.limit,
                                routed_now=got.routed_now, routed_later=got.routed_later)

    def routing_remove_domain(self, client_id: int, domain: str) -> bool:
        return self.agent.routing.routing_remove_domain(client_id, domain)

    def routing_clear_domains(self, client_id: int) -> int:
        return self.agent.routing.routing_clear_domains(client_id)
