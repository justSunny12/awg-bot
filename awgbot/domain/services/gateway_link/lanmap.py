"""lanmap.py — адреса в туннеле для локальных сетей шлюзов: почему выключены
(пространство, метка), записи таблицы `inet awg_lan_map` из слотов, пары для
экранов, перевод адресов в записях SMB.

Тело — у модуля слотов агента (`agent/slots/lanmap/`); здесь прежние имена.
"""

from __future__ import annotations


class LanMapMixin:
    """Адреса в туннеле для локальных сетей шлюзов."""

    _LANMAP_TEXT_KEY = "lanmap_text"                 # текст последней поставленной таблицы
    _LANMAP_ERROR_KEY = "lanmap_error"               # таблица не поставилась: причина (карточка, preflight)

    def lan_off(self, slots=None) -> tuple[str, str]:
        """(причина, ключ conf, которым её чинить), почему адреса в туннеле
        выключены целиком; ("", "") — включены."""
        return self.agent.lanmap.lan_off(slots)

    def lan_space_problem(self) -> str:
        """Причина, по которой адреса в туннеле выключены целиком, или "" (lan_off)."""
        return self.agent.lanmap.space_problem()

    def lan_map_entries(self) -> list:
        """Записи таблицы по всем слотам с подсетями; пространство неисправно — пусто."""
        return self.agent.lanmap.entries()

    def lan_twins(self, gw, slots=None) -> list[tuple[str, str]]:
        """[(настоящая, в туннеле)] подсетей слота, которые стоят в таблице."""
        return self.agent.lanmap.twins(gw, slots)

    def lan_space_card(self, gw) -> dict:
        """Для карточки слота: {'problem', 'key', 'error', 'issues'}."""
        return self.agent.lanmap.space_card(gw)

    def lan_items_twinned(self, gw, items) -> list[dict]:
        """Записи SMB слота — с адресами в туннеле."""
        return self.agent.lanmap.items_twinned(gw, items)
