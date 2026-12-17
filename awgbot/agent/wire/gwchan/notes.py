"""notes.py — формы полей уведомления шлюза серверу: слово `note` (шлюз → сервер) и ответ `note_ack`.

Уведомление — строка очереди событий шлюза администратору (`gw.notes`): имя события и вариант по форме каталога
(`proto.events_records`), поля — JSON-объект, кнопки — список. Есть ли такая запись в каталоге сервера и годна ли она
шлюзу, решает приём сервера, не форма: слово по форме несёт и событие, которого сервер не знает (шлюз новее в
пределах линии) — оно ляжет запасным шаблоном.

Предел полей — `FIELDS_MAX` знаков (предел поля строки очереди) и `FIELDS_BYTES` байт UTF-8: поля уходят в слове
объектом, и слово с полями в пределе укладывается в строку конверта (`envelope.MAX_LINE` после base64) с остальными
полями и добивкой. Длиннее — не по форме, без обрезки: обрезанные поля — другое событие.
"""
from __future__ import annotations

import json
import re
from typing import Final

from awgbot.agent.wire.gwchan.forms import FormError
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.events_records import FIELDS_MAX, variant_formed, well_formed

FIELDS_BYTES: Final = 150_000                    # байт UTF-8 полей в слове (base64 — 200 000 знаков из MAX_LINE)
ACTIONS_MAX: Final = 8                           # кнопок у события
ACTION_MAX: Final = 32                           # знаков имени кнопки
_ACTION: Final = re.compile(r"[a-z]+:[a-z][a-z0-9_]*")


def kind(v: Json) -> Json:
    """Имя события по форме каталога."""
    if not isinstance(v, str) or not well_formed(v):
        raise FormError("note_kind")
    return v


def variant(v: Json) -> Json:
    """Вариант по форме каталога; пусто — без варианта."""
    if not isinstance(v, str) or not variant_formed(v):
        raise FormError("note_variant")
    return v


def fields(v: Json) -> Json:
    """Поля события: JSON-объект в пределах `FIELDS_MAX` знаков и `FIELDS_BYTES` байт."""
    if not isinstance(v, dict):
        raise FormError("note_fields")
    try:
        text = json.dumps(v, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        raise FormError("note_fields") from None
    if len(text) > FIELDS_MAX or len(text.encode("utf-8")) > FIELDS_BYTES:
        raise FormError("note_fields")
    return v


def actions(v: Json) -> Json:
    """Кнопки события: список, не больше `ACTIONS_MAX`; имя не по форме — отброшено, повтор — схлопнут."""
    if not isinstance(v, list):
        raise FormError("note_actions")
    out: list[Json] = []
    for a in v[:ACTIONS_MAX]:
        if isinstance(a, str) and len(a) <= ACTION_MAX and _ACTION.fullmatch(a) is not None and a not in out:
            out.append(a)
    return out


__all__ = ["ACTIONS_MAX", "ACTION_MAX", "FIELDS_BYTES", "actions", "fields", "kind", "variant"]
