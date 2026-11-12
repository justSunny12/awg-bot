"""accept.py — часть пакета gwjoin (см. __init__): верный код, фиксация и возврат.

Тело — у модуля сопряжения агента (`agent/slots/join/_accept.py`); здесь
прежние имена методов.
"""
from __future__ import annotations

from typing import Optional


class GwJoinAcceptMixin:
    """Верный код, фиксация сопряжения, итог и возврат."""

    def gwjoin_accept(self, slot_id: int) -> None:
        """Строка слота и устройство — по виду сопряжения; затем смена ключей
        без вопроса. Зовёт gwjoin_code под замком сопряжения."""
        self.agent.join.accept(slot_id)

    def gwjoin_next_body(self, slot_id: int) -> Optional[dict]:
        """link_next сессии сопряжения после верного кода (под ключом сопряжения)."""
        return self.agent.join.next_body(slot_id)

    def gwjoin_ok_body(self, slot_id: int) -> dict:
        """Тело join_ok живой сессии: секреты под ключом сопряжения."""
        return self.agent.join.ok_body(slot_id)

    def gwjoin_linked(self, slot_id: int) -> None:
        """Смена ключей после кода зафиксирована: карантин снят."""
        self.agent.join.linked(slot_id)

    def gwjoin_installed(self, slot_id: int, join_id: str = "") -> dict:
        """Сопряжение доведено: запись снимается и возвращается; не было — пусто."""
        return self.agent.join.installed(slot_id, join_id)

    def gwjoin_done_info(self, slot_id: int) -> tuple[str, str]:
        """(версия агента из снимка, имя бота шлюза) для итога «шлюз подключён»."""
        return self.agent.join.done_info(slot_id)

    def gwjoin_revert(self, slot_id: int, why: str) -> str:
        """Интерфейс под токен — прочь сразу. "" — сделано, иначе причина отказа."""
        return self.agent.join.revert(slot_id, why)
