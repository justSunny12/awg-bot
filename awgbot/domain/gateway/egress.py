"""egress.py — выход наружу через канал шлюза (провайдер площадки, не туннель).

Тела — у модуля монитора шлюза агента (`agent/gw/mon/_egress.py`); здесь
прежние имена методов. Настройки и сокеты модуль берёт там же, где брал
прежний: `settings` и `socket` ниже — те самые модули, их подменяют тесты.
"""

from __future__ import annotations

import socket  # noqa: F401 — прежнее имя: тесты подменяют socket.create_connection через этот модуль
from awgbot.common import settings  # noqa: F401 — прежнее имя: тесты подменяют settings.get через этот модуль
from awgbot.domain.gateway.agentports_host import module


class EgressMixin:
    """Выход наружу через канал шлюза."""

    def egress_probe(self) -> float | None:
        """TCP-коннект к российскому и к зарубежному адресу через default-маршрут;
        время первого удачного, мс; None — никто не ответил."""
        return module(self, "mon").egress_probe()

    def _egress_idle_seconds(self) -> float:
        """Секунд между зондами наружу, когда через линк не ходит никто."""
        return module(self, "mon").egress_idle_seconds()
