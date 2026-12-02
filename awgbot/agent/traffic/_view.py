"""_view.py — чтения модуля traffic: трафик профиля и устройств, месяц сервера, «на связи».

Каждое чтение — одним снимком базы. «На связи» у значка устройства, в перечне и в счётчике главной —
один опорный момент (`_poll.reference`). Пара переезда — суммой обеих записей, предел — её (у пары он
один), рукопожатие — самое свежее; в перечне «на связи» она — одно устройство.
"""
from __future__ import annotations

from typing import Iterable, Sequence

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import _limits, _poll, _rf, _time
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import (NO_DEVICE, ONLINE_AFTER, DeviceUsage, Flow, Handshake, Online, ProfileMonth,
                                        RfOf, RfShown, Total, Usage)
from awgbot.agent.traffic.store import NO_QUOTA, Counters
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes


def _flow(rx: int, tx: int) -> Flow:
    return Flow(rx=Bytes(rx), tx=Bytes(tx))


def _sum(rows: Iterable[Counters]) -> tuple[Flow, Flow, Flow]:
    """(месяц, период, через шлюзы) по строкам."""
    rows = list(rows)
    return (_flow(sum(r.rx_month for r in rows), sum(r.tx_month for r in rows)),
            _flow(sum(r.rx_period for r in rows), sum(r.tx_period for r in rows)),
            _flow(sum(r.rf_rx for r in rows), sum(r.rf_tx for r in rows)))


def month(ctx: Ctx, profile: ProfileId) -> Usage:
    with ctx.store.snapshot():
        ctx.users.get(profile)                           # нет профиля — его отказ `no_profile`
        quota = ctx.store.quota(profile) or NO_QUOTA
        rows = ctx.store.counters(_limits.records(ctx.devices.of_profile(profile)))
    m, p, rf = _sum(rows.values())
    return Usage(profile=profile, limit=Bytes(quota.limit), bonus=Bytes(quota.bonus), bonus_granted=quota.granted,
                 month=m, period=p, rf_month=rf)


def _usage(ctx: Ctx, ids: Sequence[int], owner: ProfileId, rows: dict[int, Counters], quota_limit: int,
           ref: float, limit_s: int) -> DeviceUsage:
    got = [rows[i] for i in ids if i in rows]
    own = rows.get(ids[0])
    seen = [r.handshake for r in got if r.handshake]
    m, p, rf = _sum(got)
    last = max(seen) if seen else None
    return DeviceUsage(device=ids[0], limit=Bytes(own.limit if own else 0), profile_limit=Bytes(quota_limit),
                       month=m, period=p, rf_month=rf,
                       last_handshake=_time.moment_of(ctx.clock, last) if last else None,
                       online=_poll.on_air(last, ref, limit_s) if last else False)


def _ids(d: Device) -> list[int]:
    return [int(d.id)] + ([int(d.pair)] if d.pair is not None else [])


def _many(ctx: Ctx, devices: Sequence[Device]) -> list[DeviceUsage]:
    """Трафик устройств по записи на устройство, с пределом профиля-владельца каждого."""
    rows = ctx.store.counters(i for d in devices for i in _ids(d))
    quotas: dict[int, int] = {}
    for d in devices:
        if int(d.profile) not in quotas:
            quotas[int(d.profile)] = (ctx.store.quota(d.profile) or NO_QUOTA).limit
    ref, limit_s = _poll.reference(ctx), int(ctx.conf.get(ONLINE_AFTER))
    return [_usage(ctx, _ids(d), d.profile, rows, quotas[int(d.profile)], ref, limit_s) for d in devices]


def of_device(ctx: Ctx, device: DeviceId) -> DeviceUsage:
    with ctx.store.snapshot():
        pair = ctx.devices.pair(device)
        if not pair:
            raise ApiError("failed", {"why": NO_DEVICE})
        ids = [int(d.id) for d in pair]
        rows = ctx.store.counters(ids)
        quota = (ctx.store.quota(pair[0].profile) or NO_QUOTA).limit
        ref, limit_s = _poll.reference(ctx), int(ctx.conf.get(ONLINE_AFTER))
    return _usage(ctx, ids, pair[0].profile, rows, quota, ref, limit_s)


def of_devices(ctx: Ctx, profile: ProfileId) -> list[DeviceUsage]:
    with ctx.store.snapshot():
        return _many(ctx, ctx.devices.of_profile(profile))


