"""eventmail.py — почтальон очереди событий: письмо администратору по событию.

Очередь событий агента сама решает, когда событию нужно письмо (канал не ответил
на событие с письмом «сразу»; срочное событие никто не подтвердил за срок
эскалации), и отдаёт его почтальону. Почтальон рисует событие простой формой
шаблона (без шаблона или при событии не по каталогу — запасной строкой с именем)
и шлёт прежним запасным каналом почты; почта выключена или ящика нет — письмо
не ушло, очередь попробует снова по следующему поводу.

У шлюза без бота своего интерфейса нет вовсе: письмо — основной канал
(`gateway_mailer`, `wire_nobot`), ждущее читает `sudo awg-bot events --pending`.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Callable, Final

from awgbot.proto.eventq import Event
from awgbot.render import events as render

log = logging.getLogger("awgbot.eventmail")

LATE: Final = timedelta(seconds=90)               # письмо позже — с моментом самого события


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


def gateway_mailer(services, tz: Callable[[], tzinfo]) -> Callable[[Event], bool]:
    """Почтальон шлюза без бота: письмо — его основной канал, переключателя «запасное письмо» он
    не спрашивает (как прежняя почта шлюза без бота). Ящик не настроен или прямого выхода наружу
    нет — письмо не ушло, событие ждёт следующего такта; в письме — причина «у шлюза нет бота» и
    момент события."""
    from awgbot.common.alertmail import WHY_GW_NOBOT
    told: set[int] = set()                            # «ящик не настроен» — строкой раз на событие

    def send(event: Event) -> bool:
        if not services.email_configured():
            if event.seq not in told:
                told.add(event.seq)
                log.warning("ящик шлюза не настроен — событие %s ждёт в очереди (sudo awg-bot events --pending)",
                            event.name)
            return False
        if services.egress_probe() is None:
            return False                              # прямого выхода наружу нет — следующий такт
        services.email_send_alert(text_of(event, tz()), why=WHY_GW_NOBOT, **_queued(event))
        return True
    return send


def _queued(event: Event) -> dict[str, str]:
    """Момент события — в письмо, если оно уходит не сразу (ждало выхода наружу или ящика)."""
    try:
        at = datetime.fromisoformat(str(event.at))
    except ValueError:
        return {}
    waited = datetime.now(at.tzinfo or timezone.utc) - at
    return {"queued": str(event.at)} if waited > LATE else {}


# действия «после доставки», которые шлюз без бота исполняет при выпуске: от них зависит, скажется ли
# следующая тревога серии (взвод) и её отбой (снятие), а подтверждать событие у него некому
NOBOT_EAGER: Final = ("gw.streak_armed", "gw.streak_disarmed")


def wire_nobot(services, tz: Callable[[], tzinfo], loop: asyncio.AbstractEventLoop) -> None:
    """Очередь событий шлюза без бота: своего интерфейса нет — письмо уходит первым же поводом
    (выпуск события будит такт писем, не дожидаясь минутного), действия серий — при выпуске."""
    events = services.agent.events
    events.own_channel_by(lambda: False, eager=NOBOT_EAGER)
    events.mail_by(gateway_mailer(services, tz))

    async def mail() -> None:
        try:
            await asyncio.to_thread(events.escalate)
        except Exception as e:                        # noqa: BLE001 — письмо не роняет выпуск
            log.warning("письмо по событию шлюза: %s", e)

    def wake() -> None:                               # из нити коммита: только поставить такт в цикл
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(mail()))
    events.on_emitted(wake)
