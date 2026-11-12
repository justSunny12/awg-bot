"""outside.py — часть пакета fleet (см. __init__): шлюзы вне хода — hello,
удержание прошлого хода, догон и следование, повторы — переходник над модулем
набора агента (`awgbot/agent/updates/fleet/_outside.py`, там же правила).

Итог команды вне хода модуль отдаёт фактом (догнал, последовал, не удалось с
повтором или без); уведомление строит notes.py прежними текстами.
"""
from __future__ import annotations

from awgbot.agent.updates.fleet._outside import RETRY_JITTER, RETRY_MAX, RETRY_S  # noqa: F401

from .notes import told
from .order import FleetOut


class FleetOutsideMixin:
    """Шлюзы вне хода."""

    def fleet_hello(self, slot_id: int) -> FleetOut:
        """Шлюз вышел на связь: команда, которую он мог не получить, — снова
        тем же id; затем такт."""
        return told(self, self.agent.fleet.hello(slot_id))

    def fleet_needs_tick(self) -> bool:
        """Нужен ли такт по расписанию: идёт ход, или у какого-то шлюза
        команда в пути, удержание, отложенная отправка, срок повтора."""
        return self.agent.fleet.needs_tick()

    def fleet_delivered(self, slot_id: int, what: str, body: dict) -> None:
        """Команда сдана в сокет: фиксация снимает удержание, откат больше не
        ждёт повтора."""
        self.agent.fleet.delivered(slot_id, what, body)

    def fleet_release_set(self, tag: str) -> None:
        """Выпуск набора поверх версии сервера (выпуск только для шлюзов) —
        пишет только фиксация хода; восстановление снимает."""
        self.agent.fleet.release_set(tag)
