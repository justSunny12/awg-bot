"""eventmail.py — почтальон очереди событий: письмо администратору по событию.

Очередь событий агента сама решает, когда событию нужно письмо (канал не ответил
на событие с письмом «сразу»; срочное событие никто не подтвердил за срок
эскалации), и отдаёт его почтальону. Почтальон рисует событие простой формой
шаблона (без шаблона или при событии не по каталогу — запасной строкой с именем)
и шлёт прежним запасным каналом почты; почта выключена или ящика нет — письмо
не ушло, очередь попробует снова по следующему поводу.
"""
from __future__ import annotations

import logging
from datetime import tzinfo
from typing import Callable

from awgbot.proto.eventq import Event
from awgbot.render import events as render

log = logging.getLogger("awgbot.eventmail")


def text_of(event: Event, tz: tzinfo) -> str:
    """Простая форма события для письма."""
    tpl = None if event.flaw else render.find(event.kind, event.variant, event.role)
    if tpl is None:
        return render.plain(render.fallback(event.name))
    try:
        return tpl.plain(event.fields, tz)
    except Exception as e:                            # noqa: BLE001 — слова не теряют письмо
        log.error("шаблон события %s отказал: %s", event.name, e)
        return render.plain(render.fallback(event.name))


def mailer(services, tz: Callable[[], tzinfo], *, ready: Callable[[], bool] | None = None) -> Callable[[Event], bool]:
    """Почтальон над прежним запасным каналом почты сервисов; ответ — ушло ли письмо. `ready` —
    есть ли смысл пробовать сейчас (у шлюза — есть ли прямой выход наружу): нет — письмо не
    пробуется, очередь попробует по следующему поводу."""
    def send(event: Event) -> bool:
        if not services.email_alert_fallback_enabled():
            return False
        if ready is not None and not ready():
            return False
        services.email_send_alert(text_of(event, tz()))
        return True
    return send
