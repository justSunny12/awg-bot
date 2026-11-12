"""words.py — часть пакета reserve (см. __init__): слова для фактов, которые тела
резерва в модулях агента называют без текста.

Тело в агенте замечает факт и зовёт метод этого класса через пространство имён
резерва (объект сервисов); уведомление — адресат, слова и событие каталога —
строится здесь, в прежнем слое, пока доставка не перешла на события.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.notices import reserve as rn
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev


class ReserveWordsMixin:
    def reserve_same_base_notes(self, peer_name: str) -> list[Notification]:
        """Пара сопряжена, а базы серверов — копии одной: администратору, со звуком."""
        return [Notification(tg_id=int(config.ADMIN_ID), text=rn.pair_same_base(peer_name or "резерв"),
                             kind=ev.evt_reservePair_same_base)]
