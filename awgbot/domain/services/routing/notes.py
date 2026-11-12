"""notes.py — тексты уведомлений маршрутизации: прежние имена над модулем
маршрутизации агента (`agent/routing/_texts.py`)."""

from __future__ import annotations

from awgbot.agent.routing import _texts


class RoutingNotesMixin:
    """Тексты уведомлений маршрутизации."""

    def _txt_rt_switched(self, prev, new, verdict: str) -> str:
        return _texts._txt_rt_switched(self.agent.routing, prev, new, verdict)

    def _txt_rt_standby_down(self, g, active, ticks: int) -> str:
        return _texts._txt_rt_standby_down(self.agent.routing, g, active, ticks)
