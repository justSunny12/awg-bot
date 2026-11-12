"""common.py — общее для частей клиента канала: журнал, порт по умолчанию, задержки переподключения, предел сдачи."""
from __future__ import annotations

import logging

from awgbot.common import gwlink as shared_rules

# имя журнала — прежнее (по нему строки канала узнают в журнале службы)
log = logging.getLogger("awgbot.runtime.linkclient.common")

# Возможности агента — контракт канала списком имён, не номером версии: сервер
# проверяет одним `in`. Пустой список — агент прежних версий.
# cfg1 — документ cfg / cfg_ack; confirm1 — подтверждение в чате (ключи линка,
# аплинк); token1 — раздел token (токен бота шлюза); keep1 — копия настроек
# шлюза на сервере (keep / keep_ok / keep_back / keep_none); upd1 — команда
# набора обновлений (upd / upd_ack / upd_commit / upd_revert)
# rsvtg1 — выход в Telegram через awgrsv при мёртвом аплинке (основа смотрит именно эти возможности)
CAPS: tuple[str, ...] = ("cfg1", "confirm1", "token1", "keep1", "upd1", "rekey2", "join1", "rsv1", "quo1", "rsvtg1")

DEFAULT_PORT = shared_rules.DEFAULT_PORT
# 5 с → 15 → 45 → 135 → 300, каждый шаг × uniform(0.6, 1.4). Потолок пять минут:
# линк лежит редко и надолго, а долбиться в него чаще незачем.
_BACKOFF = (5, 15, 45, 135, 300)
SEND_TIMEOUT = 30       # с — drain не дождался: ВПС не читает, сессия мёртвая
