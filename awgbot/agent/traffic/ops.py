"""ops.py — исполнитель договора модуля traffic.

Модуль считает и решает; закрытие доступа — у модуля блокировок (`blocks.device_put`, `profile_put`),
состав линков учёта — порт `Links`, журнал пары — порт `Replica`. Отказ хоста при чтении — не «нет»:
интерфейс не прочитан — его пиры ждут следующего такта; таблица учёта не прочитана — базы её дельт не
трогаются. Публичных методов вне `Api` нет; исполнения портов нижних (`serves.py`) зовут закрытые
`_device_leaving`, `_profile_leaving`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId, DeviceSet, ProfileId
from awgbot.agent.traffic import _bonus, _limits, _poll, _reset, _rf, _time, _view
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import (BONUS, BONUS_SETTING, Bonus, BonusText, Deltas, DeltasApplied, DeviceUsage,
                                        Handshake, LimitSet, Live, Online, Polled, ProfileMonth, RfOf, RfShown, Total,
                                        Usage, Ym)
from awgbot.agent.users.model import Leaving, ProfileSet
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes


class Traffic:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._live: Final = _poll.LiveMemo()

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

    def live(self) -> Live:
        return self._live.get(self._ctx)

    def rf_by_profile(self) -> list[RfOf]:
        return _view.rf_by_profile(self._ctx)

    def rf_shown(self) -> RfShown:
        return _view.rf_shown(self._ctx)

    def bonus(self) -> Bonus:
        return _bonus.current(self._ctx.conf.get(BONUS_SETTING))

    def bonus_parse(self, text: BonusText) -> Bonus:
        try:
            return _bonus.parse(text)
        except ValueError:
            raise ApiError("failed", {"why": BONUS}) from None

    # ── пределы ──────────────────────────────────────────────────────────────
    def limit_device_put(self, device: DeviceId, limit: Bytes) -> LimitSet:
        return _limits.device_put(self._ctx, device, int(limit))

    def limit_profile_put(self, profile: ProfileId, limit: Bytes, notify: bool = True) -> LimitSet:
        return _limits.profile_put(self._ctx, profile, int(limit), notify)

    # ── для модулей агента ───────────────────────────────────────────────────
    def period_reset(self, profile: ProfileId) -> None:
        self._period_zero(profile, journal=True)

    def merge(self, source: DeviceId, target: DeviceId) -> None:
        with self._ctx.store.tx():
            self._merge(source, target)

    def _merge(self, source: DeviceId, target: DeviceId) -> None:
        self._ctx.store.merge(source, target)
        self._ctx.replica.get().merged(source, target)
        self._ctx.store.counted()

    def poll(self) -> Polled:
        return _poll.poll(self._ctx)

    def limits_tick(self, quiet: bool = False) -> None:
        _limits.tick(self._ctx, quiet)

    def month_reset(self, month: Ym, force: bool = False) -> bool:
        return _reset.run(self._ctx, month, force=force, quiet=False, journal=True)

    def recheck(self, profiles: ProfileSet) -> None:
        _limits.tick(self._ctx, True, profiles)

    def deltas_apply(self, batch: Deltas, month: Ym) -> DeltasApplied:
        """Приросты, пришедшие журналом: месяц пачки не старше месяца счётчиков — как их записал бы свой
        опрос; старше — в архив того месяца и в период (дельта, снятая до сброса, не ложится в счётчики
        после него: сброс бывает и не 1-го числа). Записи, которой здесь уже нет, — мимо."""
        ctx = self._ctx
        owner = {int(w.device): int(w.profile) for w in ctx.devices.wire()}
        rows = [d for d in batch if int(d.device) in owner]
        if not rows:
            return DeltasApplied(rows=0)
        current = ctx.store.state(_reset.LAST) or _time.month_of(ctx.clock, ctx.conf)
        with ctx.store.tx():
            flows = [(int(d.device), int(d.rx), int(d.tx)) for d in rows if d.rx or d.tx]
            if str(month) < current:
                ctx.store.period_add(flows)
                ctx.store.month_archive_add(str(month), [
                    (int(d.device), owner[int(d.device)], int(d.rx), int(d.tx), int(d.rf_rx), int(d.rf_tx))
                    for d in rows], ctx.clock.moment())
            else:
                ctx.store.add(flows)
                ctx.store.rf_add([(int(d.device), int(d.rf_rx), int(d.rf_tx)) for d in rows if d.rf_rx or d.rf_tx])
            ctx.store.handshakes_raise([(int(d.device), int(ctx.clock.parse(d.handshake).timestamp()))
                                        for d in rows if d.handshake])
            ctx.store.counted()
        return DeltasApplied(rows=len(rows))

    def month_replay(self, month: Ym) -> None:
        _reset.run(self._ctx, month, force=False, quiet=True, journal=False)

    def period_replay(self, profile: ProfileId) -> None:
        self._period_zero(profile, journal=False)

    def rf_transit(self) -> tuple[int, int, str] | None:
        image = self._ctx.host.acct_get()
        if image is None:
            return None
        return _rf.transit(image, str(self._ctx.health.boot().id))

    # ── закрытое: исполнения портов нижних и такты ───────────────────────────
    def _period_zero(self, profile: ProfileId, *, journal: bool) -> None:
        ctx = self._ctx
        ids = [i for d in ctx.devices.of_profile(profile)
               for i in [int(d.id)] + ([int(d.pair)] if d.pair is not None else [])]
        with ctx.store.tx():
            ctx.store.period_zero(ids)
            if journal:
                ctx.replica.get().period_reset(profile)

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

    def _device_leaving(self, device: DeviceId, archive: bool) -> None:
        """Запись снимается: предел (не нулевой) — в историю, строки счётчиков и баз — прочь. Без архива —
        устройства не было. Уходит половина пары переезда (финал снимает первую запись, отмена —
        двойника) — её расход сначала переносится второй записи: расход пары — один, и он не пропадает
        с записью."""
        ctx = self._ctx
        if archive:
            pair = ctx.devices.pair(device)
            if len(pair) >= 2:
                self._merge(device, pair[1].id)
            got = ctx.store.counters([device]).get(int(device))
            if got is not None and got.limit:
                owner = ctx.devices.owners(device).owner
                ctx.store.device_quota_archive(int(device), None if owner is None else int(owner), got.limit,
                                               "deleted", ctx.clock.moment())
        ctx.store.device_drop(int(device))

    def _profile_leaving(self, profile: ProfileId, why: Leaving) -> None:
        """Профиль уходит: квота — в историю (причина закрытия — почему он уходит), строка прочь."""
        ctx = self._ctx
        if ctx.store.quota(profile) is None:
            return
        ctx.store.quota_archive(profile, why, ctx.clock.moment())
        ctx.store.quota_drop(profile)

    def _poll_tick(self) -> None:
        """Такт опроса: опрос, затем пределы. Под следованием запись причин пределов ядро отвергнет —
        такт «пропущен», счётчики к этому моменту уже записаны."""
        _poll.poll(self._ctx)
        _limits.tick(self._ctx, False)

    def _month_tick(self) -> None:
        _reset.job(self._ctx, catchup=False)

    def _catchup_tick(self) -> None:
        _reset.job(self._ctx, catchup=True)


__all__ = ["Traffic"]
