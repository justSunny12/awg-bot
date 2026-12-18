"""build.py — сборка модуля notify.eventq.

    mailer: Bind[eventq_needs.Mailer] = Bind("notify.eventq.mailer")
    presence: Bind[eventq_needs.Presence] = Bind("notify.eventq.presence")
    dialog: Bind[eventq_needs.Dialog] = Bind("notify.eventq.dialog")
    eventq = eventq_build.build(base, queue=queue, mailer=mailer, presence=presence, dialog=dialog,
                                identity=identity.api)
    …
    mailer.put(mail_serves.Mailer(mail.api, egress, words))     # сервер и шлюз
    presence.put(eventq_serves.Always())                         # сервер; шлюз — gw/mon/serves.py::Presence
    dialog.put(telegram_serves.Dialog(telegram.api))             # во всех ролях

Аргументы (договор сборки сверх общего вида):
- `queue` — очередь событий процесса (`kernel.events.Queue` — тот же объект, чей `emitter` лежит в
  `base.events` модулей): модуль — её подписчики и терминал;
- `mailer`, `presence`, `dialog` — места своих портов; берутся шагом старта и выдачей строк;
- `identity` — договор `identity` (привязки адресата и их отметки для правила «диалог открыт»);
- `monotonic` — часы срока ожидания `wait` (тестам — свои);
- `foreign` — модули роли шлюза (имена на проводе), чьи записи каталога шлюз вправе прислать серверу (`adopt`);
  ядро очереди состава ролей не знает. Не названы — ни одна запись шлюза не годна: событие ляжет с изъяном;
- `sources` — место порта имени шлюза-источника (только сервер; берётся при письме и чтении терминала, раз на
  слот за ответ): простая форма события шлюза называет его первой строкой. Не названо или не привязано — номером
  слота.

Тихие часы — свои объявления `QUIET_*` через `base.conf`, пояс показа (письмо и строки терминала) —
`base.conf.tz()`.

Шаг старта `notify.eventq.channel` (до подъёма сокета): передаёт очереди положение интерфейса
установки — `own_channel_by(presence.own)`; почтальона — `mail_by(mailer,
text=…)` с простой формой события в поясе показа (`base.conf.tz()`); повод ожидания — коммит
`identity` (`wake_on`). Порт `mailer` не привязан — почтальона нет (письма не уходят). Тактов нет:
срок жизни, письма по сроку и уборку ведут такты ядра.
"""
from __future__ import annotations

import time
from datetime import tzinfo
from typing import Callable, Collection

from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.events import Queue, Row
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.notify.eventq import _text
from awgbot.agent.notify.eventq._held import Held
from awgbot.agent.notify.eventq._quiet import Hours
from awgbot.agent.notify.eventq.api import Api
from awgbot.agent.notify.eventq.needs import Dialog, Mailer, Presence, Sources
from awgbot.agent.notify.eventq.ops import EventQ

NAME = "notify.eventq"
IDENTITY = "identity"                 # чей коммит может открыть придержанную строку


def build(base: Base, *, queue: Queue, mailer: Bind[Mailer], presence: Bind[Presence], dialog: Bind[Dialog],
          identity: identity_api.Api, monotonic: Callable[[], float] = time.monotonic,
          foreign: Collection[str] = (), sources: Bind[Sources] | None = None) -> Built[Api]:
    def zone() -> tzinfo:
        return _text.zone(base.conf.tz())

    def texts() -> Callable[[Row], str]:
        """Простая форма строк одного ответа: пояс показа и имена шлюзов — раз на ответ."""
        return _text.Plain(zone(), sources.get() if sources is not None and sources.bound else None)

    def text(row: Row) -> str:                      # письмо — одна строка
        return texts()(row)

    ops = EventQ(queue=queue, held=Held(identity, dialog), hours=Hours(base.conf, base.clock), clock=base.clock,
                 actor=base.actor, texts=texts, monotonic=monotonic, halt=base.halt, foreign=foreign)

    def channel() -> None:
        place = presence.get()
        queue.own_channel_by(place.own)
        if mailer.bound:
            queue.mail_by(mailer.get(), text=text)
        queue.wake_on((IDENTITY,))

    return Built[Api](NAME, Api, ops, starts=(Start("notify.eventq.channel", channel),))


__all__ = ["NAME", "build"]
