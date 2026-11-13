"""words.py — часть пакета reserve (см. __init__): события для фактов, которые тела
резерва в модулях агента замечают через пространство имён резерва (объект сервисов).

Тело в агенте замечает факт и зовёт метод этого класса; событие каталога — имя и
поля — выпускается здесь, в очередь событий агента: слова собирает интерфейс.
"""
from __future__ import annotations

from awgbot.proto import events as ev


class ReserveWordsMixin:
    def reserve_same_base_tell(self, peer_name: str) -> None:
        """Пара сопряжена, а базы серверов — копии одной: администратору, со звуком."""
        self.agent.events.emit(ev.evt_reservePair_same_base, "", {"peer": peer_name or "резерв"})
