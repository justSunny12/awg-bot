"""
services — бизнес-логика: склейка db + awg + configgen.

Пакет из миксинов по областям (модули blocks, clients, devices, reconcile,
firewall, status; пакеты gateway_link, gwchannel, routing, subscription, traffic);
общая основа — base.py, типы и исключения — types.py. Снаружи импортируют по-прежнему из awgbot.domain.services.

Слой синхронный (db и awg блокирующие). Async-слой (хендлеры, планировщик)
вызывает эти методы через asyncio.to_thread, чтобы exec не морозил loop.
Поэтому services НЕ шлют сообщения сами, а возвращают список Notification —
их рассылает async-слой.

Здесь живут потоки, спроектированные ранее: создание пользователя с инвайтом,
активация, добавление/удаление устройства с откатом, продление с остатком,
опрос трафика, проверка сроков, реконсиляция состава пиров и блокировок,
карантин чужих пиров.
"""

from __future__ import annotations

from awgbot.domain.migration import MigrationMixin
from awgbot.domain.selfupdate import SelfUpdateMixin
from awgbot.domain.fleet import FleetMixin
from awgbot.domain.mailmix import MailMixin
from awgbot.domain.backup import BackupMixin
from awgbot.domain.privatedns import PrivateDnsMixin
from awgbot.domain.services.types import (
    BYTES_PER_GB, SECONDS_PER_DAY,
    ServiceError, LimitReached, Notification, ClientCreated, ActivationResult,
    RoutingAddResult, DeviceCreated, FriendActivation, GuestUpgrade, PauseCredit,
    ExtendResult, DaysExtension,
)
from awgbot.domain.services.base import ServicesBase
from awgbot.domain.services.status import StatusMixin
from awgbot.domain.services.health import HealthMixin
from awgbot.domain.services.backups import BackupsMixin
from awgbot.domain.services.blocks import BlocksMixin
from awgbot.domain.services.clients import ClientsMixin
from awgbot.domain.services.devices import DevicesMixin
from awgbot.domain.services.subscription import SubscriptionMixin
from awgbot.domain.services.traffic import TrafficMixin
from awgbot.domain.services.reconcile import ReconcileMixin
from awgbot.domain.services.firewall import FirewallMixin
from awgbot.domain.services.sshaccess import SshAccessMixin
from awgbot.domain.services.gateway_link import GatewayLinkMixin
from awgbot.domain.services.gwchannel import GwChannelMixin
from awgbot.domain.services.routing import RoutingMixin
from awgbot.domain.services.gwjoin import GwJoinMixin
from awgbot.domain.services.adminaccess import AdminAccessMixin
from awgbot.domain.services.reserve import ReserveMixin


class Services(ServicesBase, StatusMixin, HealthMixin, BackupsMixin, BlocksMixin, ClientsMixin, DevicesMixin,
               SubscriptionMixin, TrafficMixin, ReconcileMixin, FirewallMixin, SshAccessMixin,
               GatewayLinkMixin, GwChannelMixin, RoutingMixin, GwJoinMixin,
               FleetMixin, SelfUpdateMixin, MailMixin, BackupMixin, MigrationMixin, PrivateDnsMixin,
               ReserveMixin, AdminAccessMixin):
    """Сборка из миксинов по областям: каждый — свой модуль пакета, тела
    методов те же, что были в одном файле. Порядок баз — порядок разделов
    прежнего services.py."""


# Наружу — только своё: класс, исключения, типы результатов и две константы.
# Модули (config, awg, timeutil…) и енумы снаружи берут из их собственных
# пакетов, а не через services — прежний файл отдавал их лишь побочно.
__all__ = [
    "Services", "ServiceError", "LimitReached", "Notification",
    "ClientCreated", "ActivationResult", "RoutingAddResult", "DeviceCreated",
    "FriendActivation", "GuestUpgrade", "PauseCredit", "ExtendResult", "DaysExtension",
    "BYTES_PER_GB", "SECONDS_PER_DAY",
]
