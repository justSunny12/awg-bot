"""events.py — что выпускает модуль backups: снятая копия (полная и частичная; ушедшая письмом — без
события), пропущенная месячная копия без фразы, отказ копии службой хоста (причина `host` — единственная,
которую модуль выпускает: занятость подключением и сменой ключей копия такта пережидает молча, кнопке —
отказ `busy`; без фразы копия по отметке не снимается, а месячная говорит `evt_backup_missed`), копия сервера,
присланная через шлюз и отложенная (вопрос администратору), итог восстановления и выход шлюзов на связь
после него. Действия «после доставки» (`ACKS`): копия такта доставлена (`backups.delivered`) или чат
отверг её насовсем (`backups.refused`) — то же, что операция `delivered`; о пропуске месяца сказано
(`backups.missed_told`). Отметок «уже сказано» каталога нет: месяц пропуска — ключ своей таблицы
состояния, вопрос о копии через шлюз ждёт один (нить каталога: свежий замещает ждущий)."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_backup_copy_relayed, evt_backup_done, evt_backup_gateway_back,
                                 evt_backup_gateway_not_back, evt_backup_missed, evt_backup_partial,
                                 evt_backup_refused, evt_backup_restore_done, evt_backup_restore_failed)

EMITS: Final = (evt_backup_copy_relayed, evt_backup_done, evt_backup_gateway_back, evt_backup_gateway_not_back,
                evt_backup_missed, evt_backup_partial, evt_backup_refused, evt_backup_restore_done,
                evt_backup_restore_failed)
DELIVERED: Final = "backups.delivered"
REFUSED: Final = "backups.refused"
MISSED_TOLD: Final = "backups.missed_told"
ACKS: Final = frozenset({DELIVERED, REFUSED, MISSED_TOLD})
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "DELIVERED", "EMITS", "MISSED_TOLD", "ONCE", "REFUSED"]
