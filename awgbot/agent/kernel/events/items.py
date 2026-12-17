"""items.py — слова очереди событий у агента: те же объекты, что в общих словах провода (`proto/eventq`),
и перевод адресата в строку таблицы.

В таблице `ev_outbox` адресат лежит ролью и номером участника; «держатели роли на момент доставки»
(`To.participant is None`) — номером 0.
"""
from __future__ import annotations

import hashlib
from typing import Final, cast

from awgbot.proto.eventq import (ACKED, DELIVERED, EXPIRED, FAILED, FAILED_NETWORK, FAILED_OTHER, NEW, OUTCOMES,
                                 REPLACED, STATES, Channel, Outcome, Role, State, To, Urgency)

ADMIN: Final = "admin"
CRITICAL: Final = "critical"
# Ключ нити и обновляемого сообщения подписчик получает не длиннее `KEY_MAX` (договор `notify.eventq.Event`).
# Длинный ключ (шаблон с адресом источника) сворачивается при вычислении — началом и хэшем целого: обрезка при
# выдаче склеила бы разные нити с общим началом, и снять нить полученным ключом было бы нечем.
KEY_MAX: Final = 128
_KEY_HASH: Final = 16
# приставка ключей события источника (`of_source`); источник — слот шлюза, 1…`SRC_MAX`; ключ повтора источника —
# 1…`SRC_KEY_MAX` знаков
SOURCE_PREFIX: Final = "gw"
SRC_MAX: Final = 64
SRC_KEY_MAX: Final = 64
# чем строка не сошлась с каталогом (`Row.flaw`; коды — `notify.eventq.FlawCode`)
FLAW_KIND: Final = "kind"
FLAW_VARIANT: Final = "variant"
FLAW_TO: Final = "to"
FLAW_ACTIONS: Final = "actions"
FLAW_FIELDS: Final = "fields"


def of_source(src: int, key: str) -> str:
    """Ключ нити или обновляемого сообщения (`thread`, `live`) события источника `src` (слот шлюза) — в
    пространстве источника: с приставкой `gw<src>:` до свёртки (`fold_key`), чтобы событие шлюза не вытесняло и не
    закрывало события сервера и другого шлюза. Пустой ключ остаётся пустым. Ключ каталога с такого начала не
    начинается: его семейство (текст до первого двоеточия) литеральное и не `gw<цифры>` — правило загрузчика
    каталога. «Один раз» (`dedup`) приставки не получает — он сравнивается вместе с источником строки."""
    return f"{SOURCE_PREFIX}{int(src)}:{key}" if key else ""


def pid_of(to: To) -> int:
    """Номер участника строки: 0 — держатели роли."""
    return int(to.participant) if to.participant is not None else 0


def to_of(role: str, pid: int) -> To:
    """Адресат строки таблицы."""
    return To(cast(Role, role), int(pid) if pid > 0 else None)


def fold_key(key: str) -> str:
    """Ключ не длиннее `KEY_MAX`: длинный — началом и хэшем целого. Свёрнутый ключ остаётся собой."""
    if len(key) <= KEY_MAX:
        return key
    return f"{key[:KEY_MAX - _KEY_HASH - 1]}~{hashlib.sha256(key.encode()).hexdigest()[:_KEY_HASH]}"


__all__ = ["ACKED", "ADMIN", "CRITICAL", "Channel", "DELIVERED", "EXPIRED", "FAILED", "FAILED_NETWORK", "FAILED_OTHER",
           "FLAW_ACTIONS", "FLAW_FIELDS", "FLAW_KIND", "FLAW_TO", "FLAW_VARIANT", "KEY_MAX", "NEW", "OUTCOMES",
           "Outcome", "REPLACED", "Role", "SOURCE_PREFIX", "SRC_KEY_MAX", "SRC_MAX", "STATES", "State", "To", "Urgency",
           "fold_key", "of_source", "pid_of", "to_of"]
