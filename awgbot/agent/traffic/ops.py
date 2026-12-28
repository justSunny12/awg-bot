"""ops.py — исполнитель договора модуля traffic.

Модуль считает и решает; закрытие доступа — у модуля блокировок (`blocks.device_put`, `profile_put`),
состав линков учёта — порт `Links`. Отказ хоста при чтении — не «нет»:
интерфейс не прочитан — его пиры ждут следующего такта; таблица учёта не прочитана — базы её дельт не
трогаются. Публичных методов вне `Api` нет; исполнения портов нижних (`serves.py`) зовут закрытые
`_device_leaving`, `_slot_left`, `_profile_leaving`, такты — `_poll_tick`, `_month_tick`, `_catchup_tick`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId, DeviceSet, ProfileId
from awgbot.agent.traffic import _bonus, _limits, _poll, _reset, _view
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import (BONUS_SETTING, Bonus, DeviceUsage,
                                        Handshake, LimitSet, Online, ProfileMonth, RfState, Total,
                                        Usage)
from awgbot.agent.users.model import Leaving, ProfileSet
from awgbot.proto.types import Bytes


class Traffic:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── чтение ───────────────────────────────────────────────────────────────
    def month(self, profile: ProfileId) -> Usage:
        return _view.month(self._ctx, profile)

    def of_device(self, device: DeviceId) -> DeviceUsage:
        return _view.of_device(self._ctx, device)

    def of_devices(self, profile: ProfileId) -> list[DeviceUsage]:
        return _view.of_devices(self._ctx, profile)

    def of_held(self, holder: ProfileId) -> list[DeviceUsage]:
        return _view.of_held(self._ctx, holder)

    def of_gateways(self) -> list[DeviceUsage]:
        return _view.of_gateways(self._ctx)

    def month_total(self) -> Total:
        return _view.month_total(self._ctx)

    def months(self) -> list[ProfileMonth]:
        return _view.months(self._ctx)

    def online(self) -> list[Online]:
        return _view.online(self._ctx)

    def handshakes(self, devices: DeviceSet) -> list[Handshake]:
        return _view.handshakes(self._ctx, devices)

    def rf_state(self) -> RfState:
        return _view.rf_state(self._ctx)

    def bonus(self) -> Bonus:
        return _bonus.current(self._ctx.conf.get(BONUS_SETTING))

    # ── пределы ──────────────────────────────────────────────────────────────
    def limit_device_put(self, device: DeviceId, limit: Bytes) -> LimitSet:
        return _limits.device_put(self._ctx, device, int(limit))

    def limit_profile_put(self, profile: ProfileId, limit: Bytes, notify: bool = True) -> LimitSet:
        return _limits.profile_put(self._ctx, profile, int(limit), notify)

    # ── для модулей агента ───────────────────────────────────────────────────
    def limit_device_check(self, profile: ProfileId, limit: Bytes) -> None:
        _limits.ceiling_check(self._ctx, int(profile), int(limit))

    def poll_now(self) -> None:
        if _poll.poll_fresh(self._ctx):
            _limits.tick(self._ctx, False)

    def period_reset(self, profile: ProfileId) -> None:
        self._period_zero(profile)

    def _merge(self, source: DeviceId, target: DeviceId) -> None:
        with self._ctx.store.tx(counters=True):
            self._ctx.store.merge(source, target)

    def recheck(self, profiles: ProfileSet) -> None:
        _limits.tick(self._ctx, True, profiles)

    # ── закрытое: исполнения портов нижних и такты ───────────────────────────
    def _period_zero(self, profile: ProfileId) -> None:
        ctx = self._ctx
        ids = [i for d in ctx.devices.of_profile(profile)
               for i in [int(d.id)] + ([int(d.pair)] if d.pair is not None else [])]
        with ctx.store.tx():
            ctx.store.period_zero(ids)
            ctx.store.gone_period_zero(int(profile))

    def _device_born(self, device: DeviceId) -> None:
        """Запись заведена. Двойник переезда (у записи есть пара) рождается с пределом устройства своей
        первой записи: у пары предел один, и после финала, когда первая уйдёт, он остаётся за двойником.
        Остальным записывать нечего — строки ленивые."""
        ctx = self._ctx
        pair = ctx.devices.pair(device)
        if len(pair) < 2:
            return
        got = ctx.store.counters([pair[1].id]).get(int(pair[1].id))
        if got is not None and got.limit:
            ctx.store.limit_put(int(device), got.limit)

    def _slot_left(self, device: DeviceId) -> None:
        """Запись вышла из слота шлюза: её месяц и после снятия — месяц шлюза."""
        with self._ctx.store.tx(counters=True):
            self._ctx.store.slot_left(int(device))

    def _device_leaving(self, device: DeviceId, archive: bool) -> None:
        """Запись снимается: строки счётчиков и баз — прочь, а расход остаётся, с архивом и без. Уходит половина
        пары переезда (финал снимает первую запись) — расход складывается во вторую: устройство остаётся; предела в
        истории нет — у второй записи он тот же, и «снято» было бы ложью. Уходит устройство целиком — расход
        прибавляется снятым устройствам профиля, предел (не нулевой) — в историю (без архива — устройства не было).
        Стоит в слоте шлюза или вышло из него в этом месяце — весь месяц идёт снятым шлюзам. Вышедшее из слота, но
        перешедшее пользователю, — его устройство: у снятых шлюзов предела нет, и снятие обходило бы предел профиля.
        Снятие в окне `devices` проводит так же — двойник половиной пары, затем первую запись одну, — и расход
        прибавляется один раз, и строка истории предела на устройство одна."""
        ctx = self._ctx
        pair = ctx.devices.pair(device)
        if len(pair) >= 2:
            self._merge(device, pair[1].id)
        elif pair and (got := ctx.store.counters([device]).get(int(device))) is not None:
            owner = int(pair[0].profile)
            whose = ctx.users.get(owner)
            if not whose.service:                        # у служебного профиля счёта нет
                with ctx.store.tx(counters=True):
                    if pair[0].gateway or (got.slot_left and whose.admin):
                        ctx.store.gone_gateway_add(owner, got)
                    else:
                        ctx.store.gone_add(owner, got)
            if archive and got.limit:
                ctx.store.device_quota_archive(int(device), owner, got.limit, "deleted", ctx.clock.moment())
        ctx.store.device_drop(int(device))

    def _profile_leaving(self, profile: ProfileId, why: Leaving) -> None:
        """Профиль уходит: квота — в историю (причина закрытия — почему он уходит), строки прочь."""
        ctx = self._ctx
        ctx.store.gone_drop(int(profile))
        if ctx.store.quota(profile) is None:
            return
        ctx.store.quota_archive(profile, why, ctx.clock.moment())
        ctx.store.quota_drop(profile)

    def _poll_tick(self) -> None:
        """Такт опроса: опрос, затем пределы."""
        _poll.poll(self._ctx)
        _limits.tick(self._ctx, False)

    def _month_tick(self) -> None:
        _reset.job(self._ctx, catchup=False)

    def _catchup_tick(self) -> None:
        _reset.job(self._ctx, catchup=True)


__all__ = ["Traffic"]
