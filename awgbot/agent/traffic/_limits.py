"""_limits.py — пределы трафика: такт после опроса (исчерпания, предупреждения,
добавка) и запись пределов администратором.

Всё — в календарном месяце (месячные счётчики обнуляет сброс первого числа),
против суммы в обе стороны. Предел устройства и предел профиля независимы:
у каждого своя причина блокировки (`traffic_device`, `traffic_profile`), и
поднятие одного не открывает закрытое другим. В окне переезда расход
устройства размазан по паре записей — судится сумма пары против предела пары,
иначе человек получил бы двойной предел. Устройства в слотах шлюзов в пределах
не участвуют ни сами, ни в сумме профиля.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.traffic import _bonus
from awgbot.agent.traffic.model import (ADMIN_PROFILE, NO_DEVICE, NO_PROFILE, OVER_PROFILE, LimitSet, LimitsReport, Side,
                                        Tell, What)
from awgbot.agent.traffic.store import Counters, Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes

if TYPE_CHECKING:
    from awgbot.agent.traffic.ops import Conf, Dev, Ports, Prof


def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def used(devs: "list[Dev]", rows: dict[int, Counters]) -> int:
    """Расход месяца по записям — устройству с двойником или всем записям
    профиля; устройства в слотах шлюзов не в счёт. Одна функция у такта и у
    записи предела: разъедутся — причина снимется при исчерпании по паре или
    не снимется при недобое."""
    return sum(rows[d.device].used for d in devs if not d.gateway and d.device in rows)


# ── такт ─────────────────────────────────────────────────────────────────────

def tick(store: Store, ports: "Ports", clock: Clock) -> LimitsReport:
    conf = ports.conf()
    tell: list[Tell] = []
    # замок записи с первого чтения: месячный сброс между чтением счётчиков и
    # записью причины не оставит причину после себя
    with store.tx(immediate=True):
        for prof in ports.profiles.owners():
            if prof.active:
                _profile(store, ports, clock, conf, prof, tell)
    return LimitsReport(tell=tell)


def _profile(store: Store, ports: "Ports", clock: Clock, conf: "Conf", prof: "Prof", tell: list[Tell]) -> None:
    quota = store.quota(prof.profile)
    if quota is None:
        return
    sent = quota.marks                                   # отметки — на вход профиля
    devs = [d for d in ports.devices.of_profile(prof.profile, True) if not d.gateway]
    rows = store.counters(d.device for d in devs)
    by_id = {d.device: d for d in devs}
    paired_old = {d.twin_of for d in devs if d.twin_of is not None}   # их расход — у двойника
    pid = prof.profile

    def say(to: Side, what: What, device: DeviceId | None = None, *, percent: int | None = None,
            amount: int | None = None, limit: int | None = None) -> None:
        tell.append(Tell(to=to, what=what, profile=pid, device=device, percent=percent,
                         amount=None if amount is None else Bytes(amount),
                         limit=None if limit is None else Bytes(limit)))

    for dev in devs:
        if dev.device in paired_old:
            continue
        dlim = rows[dev.device].limit if dev.device in rows else 0
        if dlim == 0:
            continue
        mate = by_id.get(dev.twin_of) if dev.twin_of else None
        spent = used([dev] + ([mate] if mate is not None else []), rows)
        over, warn = f"dev_over:{dev.device}", f"dev80:{dev.device}"
        if spent >= dlim:
            if prof.admin:                               # устройства администратора не закрываются — только сказать
                if over not in sent:
                    say("admin", "admin_device_over", dev.device)
                    store.marks_add(pid, over)
                continue
            ports.blocks.device_put(dev.device, "traffic_device", True)
            if over not in sent:
                say("owner", "device_over", dev.device)
                if dev.holder is not None:
                    say("holder", "device_over", dev.device)
                store.marks_add(pid, over)
        elif spent >= dlim * conf.warn_percent // 100:
            if warn not in sent:
                say("owner", "device_warn", dev.device, percent=conf.warn_percent)
                if dev.holder is not None:
                    say("holder", "device_warn", dev.device, percent=conf.warn_percent)
                store.marks_add(pid, warn)

    climit = quota.limit
    if climit == 0:
        return
    total = used(devs, rows)
    effective = climit + quota.bonus
    if total >= effective:                               # исчерпан потолок — базовый или уже с добавкой
        if prof.admin:
            if "cli_over" not in sent:
                say("admin", "admin_profile_over")
                store.marks_add(pid, "cli_over")
            return
        spec = _bonus.current(conf.bonus)
        # «cli_over» в этом месяце — профиль уже закрыт (добавка была выключена):
        # включённая позже добавка его не открыла бы, а «добавлено» пообещало бы
        # трафик закрытому
        if not quota.granted and spec.kind != "off" and "cli_over" not in sent:
            given = _bonus.bytes_for(spec, climit)
            store.quota_archive(pid, "bonus_granted", clock.moment())
            store.bonus_put(pid, quota.bonus + given, True)
            say("owner", "bonus", amount=given)
            if conf.tell_bonus:
                say("admin", "bonus", amount=given, limit=climit)
            store.marks_add(pid, "bonus")
            # «израсходовано N%» — уже от нового потолка: следующий такт иначе
            # прислал бы его сразу за добавкой
            store.marks_add(pid, "cli80")
        elif "cli_over" not in sent:
            # добавка уже выдана и тоже исчерпана (или выключена) — причина профиля
            # на профиле и всех устройствах: поднятие предела устройства её не снимет
            what: What = "profile_over" if quota.granted else "profile_limit_off"
            ports.blocks.profile_put(pid, "traffic_profile", True)
            for dev in devs:
                ports.blocks.device_put(dev.device, "traffic_profile", True)
                if dev.holder is not None:
                    say("holder", what, dev.device)
            say("owner", what)
            if conf.tell_over:
                say("admin", what)
            store.marks_add(pid, "cli_over")
    elif total >= effective * conf.warn_percent // 100:
        if "cli80" not in sent and not prof.admin:
            say("owner", "profile_warn", percent=conf.warn_percent)
            store.marks_add(pid, "cli80")


# ── пределы администратором ──────────────────────────────────────────────────

def device_put(store: Store, ports: "Ports", clock: Clock, device: DeviceId, limit: int) -> LimitSet:
    """Предел устройства — на обеих записях пары (такт судит сумму пары против
    предела пары, разъехавшиеся пределы сделали бы это бессмысленным).

    Предел устройства не выше предела профиля-владельца, кто бы его ни ставил:
    устройство не может обещать больше, чем даёт профиль. «Без предела» (0) у
    устройства — всегда можно (его ограничивает предел профиля), как и любой
    предел у профиля без предела. Предел профиля сверяется без добавки — им
    его видит человек на экране."""
    with store.tx(immediate=True):
        pair = ports.devices.pair(device)
        if not pair:
            raise _failed(NO_DEVICE)
        dev = pair[0]
        quota = store.quota(dev.profile)
        ceiling = quota.limit if quota is not None else 0
        if ceiling and limit > ceiling:
            raise ApiError("failed", {"why": OVER_PROFILE, "limit": ceiling})
        prev = store.counters([device]).get(device)
        if prev is not None and prev.limit != limit:
            store.device_quota_archive(device, dev.profile, "limit_changed", clock.moment())
        for d in pair:
            store.limit_put(d.device, limit)
        spent = used(pair, store.counters(d.device for d in pair))
        opened = False
        if limit == 0 or spent < limit:
            opened = ports.blocks.device_put(device, "traffic_device", False)
        # снятые отметки — уведомление придёт снова при новом исчерпании
        store.marks_drop(dev.profile, f"dev_over:{device}")
        store.marks_drop(dev.profile, f"dev80:{device}")
    return LimitSet(limit=Bytes(limit), opened=opened)


def profile_put(store: Store, ports: "Ports", clock: Clock, profile: ProfileId, limit: int) -> LimitSet:
    """Предел профиля; причина профиля снимается с профиля и его устройств,
    собственный предел устройства (`traffic_device`) не трогается."""
    with store.tx(immediate=True):
        prof = ports.profiles.get(profile)
        quota = store.quota(profile)
        if prof is None or quota is None:
            raise _failed(NO_PROFILE)
        if prof.admin:
            raise _failed(ADMIN_PROFILE)
        if quota.limit != limit:
            store.quota_archive(profile, "limit_changed", clock.moment())
        store.quota_limit_put(profile, limit)
        devs = ports.devices.of_profile(profile, True)     # обе записи пары — как у такта
        total = used(devs, store.counters(d.device for d in devs))
        opened = False
        if limit == 0 or total < limit + quota.bonus:
            opened = ports.blocks.profile_put(profile, "traffic_profile", False)
            for d in devs:
                opened = ports.blocks.device_put(d.device, "traffic_profile", False) or opened
            store.marks_drop(profile, "cli_over")
            store.marks_drop(profile, "cli80")
    return LimitSet(limit=Bytes(limit), opened=opened)
