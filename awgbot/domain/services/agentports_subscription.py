"""agentports_subscription.py — порты модуля подписок над прежним слоем.

Профили, устройства, причины блокировки и периодный трафик ещё живут в
прежнем слое: модулю подписок их отдают отсюда, теми же методами, которыми
пользовался прежний код сроков и приостановок. Область переехала — её порт
отсюда уходит, сборка берёт договор её модуля.

Настройки читаются при каждом обращении модуля: правка из чата действует сразу,
подмены тестов (`config`, `settings`) — тоже.
"""
from __future__ import annotations

from awgbot.agent.blocks import DEVICE_TRAFFIC_ANY
from awgbot.agent.blocks.model import BITS
from awgbot.agent.subscription.ops import Conf, Dev, Facts, Ports


class _Profiles:
    def __init__(self, services) -> None:
        self._db = services.db

    @staticmethod
    def _facts(c) -> Facts:
        return Facts(profile=int(c.id), name=str(c.name), service=bool(c.is_service),
                     active=c.activation_status == "active", paused=bool(int(c.block_reason) & BITS["paused"]))

    def facts(self, profile: int) -> Facts | None:
        c = self._db.get_client(profile)
        return None if c is None else self._facts(c)

    def owners(self) -> list[Facts]:
        return [self._facts(c) for c in self._db.list_clients(include_service=False)]


class _Devices:
    def __init__(self, services) -> None:
        self._db = services.db

    @staticmethod
    def _dev(d) -> Dev:
        mask = int(d.block_reason)
        return Dev(device=int(d.id), holder=d.holder_client_id, traffic=bool(mask & int(DEVICE_TRAFFIC_ANY)),
                   blocked=mask != 0)

    def of(self, profile: int) -> list[Dev]:
        return [self._dev(d) for d in self._db.list_devices(profile)]

    def get(self, device: int) -> Dev | None:
        d = self._db.get_device(device)
        return None if d is None else self._dev(d)


class _Blocks:
    """Причины — прежними методами блокировок: пара переезда, DROP в ядре и
    эпизод блокировки — их забота."""

    def __init__(self, services) -> None:
        self._s = services

    def profile_put(self, profile: int, reason: str, on: bool) -> None:
        bit = BITS[reason]
        if on:
            self._s._client_set_block(profile, bit)
        else:
            self._s._client_clear_block(profile, bit)

    def profile_mark(self, profile: int, reason: str, on: bool) -> None:
        bit = BITS[reason]
        if on:
            self._s.db.client_mask_apply(profile, or_bits=bit)
        else:
            self._s.db.client_mask_apply(profile, and_bits=~bit)

    def device_put(self, device: int, reason: str, on: bool) -> None:
        bit = BITS[reason]
        if on:
            self._s._device_set_block(device, bit)
        else:
            self._s._device_clear_block(device, bit)


class _Traffic:
    def __init__(self, services) -> None:
        self._db = services.db

    def period_reset(self, profile: int) -> None:
        self._db.reset_period_traffic(profile)


class _Codes:
    def new(self) -> str:
        from awgbot.infra import email_resume         # подменяют тесты — берётся при каждом коде
        return email_resume.generate_code()


def conf() -> Conf:
    from awgbot.common import config, settings
    return Conf(kinds=tuple(config.PERIOD_CHOICES),
                thresholds=tuple(int(m) for m, _label in config.NOTIFY_THRESHOLDS_MINUTES),
                grace_days=settings.get_int("grace.grace_days", 14),
                pause_year_days=settings.get_int("pause.pause_max_total_days", 28),
                pause_month_days=settings.get_int("pause.monthly_pause_days", 2))


def ports(services) -> Ports:
    return Ports(profiles=_Profiles(services), devices=_Devices(services), blocks=_Blocks(services),
                 traffic=_Traffic(services), codes=_Codes(), conf=conf)
