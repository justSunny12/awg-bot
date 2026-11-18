"""_reset.py — начало месяца: архив закрытого месяца, обнуление месячных счётчиков, добавки и отметок
сказанного, снятие причин по трафику; такты сброса и догона.

Причина `expiry` не трогается — у подписки свой цикл. Кому сказать: владельцу — предел профиля и свои
устройства с пределом; держателю — переданные ему устройства с пределом (разных владельцев — одним
словом на держателя); устройства и профили без пределов в слове не называются, пустого слова нет.
"""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import _rf, _say, _time
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import RESET_DAY, RESET_HOUR, Ym
from awgbot.agent.traffic.store import NO_QUOTA
from awgbot.proto import events as ev

LAST: str = "last_monthly_reset"


def run(ctx: Ctx, month: Ym, *, force: bool, quiet: bool, journal: bool) -> bool:
    """`month` — начинающийся месяц; его отметка проверяется в той же транзакции, что сброс и запись
    отметки: такт и догон, сойдясь, сбросят месяц один раз. `force` — без сверки с отметкой; `quiet` —
    без слов; `journal` — сказать журналу пары (сброс, пришедший журналом, обратно не едет)."""
    store = ctx.store
    held: dict[ProfileId, list[Device]] = {}             # держатель → его устройства с пределом
    # одной транзакцией: и один fsync, и падение посередине не оставит половину профилей сброшенной;
    # замок записи с первого чтения — причина предела по счётчикам, прочитанным до сброса, не ляжет
    # после него
    with store.tx(immediate=True):
        if not force:
            last = store.state(LAST)
            if last and last >= month:
                return False
        closed = _time.closed_month(ctx.clock, ctx.conf)
        at = ctx.clock.moment()
        store.month_archive(closed, {int(d.id): int(d.profile) for d in ctx.devices.all()}, at)
        rx, tx = _rf.month_total(store)
        store.server_rf_archive(closed, rx, tx, at)
        store.state_put(_rf.MONTH_RX, "0")
        store.state_put(_rf.MONTH_TX, "0")
        store.month_zero()
        store.state_put(LAST, str(month))                # отметка месяца — тем же коммитом
        if journal:
            ctx.replica.get().month_reset(month)
        for prof in ctx.users.owners():
            pid = int(prof.id)
            quota = store.quota(pid) or NO_QUOTA
            store.bonus_put(pid, 0, False)
            store.marks_clear(pid)
            ctx.blocks.profile_put(pid, "traffic_profile", False)
            devs = ctx.devices.of_profile(pid)
            limits = store.counters(int(d.id) for d in devs)
            own: list[Device] = []                       # свои (не переданные) устройства с пределом
            for d in devs:
                # сброс снимает обе причины по трафику: свою и следом за профилем
                ctx.blocks.device_put(d.id, "traffic_device", False)
                ctx.blocks.device_put(d.id, "traffic_profile", False)
                lim = limits[int(d.id)].limit if int(d.id) in limits else 0
                if lim <= 0:
                    continue
                if d.holder is not None:
                    held.setdefault(d.holder, []).append(d)
                else:
                    own.append(d)
            if quiet or not (quota.limit > 0 or own):
                continue
            to = _say.to(ctx.users, pid, "user")
            if to is not None:
                ctx.events.emit(ev.evt_traffic_month_reset, "", {
                    "profile": _say.ref(ctx.users, pid), "limit": quota.limit,
                    "devices": [_say.device_ref(d) for d in own],
                    "device_limits": [limits[int(d.id)].limit for d in own]}, to=[to])
        if not quiet:
            for holder, devices in held.items():
                to = _say.to(ctx.users, holder, "holder")
                if to is None:
                    continue
                rows = store.counters(int(d.id) for d in devices)
                ctx.events.emit(ev.evt_traffic_month_reset, "", {
                    "devices": [_say.device_ref(d) for d in devices],
                    "device_limits": [rows[int(d.id)].limit if int(d.id) in rows else 0 for d in devices]},
                    to=[to])
    return True


def job(ctx: Ctx, *, catchup: bool) -> None:
    """Такт месячного сброса и догон. Отметка месяца не старше «сейчас» — уже сброшено (и когда
    записанный месяц новее: смена пояса на западный в первые часы 1-го числа вернула бы прошлый месяц,
    и сброс с рассылкой прошёл бы второй раз). Догон — только когда назначенный момент месяца прошёл.
    Первый запуск (отметки нет) — только фиксация месяца: сбрасывать нечего."""
    month = _time.month_of(ctx.clock, ctx.conf)
    last = ctx.store.state(LAST)
    if last and last >= month:
        return
    if catchup and not _time.planned_passed(ctx.clock, ctx.conf, int(ctx.conf.get(RESET_DAY)),
                                            int(ctx.conf.get(RESET_HOUR))):
        return
    if last is None:
        with ctx.store.tx():
            ctx.store.state_put(LAST, month)
        return
    run(ctx, month, force=False, quiet=False, journal=True)


__all__ = ["LAST", "job", "run"]
