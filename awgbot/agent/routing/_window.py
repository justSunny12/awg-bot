"""_window.py — живость слотов: ключи стриков, скользящее окно замеров, «недоступен»,
«молчит всё окно», интервал автомата и параметры мониторинга для экрана."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def _rt_keys(self: "Routing", slot_id: Any) -> tuple[str, str]:
    """(up, announced) ключи слота; без слотов (линк обвязки без назначенного
    шлюза) — прежние общие."""
    if slot_id is None:
        return self._RT_STREAK_KEY, self._RT_ANNOUNCED_KEY
    return f"routing_gw_{slot_id}_up_streak", f"routing_gw_{slot_id}_announced"


def _rt_failover_enabled(self: "Routing") -> bool:
    return self.p.settings.get_bool("app.routing.failover.enabled", True)


# ── окно доступности активного: переключение — не по стрику подряд ──────
# Скользящее окно последних N замеров (5 мин / такт = 10). Доступность
# ниже порога (50 %) — то есть в окне набралось ≥ 5 неуспешных замеров,
# подряд или вразнобой, — и переключаемся тут же, на пятом неуспешном,
# не дожидаясь заполнения окна. Старые замеры выпадают из окна, и три
# неудачи, размазанные дольше пяти минут, поводом не становятся. Окно
# живёт в памяти: писать его в БД каждый такт незачем.
def _rt_window_size(self: "Routing") -> int:
    """Ширина скользящего окна — в замерах (failover.window_samples)."""
    return max(2, self.p.settings.get_int("app.routing.failover.window_samples", 10))


def _rt_window_push(self: "Routing", slot_id: Any, good: bool) -> None:
    win = self.live.windows
    n = self._rt_window_size()
    win[slot_id] = (win.get(slot_id, []) + [good])[-n:]


def _rt_window_reset(self: "Routing", slot_id: Any = None) -> None:
    win = self.live.windows
    if slot_id is None:
        win.clear()
    else:
        win.pop(slot_id, None)


def _rt_fail_need(self: "Routing") -> int:
    """Сколько неуспешных замеров в окне делают шлюз недоступным:
    N × (100 − порог) / 100, с округлением вверх (10 × 50 % = 5)."""
    n = self._rt_window_size()
    limit = self.p.settings.get_int("app.routing.failover.min_availability", 50)
    return max(1, math.ceil(n * (100 - limit) / 100))


def routing_monitor_info(self: "Routing") -> dict[str, Any]:
    """Параметры мониторинга и резервирования для экрана настроек."""
    st = self.p.settings
    secs = st.get_int("app.routing.probe_seconds", 30)
    n = self._rt_window_size()
    return {"probe_seconds": secs, "window": n, "need": _rt_fail_need(self),
            "availability": st.get_int("app.routing.failover.min_availability", 50),
            "window_minutes": max(1, round(n * secs / 60)),
            "standby_minutes": self._rt_standby_interval(),
            "failover": _rt_failover_enabled(self),
            "interval_minutes": st.get_int("app.routing.failover.min_interval_minutes", 10)}


def _rt_window(self: "Routing", slot_id: Any) -> list[bool]:
    return self.live.windows.get(slot_id, [])


def _rt_unavailable(self: "Routing", slot_id: Any) -> bool:
    """Недоступен: в окне неуспешных не меньше порога; слот в замене
    устройства (сопряжение) — недоступен всегда."""
    if self.p.slots.replacing(slot_id):
        return True
    return sum(1 for g in _rt_window(self, slot_id) if not g) >= _rt_fail_need(self)


def _rt_dead(self: "Routing", slot_id: Any) -> bool:
    """Молчит всё окно: окно заполнено, все замеры неуспешные."""
    win = _rt_window(self, slot_id)
    return len(win) >= self._rt_window_size() and not any(win)


def _rt_bad_ticks(self: "Routing", slot_id: Any) -> int:
    """Сколько тактов длится недоступность — от первой неудачи в окне;
    для статусов «не отвечает N мин». 0 — доступен."""
    if not _rt_unavailable(self, slot_id):
        return 0
    win = _rt_window(self, slot_id)
    first = next((i for i, g in enumerate(win) if not g), 0)
    return len(win) - first


def _rt_switch_interval_ok(self: "Routing") -> bool:
    raw = self.store.get_state(self._RT_SWITCHED_KEY) or ""
    if not raw:
        return True
    try:
        since = self.elapsed(raw)
    except ValueError:
        return True
    return since >= 60 * self.p.settings.get_int("app.routing.failover.min_interval_minutes", 10)

