"""server.py — сборка агента: модули получают ядро, часы и соседей.

Модуль соседей не ищет: исполнение чужого договора ему отдаёт сборка. Пока
часть областей живёт в прежнем слое, то, что модулям от них нужно, приходит
портами — их отдаёт прежний слой, когда собирает агента над своей базой.
Область переехала — порт здесь заменяется договором её модуля; прежний слой
этот порт отдавать перестаёт.

Собранный агент один на базу: у модулей общее ядро, а значит — одна
транзакция потока и один порядок записи.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.access.ops import Access
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.mail import ops as mail_ops
from awgbot.agent.subscription import ops as subscription_ops
from awgbot.agent.traffic import ops as traffic_ops


class Agent:
    """Модули агента одной установки."""

    def __init__(self, kernel: Kernel, *, clock: Clock, owners: access_api.Owners,
                 profiled: Callable[[int], bool] | None = None,
                 completes: Mapping[str, identity_api.Completes] | None = None,
                 subscription: subscription_ops.Ports | None = None,
                 mail: mail_ops.Ports | None = None,
                 traffic: traffic_ops.Ports | None = None) -> None:
        """`owners` — кто чем владеет (профили и устройства): порт прежнего
        слоя, пока модули профилей и устройств не собраны здесь. `profiled` —
        есть ли у участника профиль. `completes` — достройщики кодов с целью
        (`profile`, `holder`); без достройщика такой код через `identity.claim`
        не открывается. `subscription` — порты модуля подписок (без них модуля нет).
        `mail` — почтовый транспорт, настройки почты и тексты писем от сборки; без
        них модуля почты нет. `traffic` — порты модуля трафика; не названы — модуля
        трафика в сборке нет."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        self.identity: Final = Identity(kernel, clock=clock, completes=dict(completes or {}), profiled=profiled)
        self.access: Final = Access(identity=self.identity, owners=owners, snapshot=kernel.snapshot)
        # роли актора — его же ответом `whoami`: модулю подписок их спрашивать только у вызова с провода
        self.subscription: Final = (None if subscription is None else subscription_ops.Subscription(
            kernel, clock=clock, ports=subscription, who=lambda: self.access.whoami().roles))
        self.mail: Final = None if mail is None else mail_ops.Mail(kernel, clock=clock, ports=mail)
        self.traffic: Final = None if traffic is None else traffic_ops.Traffic(kernel, clock=clock, ports=traffic)
