"""gateway.py — часть пакета notices (см. __init__): причина отказа почты
агента шлюза и следующий шаг — общие с экранами агента."""

from __future__ import annotations

from awgbot.render.gateway import doc as _doc_words


# причина отказа почты словами и следующий шаг — слова шлюза о документе (render)
mail_why = _doc_words.mail_why
MAIL_FIX_TAIL = _doc_words.MAIL_FIX_TAIL


def keep_received(groups: list[str], at_iso: str) -> str:
    """Переустановка того же устройства: настройки шлюза из копии на сервере
    AWG применены молча — что именно и на какую дату."""
    from awgbot.render import backup as _render
    from awgbot.util import timeutil
    return _render.keep_received(groups, at_iso, tz=timeutil.TZ, ref_at=timeutil.now())


def keep_failed(why: str) -> str:
    """Переустановка того же устройства: настройки с сервера AWG не встали —
    ничего не изменилось, копия на сервере цела, повтор при следующем подключении."""
    from awgbot.render import backup as _render
    return _render.keep_failed(why)
