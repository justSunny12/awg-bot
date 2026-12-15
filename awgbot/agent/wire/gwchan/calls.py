"""calls.py — формы слов вызова агента шлюза через сервер: `call` (сервер → шлюз) и `ret` (шлюз → сервер).

Тело вызова — строка провода агента (`proto/frame.py`: запрос или пачка запросов, ответ или пачка ответов) как
есть, без перевода строки: второго формата нет, шлюз разбирает её тем же кадром, что и строки своего сокета. Номер
вызова `id` даёт сервер и по нему сводит ответ с запросом; номер запроса внутри строки — его же, шлюз его не меняет.

Предел строки — `RPC_MAX` байт UTF-8: слово с телом длиннее не собирается (`kinds.build` — `WordError("form")`,
отказ отправителю) и не принимается (обязательное поле не по форме — слово отброшено). Строка провода не
обрезается никогда: обрезанный запрос — другой запрос, обрезанный ответ — битый. Предел выбран так, чтобы слово с
телом в пределе укладывалось в строку конверта (`envelope.MAX_LINE` после base64), даже если каждый знак тела при
укладке в JSON слова экранируется вдвое.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.agent.wire.gwchan.forms import FormError
from awgbot.agent.wire.gwchan.kinds import Json

RPC_MAX: Final = 64 * 1024                       # байт UTF-8 строки провода в поле
_CALL_ID: Final = re.compile(r"[0-9a-f]{16}")
_CONTROL: Final = re.compile(r"[\x00-\x1f]")


def call_id(v: Json) -> Json:
    """Номер вызова: 16 hex строчными."""
    if not isinstance(v, str) or _CALL_ID.fullmatch(v) is None:
        raise FormError("call_id")
    return v


def rpc(v: Json) -> Json:
    """Строка провода агента: непустая, не длиннее `RPC_MAX` байт UTF-8; длиннее — не по форме, без обрезки."""
    # управляющих знаков в строке провода не бывает (JSON их экранирует), а в слове каждый из них вырос бы вшестеро
    # и вывел бы слово за строку конверта
    if not isinstance(v, str) or not v or _CONTROL.search(v) is not None:
        raise FormError("rpc")
    try:
        size = len(v.encode("utf-8"))
    except UnicodeEncodeError:                   # одиночный суррогат: такой строки провод не пишет
        raise FormError("rpc") from None
    if size > RPC_MAX:
        raise FormError("rpc")
    return v


__all__ = ["RPC_MAX", "call_id", "rpc"]