def of_held(ctx: Ctx, holder: ProfileId) -> list[DeviceUsage]:
    with ctx.store.snapshot():
        return _many(ctx, [h.device for h in ctx.devices.held(holder)])


def of_gateways(ctx: Ctx) -> list[DeviceUsage]:
    with ctx.store.snapshot():
        return _many(ctx, [d for d in ctx.devices.all() if d.gateway and d.visible])


def month_total(ctx: Ctx) -> Total:
    with ctx.store.snapshot():
        rx, tx, rf_rx, rf_tx = ctx.store.sums()
        srx, stx = _rf.month_total(ctx.store)
    # через шлюзы вне профилей — итог сервера минус сумма по устройствам: снятые устройства и первые
    # минуты новых
    outside = max(0, srx + stx - rf_rx - rf_tx)
    return Total(month=_flow(rx, tx), rf_devices=_flow(rf_rx, rf_tx), rf_server=_flow(srx, stx),
                 rf_outside=Bytes(outside))


def months(ctx: Ctx) -> list[ProfileMonth]:
    out: list[ProfileMonth] = []
    with ctx.store.snapshot():
        for prof in ctx.users.owners():                  # порядок списка администратора
            rows = ctx.store.counters(_limits.records(ctx.devices.of_profile(prof.id)))
            m, _p, rf = _sum(rows.values())
            out.append(ProfileMonth(profile=prof.id, month=m, rf_month=rf))
    # по убыванию расхода; сортировка устойчива — при равенстве порядок списка остаётся
    out.sort(key=lambda x: -(int(x.month.rx) + int(x.month.tx)))
    return out


def online(ctx: Ctx) -> list[Online]:
    """Устройства людей на связи. Правило «кто человек» держит агент, а не каждый клиент: шлюз, пара и
    служебный профиль, отданные клиенту признаками, дали бы на главной три счёта с разными правилами."""
    with ctx.store.snapshot():
        ref, limit_s = _poll.reference(ctx), int(ctx.conf.get(ONLINE_AFTER))
        service = int(ctx.users.service())
        # видимая запись — одна на пару, вне окна переезда — каждая; признак шлюза — на обеих записях пары
        devs = [d for d in ctx.devices.all() if d.visible and not d.gateway]
        rows = ctx.store.counters(i for d in devs for i in _ids(d))
    out: list[Online] = []
    for d in devs:
        seen = [hs for i in _ids(d) if i in rows and (hs := rows[i].handshake)]
        last = max(seen) if seen else None
        if last and _poll.on_air(last, ref, limit_s):
            out.append(Online(device=d.id, profile=None if int(d.profile) == service else d.profile,
                              last_handshake=_time.moment_of(ctx.clock, last)))
    return out


def handshakes(ctx: Ctx, devices: Sequence[DeviceId]) -> list[Handshake]:
    rows = ctx.store.counters(devices)
    out: list[Handshake] = []
    for d in devices:
        hs = rows[int(d)].handshake if int(d) in rows else None
        out.append(Handshake(device=d, at=_time.moment_of(ctx.clock, hs) if hs else None))
    return out


def rf_by_profile(ctx: Ctx) -> list[RfOf]:
    with ctx.store.snapshot():
        devs = [d for d in ctx.devices.all() if not d.gateway]
        rows = ctx.store.counters(int(d.id) for d in devs)
    acc: dict[int, list[int]] = {}
    for d in devs:
        c = rows.get(int(d.id))
        if c is not None:
            got = acc.setdefault(int(d.profile), [0, 0])
            got[0] += c.rf_rx
            got[1] += c.rf_tx
    return [RfOf(profile=p, rf_month=_flow(rx, tx)) for p, (rx, tx) in sorted(acc.items()) if rx or tx]


def rf_shown(ctx: Ctx) -> RfShown:
    with ctx.store.snapshot():
        rx, tx = _rf.month_total(ctx.store)
        fault = _rf.fault(ctx.store)
    enabled = bool(ctx.links.get().rf_on())
    return RfShown(enabled=enabled, visible=rx + tx > 0 or enabled, fault=fault)


__all__ = ["handshakes", "month", "month_total", "months", "of_device", "of_devices", "of_gateways", "of_held",
           "online", "rf_by_profile", "rf_shown"]
