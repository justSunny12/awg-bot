"""common.py — общее для частей клиента канала: журнал, порт по умолчанию, задержки переподключения, предел сдачи."""
from __future__ import annotations

import logging

from awgbot.common import gwlink as shared_rules
from awgbot.common.gwchan import id1

# имя журнала — прежнее (по нему строки канала узнают в журнале службы)
log = logging.getLogger("awgbot.runtime.linkclient.common")

# Возможности агента — контракт канала списком имён, не номером версии: сервер
# проверяет одним `in`. Пустой список — агент прежних версий.
# cfg1 — документ cfg / cfg_ack; confirm1 — подтверждение в чате (ключи линка,
# аплинк); token1 — раздел token (токен бота шлюза); keep1 — копия настроек
# шлюза на сервере (keep / keep_ok / keep_back / keep_none); upd1 — команда
# набора обновлений (upd / upd_ack / upd_commit / upd_revert)
# rsvtg1 — выход в Telegram через awgrsv при мёртвом аплинке (основа смотрит именно эти возможности;
# в hello её нет, пока у шлюза нет своего бота: выходить в Telegram некому);
# id1 — новая форма канала (`common/gwchan/id1.py`): шлюз объявляет её всегда,
# говорит ею — когда её назвал и сервер
CAPS: tuple[str, ...] = id1.gateway_caps()
BOT_ONLY: tuple[str, ...] = ("rsvtg1",)

# Слова шлюза, которые сервер разбирает в сессии сопряжения (ответы смены
# ключей); любое другое слово там сервер считает нарушением и рвёт сессию —
# вместе с ней пропадает код на экране шлюза. Пока сессия — сопряжения,
# отправка пропускает только их (outbox._send).
JOIN_WORDS: frozenset[str] = frozenset({"link_ack", "link_done"})

DEFAULT_PORT = shared_rules.DEFAULT_PORT
# 5 с → 15 → 45 → 135 → 300, каждый шаг × uniform(0.6, 1.4). Потолок пять минут:
# линк лежит редко и надолго, а долбиться в него чаще незачем.
_BACKOFF = (5, 15, 45, 135, 300)
SEND_TIMEOUT = 30       # с — drain не дождался: ВПС не читает, сессия мёртвая
