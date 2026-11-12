"""lanmap_sync.py — адреса в туннеле: сверка таблицы `inet awg_lan_map` вместе
с таблицами и правилами слотов, такт живости и старт (таблица).

Тело — у модуля слотов агента (`agent/slots/lanmap/_sync.py`); здесь прежние имена.
"""

from __future__ import annotations


class LanMapSyncMixin:
    """Сверка таблицы адресов в туннеле и старт."""

    def lan_map_ensure(self, slot_policy: bool = True) -> bool:
        """Таблицы и правила слотов с подсетями, MSS-кламп и таблица awg_lan_map.
        False — что-то не поставлено."""
        return self.agent.lanmap.ensure(slot_policy)

    def lan_map_tick(self, slot_policy: bool = True) -> None:
        """Такт живости: первый и каждый 10-й — сверка таблицы."""
        self.agent.lanmap.tick(slot_policy)

    def lan_map_up(self) -> bool:
        """Таблица с записями стоит: текст поставлен без отказа и есть в ядре."""
        return self.agent.lanmap.up()

    def lan_map_startup(self) -> None:
        """Старт бота: таблицы слотов и awg_lan_map — на место до первого такта."""
        self.agent.lanmap.startup()
