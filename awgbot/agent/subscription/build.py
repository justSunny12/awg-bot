"""build.py — сборка модуля subscription (сервер).

    subscription = subscription_build.build(base, users=users.api, devices=devices.api, blocks=blocks.api,
                                            traffic=traffic.api, mail=mail.api, access=access.api,
                                            words=render_mail)
    …
    # исполнение порта нижнего (перечень мест — у `users`, в порядке слоёв):
    #   users.Dependents — subscription_serves.Dependents(subscription.api)

Аргументы (договор сборки сверх общего вида):
- `users` — `get`, `owners`, `person`, `service` (служебный профиль — по номеру); `devices` — `of_profile`;
  `blocks` — `profile_put`, `device_put`, `profile_reasons` (причина `paused` — условию «можно
  приостановить»; ручные причины — скрыта ли приостановка администратора от владельца и держателя),
  `profiles_with` (та же причина `paused` списку подписок — одним чтением на все профили), `device_reasons`
  («устройство открыто совсем»);
  `traffic` — `period_reset`; `mail` — `resume_where`, `unread_take`, `reply`; `access` — `whoami`
  (кто действует: владелец снимает только свою приостановку; администратору о взятой им самим
  отсрочке не говорится; приостановку администратора под тихой блокировкой видит только он — чтения
  подписки спрашивают лишь при ней; вызов без актора — свой процесс, как администратор);
- `words` — поставщик слов ответа на письмо с принятым кодом (`_words.Words.resumed_letter`) — модуль
  слов писем (`render/mail.py`), тот же, что у `notify.mail`.
Исполнение порта нижнего (`serves.Dependents`) строится над `Built.api` этой сборки — над чужим
объектом отказ сборки (`AssemblyError`).

Из `base`: ядро (таблицы `store/schema.py`, состояние `st_subscription` — отметка начисления дней
объявления), часы, пояс показа `base.conf.tz()` (дни приостановки, отсрочки и объявления и сдвиг
периода на день, неделю, месяц и год — календарные, `_time.Time`), настройки `model.SETTINGS`, выпуск событий `events.EMITS`, актор
вызова.

Модуль объявляет ядру такты `subscription.expiry`, `subscription.mail_codes` (`jobs.py`). Шагов старта,
замечаний, проверок настроек и действий «после доставки» нет.
"""
from __future__ import annotations

from awgbot.agent.access import api as access_api
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.subscription import _merge
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._words import Words
from awgbot.agent.subscription.api import Api
from awgbot.agent.subscription.events import ONCE
from awgbot.agent.subscription.jobs import jobs
from awgbot.agent.subscription.ops import Subscription
from awgbot.agent.subscription.store import MODULE, Store
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api

NAME = MODULE


def build(base: Base, *, users: users_api.Api, devices: devices_api.Api, blocks: blocks_api.Api,
          traffic: traffic_api.Api, mail: mail_api.Api, access: access_api.Api, words: Words) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf, events=base.events,
              actor=base.actor, users=users, devices=devices, blocks=blocks, traffic=traffic, mail=mail,
              access=access, words=words)
    ops = Subscription(ctx)
    return Built[Api](NAME, Api, ops, jobs=jobs(base.conf, expiry=ops._expiry_tick, mail=ops._mail_tick), once=ONCE,
                      merge={"main": lambda m: _merge.step(ctx.store, m)})


__all__ = ["NAME", "build"]
