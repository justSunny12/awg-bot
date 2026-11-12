"""liveness.py — живость слотов: стрики, окно доступности, объявления, зонды —
прежние имена над модулем маршрутизации агента (`agent/routing/_window.py`,
`_tick.py`, `_announce.py`, `_probes.py`).

Закрытые имена, которые читают резерв и слоты (`_rt_unavailable`, `_rt_keys`,
`_rt_window_reset`, `_standby_forget`, …), — тонкими переходниками до переезда
резерва.
"""

from __future__ import annotations

from awgbot.agent.routing import _announce, _probes, _tick, _window
from awgbot.agent.routing.ops import Routing as _R
from awgbot.domain.services.types import Notification


class RoutingLivenessMixin:
    """Живость слотов: стрики, окно доступности, объявления, зонды."""
    _RT_PEER_SLOT = _R._RT_PEER_SLOT
    _RT_HOLD_KEY = _R._RT_HOLD_KEY
    _RT_STANDBY_TIMEOUT = _probes._RT_STANDBY_TIMEOUT
    _RT_STANDBY_HANDSHAKE_MAX = _probes._RT_STANDBY_HANDSHAKE_MAX
    _RT_RETURN_BYTES = _probes._RT_RETURN_BYTES

    def _rt_keys(self, slot_id) -> tuple[str, str]:
        return self.agent.routing._rt_keys(slot_id)

    def _rt_failover_enabled(self) -> bool:
        return _window._rt_failover_enabled(self.agent.routing)

    def _rt_window_size(self) -> int:
        return self.agent.routing.own_rt_window_size()

    def _rt_window_push(self, slot_id, good: bool) -> None:
        self.agent.routing._rt_window_push(slot_id, good)

    def _rt_window_reset(self, slot_id=None) -> None:
        self.agent.routing._rt_window_reset(slot_id)

    def _rt_fail_need(self) -> int:
        return self.agent.routing._rt_fail_need()

    def routing_monitor_info(self) -> dict:
        return self.agent.routing.routing_monitor_info()

    def _rt_window(self, slot_id) -> list:
        return self.agent.routing._rt_window(slot_id)

    def _rt_unavailable(self, slot_id) -> bool:
        return self.agent.routing._rt_unavailable(slot_id)

    def _rt_dead(self, slot_id) -> bool:
        return self.agent.routing._rt_dead(slot_id)

    def _rt_bad_ticks(self, slot_id) -> int:
        return _window._rt_bad_ticks(self.agent.routing, slot_id)

    def _rt_switch_interval_ok(self) -> bool:
        return _window._rt_switch_interval_ok(self.agent.routing)

    def routing_liveness_tick(self) -> list[Notification]:
        return self.agent.routing.routing_liveness_tick()


    def _rt_decide(self, slots, engaged, results, akey, verdict, ups, was_on, hand_moved):
        return _tick._rt_decide(self.agent.routing, slots, engaged, results, akey, verdict, ups, was_on, hand_moved)

    def _rt_announce(self, slots, results, active, akey, prev_akey, raw_active, ups, verdict,
                     switched_to, refused, ok) -> list[Notification]:
        return _announce._rt_announce(self.agent.routing, slots, results, active, akey, prev_akey, raw_active, ups,
                                      verdict, switched_to, refused, ok)

    # ── зонды ────────────────────────────────────────────────────────────────
    def routing_link_ok(self) -> bool:
        return self.agent.routing.routing_link_ok()

    def routing_engaged(self) -> bool:
        return self.agent.routing.own_routing_engaged()

    def routing_probe(self) -> str:
        return self.agent.routing.own_routing_probe()

    def _rt_probe_targets(self) -> tuple[list, int]:
        return self.agent.routing._rt_probe_targets()

    def _probe_slot(self, gw, *, active: bool) -> str:
        return self.agent.routing.own_probe_slot(gw, active=active)

    def _rt_standby_interval(self) -> int:
        return self.agent.routing.own_rt_standby_interval()

    def _standby_forget(self, slot_id: int) -> None:
        self.agent.routing._standby_forget(slot_id)

    def _rt_idle_probe_interval(self) -> float:
        return self.agent.routing.own_rt_idle_probe_interval()

    def _probe_slots(self, slots, active) -> dict:
        return self.agent.routing._probe_slots(slots, active)
