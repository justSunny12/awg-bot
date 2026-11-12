"""monitor.py — гистерезис алертов, тик монитора, сводка, имя ВПС, потребление.

Тела — у модуля монитора шлюза агента (`agent/gw/mon/`); здесь прежние имена
методов и ключи состояния (литералами — их видит сторож реестра владения).
"""

from __future__ import annotations

from awgbot.agent.gw.host._link import _STATIC_TTL as _TTL
from awgbot.agent.gw.mon.streaks import STREAK_EVENTS as _STREAK_EVENTS  # noqa: F401 — прежнее имя
from awgbot.domain.gateway.agentports_host import module
from awgbot.domain.gateway.base import GwStatus  # noqa: F401 — прежнее имя снимка


class MonitorMixin:
    """Гистерезис алертов, тик монитора, сводка, имя ВПС, потребление."""

    _SERVER_NAME_KEY = "gw_server_name"
    _TRAFFIC_KEY = "gw_traffic"
    _SNAPSHOT_KEY = "gw_status"
    _STATIC_TTL = _TTL                   # кэш статических проб — тот же срок, что у модулей

    # ── гистерезис ───────────────────────────────────────────────────────────

    def _streak_alert(self, key: str, bad: bool | None, streak: int,
                      on_text: str, off_text: str, loud: bool = True,
                      critical: bool = True) -> list:
        """Гистерезис по стрикам — общий с основным ботом (domain/alerts)."""
        return module(self, "mon").streak_alert(key, bad, streak, on_text, off_text, loud, critical)

    # ── тик монитора ─────────────────────────────────────────────────────────

    def monitor_tick(self) -> list:
        """Один проход: снять всё, сохранить снимок для панели, вернуть алерты."""
        return module(self, "mon").monitor_tick()

    def _tick_alerts(self, st: GwStatus, streak: int) -> list:
        return module(self, "mon").tick_alerts(st, streak)

    # ── имя ВПС и потребление ────────────────────────────────────────────────

    def server_name(self) -> str:
        """Имя ВПС для «Линк до …»: явная настройка → имя из бандла → «ВПС»."""
        return module(self, "mon").server_name()

    def _account_traffic(self, rx: int, tx: int) -> tuple[int, int]:
        """Месячный итог трафика линка."""
        return module(self, "mon").account_traffic(rx, tx)

    # ── сводка ───────────────────────────────────────────────────────────────

    def invalidate_static(self) -> None:
        """Сбросить кэш статических проб: «Статус», «Монитор здоровья», старт."""
        module(self, "mon").invalidate_static()

    def _static(self) -> tuple[tuple[str, str], tuple[list[str], int], str | None]:
        return module(self, "mon").static()

    def module_label(self, modinfo_version: str) -> str:
        """Что назвать модулем на экранах: тег собранного модуля, иначе строка modinfo."""
        return module(self, "mon").module_label(modinfo_version)

    def status(self) -> GwStatus:
        """Живой снимок: линк, монитор здоровья, железо — сбор без сохранения."""
        return module(self, "mon").status()

    def link_ok(self, st: GwStatus) -> bool:
        return module(self, "mon").link_ok(st)

    def snapshot(self) -> GwStatus:
        """Живой статус + учёт трафика + сохранить как снимок для панели."""
        return module(self, "mon").snapshot()

    def gw_snapshot(self) -> dict:
        """Снимок состояния для канала: из того, что тик уже снял, без сети."""
        return module(self, "mon").gw_snapshot()

    def cached_status(self, max_age_seconds: float) -> GwStatus | None:
        """Снимок последнего тика, если он не старше max_age; иначе None."""
        return module(self, "mon").cached_status(max_age_seconds)
