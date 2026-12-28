"""_limits.py — пределы трафика: такт после опроса (исчерпания, предупреждения, добавка), сверка причин
и запись пределов администратором.

Всё — в календарном месяце (месячные счётчики обнуляет сброс), против суммы в обе стороны. Предел
устройства и предел профиля независимы: у каждого своя причина блокировки (`traffic_device`,
`traffic_profile`), и поднятие одного не открывает закрытое другим. В окне переезда расход устройства
размазан по паре записей — судится сумма пары против предела пары, иначе человек получил бы двойной
предел. Устройства в слотах шлюзов в пределах не участвуют ни сами, ни в сумме профиля. Снятые устройства в сумме
профиля остаются: иначе предел обходился бы снятием устройства и заведением нового. Снятые шлюзы — нет, как и живые.
"""
from __future__ import annotations

from typing import Iterable, Sequence

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import _bonus, _say, _time
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic.model import (ADMIN_PROFILE, NO_DEVICE, OVER_PROFILE, TELL_BONUS, TELL_OVER, WARN_PERCENT,
                                        BONUS_SETTING, LimitSet)
from awgbot.agent.traffic.store import NO_QUOTA, Counters
from awgbot.agent.users.model import Profile
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes


def _failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def records(devices: Iterable[Device]) -> list[int]:
    """Номера записей устройств — обе записи пары переезда; устройства в слотах шлюзов не в счёт."""
    out: list[int] = []
    for d in devices:
        if d.gateway:
            continue
        out.append(int(d.id))
        if d.pair is not None:
            out.append(int(d.pair))
    return out


def used(ids: Iterable[int], rows: dict[int, Counters]) -> int:
    """Расход месяца по записям."""
    return sum(rows[i].used for i in ids if i in rows)


def spent_by(ctx: Ctx, pid: int, devs: Iterable[Device], rows: dict[int, Counters]) -> int:
    """Расход месяца профиля: его устройства и снятые (без снятых шлюзов). Одна функция у такта и у записи предела: разъедутся —
    причина снимется при исчерпании или не снимется при недобое."""
    return used(records(devs), rows) + ctx.store.gone(pid).devices.used


def _limit_of(d: Device, rows: dict[int, Counters]) -> int:
    """Предел устройства — у пары он один (пишется на обе записи)."""
    for i in (int(d.id), int(d.pair) if d.pair is not None else None):
        if i is not None and i in rows:
            return rows[i].limit
    return 0


def _said(sent: frozenset[str], mark: str, ids: Sequence[int]) -> bool:
    """Отметка устройства стоит на любой записи пары: когда списки переходят на двойника (окно переезда,
    финал), сказанное о первой записи — сказано и о нём."""
    return any(f"{mark}:{i}" in sent for i in ids)


def _mark(ctx: Ctx, pid: int, sent: frozenset[str], mark: str, ids: Sequence[int]) -> None:
    """Отметка — на все записи пары, которых она ещё не касалась: после финала остаётся одна запись."""
    for i in ids:
        if f"{mark}:{i}" not in sent:
            ctx.store.marks_add(pid, f"{mark}:{i}")


# ── такт ─────────────────────────────────────────────────────────────────────

def tick(ctx: Ctx, quiet: bool, profiles: Sequence[ProfileId] | None = None) -> None:
    """Такт пределов по владельцам (`profiles` — только эти). `quiet` — только поставить причины по
    счётчикам и пределам (с добавкой, какая есть) и отметки исчерпания при них, без слов и добавки:
    база собрана из копии или слиянием — о том уже говорили. Профиль администратора не закрывается."""
    want = None if profiles is None else {int(p) for p in profiles}
    # замок записи с первого чтения: месячный сброс между чтением счётчиков и записью причины не
    # оставит причину после себя
    with ctx.store.tx(immediate=True):
        if quiet and (ctx.store.state("last_monthly_reset") or "") != _time.month_of(ctx.clock, ctx.conf):
            return                                       # счётчики не этого месяца: судить по ним нечего
        for prof in ctx.users.owners():
            if want is not None and int(prof.id) not in want:
                continue
            if prof.state != "active" or prof.service:
                continue
            if quiet:
                _quiet(ctx, prof)
            else:
                _profile(ctx, prof)


def _quiet(ctx: Ctx, prof: Profile) -> None:
    """Причина исчерпания ставится вместе с отметкой сказанного: копия могла быть снята между тактом
    опроса и тактом пределов — причины в ней ещё нет, а слово уже ушло. Без отметки первый обычный
    такт повторил бы уведомление, а при включённой добавке выдал бы её с «добавлено» профилю, который
    остаётся закрытым. Отметки предупреждений не ставятся: о пороге ниже предела такт скажет сам."""
    if prof.admin:
        return
    pid = int(prof.id)
    store = ctx.store
    quota = store.quota(pid) or NO_QUOTA
    devs = [d for d in ctx.devices.of_profile(pid) if not d.gateway]
    rows = store.counters(records(devs))
    for d in devs:
        dlim = _limit_of(d, rows)
        ids = records([d])
        if dlim and used(ids, rows) >= dlim:
            ctx.blocks.device_put(d.id, "traffic_device", True)
            _mark(ctx, pid, quota.marks, "dev_over", ids)
    if quota.limit and spent_by(ctx, pid, devs, rows) >= quota.limit + quota.bonus:
        ctx.blocks.profile_put(pid, "traffic_profile", True)
        for d in devs:
            ctx.blocks.device_put(d.id, "traffic_profile", True)
        store.marks_add(pid, "cli_over")


def _profile(ctx: Ctx, prof: Profile) -> None:
    store, users = ctx.store, ctx.users
    pid = int(prof.id)
    quota = store.quota(pid) or NO_QUOTA
    sent = quota.marks                                   # отметки — на вход профиля
    devs = [d for d in ctx.devices.of_profile(pid) if not d.gateway]
    rows = store.counters(records(devs))
    warn_pct = int(ctx.conf.get(WARN_PERCENT))
    until, at = _time.next_reset(ctx.clock, ctx.conf), ctx.clock.moment()
    profile = _say.ref(users, pid)
    spec = _bonus.current(ctx.conf.get(BONUS_SETTING))

    def tell(kind: str, variant: str, who: str, device: Device | None = None, /, *, percent: int | None = None,
             amount: int | None = None) -> None:
        fields: dict[str, object] = {"profile": profile}
        if device is not None:
            fields["device"] = _say.device_ref(device)
        if percent is not None:
            fields["percent"] = percent
        else:
            fields["until"] = until
            fields["at"] = at
        if amount is not None:
            fields["amount"] = amount
            fields["limit"] = quota.limit
            fields["bonus_kind"] = spec.kind
            fields["bonus_pct"] = int(spec.pct)
            fields["bonus_cap"] = int(spec.cap)
        if who == "admin":
            ctx.events.emit(kind, variant, fields)
            return
        to = _say.to(users, device.holder if who == "holder" and device is not None and device.holder is not None
                     else pid, who)
        if to is not None:
            ctx.events.emit(kind, variant, fields, to=[to])

    for d in devs:
        dlim = _limit_of(d, rows)
        if dlim == 0:
            continue
        ids = records([d])
        spent = used(ids, rows)
        if spent >= dlim:
            if prof.admin:                               # устройства администратора не закрываются — только сказать
                if not _said(sent, "dev_over", ids):
                    tell(ev.evt_traffic_quota_exceeded, "admin_device", "admin", d)
                _mark(ctx, pid, sent, "dev_over", ids)
                continue
            ctx.blocks.device_put(d.id, "traffic_device", True)
            if not _said(sent, "dev_over", ids):
                # переданное устройство — владельцу с пометкой о держателе (держателю есть кому написать)
                handed = d.holder is not None and _say.to(users, d.holder, "holder") is not None
                tell(ev.evt_traffic_quota_exceeded, "handed_device" if handed else "device", "user", d)
                if d.holder is not None:
                    tell(ev.evt_traffic_quota_exceeded, "device", "holder", d)
            _mark(ctx, pid, sent, "dev_over", ids)
        elif spent >= dlim * warn_pct // 100:
            if not _said(sent, "dev80", ids):
                tell(ev.evt_traffic_quota_warning, "device", "user", d, percent=warn_pct)
                if d.holder is not None:
                    tell(ev.evt_traffic_quota_warning, "device", "holder", d, percent=warn_pct)
            _mark(ctx, pid, sent, "dev80", ids)

    climit = quota.limit
    if climit == 0:
        return
    total = spent_by(ctx, pid, devs, rows)
    effective = climit + quota.bonus
    if total >= effective:                               # исчерпан потолок — базовый или уже с добавкой
        if prof.admin:
            if "cli_over" not in sent:
                tell(ev.evt_traffic_quota_exceeded, "admin_profile", "admin")
                store.marks_add(pid, "cli_over")
            return
        # «cli_over» в этом месяце — профиль уже закрыт (добавка была выключена): включённая позже
        # добавка его не открыла бы, а «добавлено» пообещало бы трафик закрытому
        if not quota.granted and spec.kind != "off" and "cli_over" not in sent:
            given = _bonus.bytes_for(spec, climit)
            store.quota_archive(pid, "bonus_granted", at)
            store.bonus_put(pid, quota.bonus + given, True)
            tell(ev.evt_traffic_bonus_granted, "", "user", amount=given)
            if ctx.conf.get(TELL_BONUS):
                tell(ev.evt_traffic_bonus_granted, "", "admin", amount=given)
            store.marks_add(pid, "bonus")
            # «израсходовано N%» — уже от нового потолка: следующий такт иначе прислал бы его сразу за
            # добавкой
            store.marks_add(pid, "cli80")
        elif "cli_over" not in sent:
            # добавка уже выдана и тоже исчерпана (или выключена) — причина профиля на профиле и всех
            # устройствах: поднятие предела устройства её не снимет
            variant = "profile" if quota.granted else "profile_no_bonus"
            ctx.blocks.profile_put(pid, "traffic_profile", True)
            for d in devs:
                ctx.blocks.device_put(d.id, "traffic_profile", True)
                if d.holder is not None:
                    tell(ev.evt_traffic_quota_exceeded, variant, "holder", d)
            tell(ev.evt_traffic_quota_exceeded, variant, "user")
            if ctx.conf.get(TELL_OVER):
                tell(ev.evt_traffic_quota_exceeded, variant, "admin")
            store.marks_add(pid, "cli_over")
    elif total >= effective * warn_pct // 100:
        if "cli80" not in sent and not prof.admin:
            tell(ev.evt_traffic_quota_warning, "profile", "user", percent=warn_pct)
            store.marks_add(pid, "cli80")


# ── пределы администратором ──────────────────────────────────────────────────

def ceiling_check(ctx: Ctx, owner: int, limit: int) -> None:
    """Предел устройства не выше предела профиля-владельца, кто бы его ни ставил: устройство не может
    обещать больше, чем даёт профиль. «Без предела» (0) у устройства — всегда можно (его ограничивает
    предел профиля), как и любой предел у профиля без предела. Предел профиля сверяется без добавки —
    им его видит человек на экране.

    Одно место правила: его зовут и запись предела, и сверка до заведения устройства — разойдись они,
    устройство заводилось бы и тут же снималось или отказ приходил бы на предел, который запись примет."""
    ceiling = (ctx.store.quota(owner) or NO_QUOTA).limit
    if ceiling and limit > ceiling:
        raise _failed(OVER_PROFILE, limit=ceiling)


def device_put(ctx: Ctx, device: DeviceId, limit: int) -> LimitSet:
    """Предел устройства — на обеих записях пары (такт судит сумму пары против предела пары,
    разъехавшиеся пределы сделали бы это бессмысленным). Потолок — `ceiling_check`."""
    store = ctx.store
    with store.tx(immediate=True):
        pair = ctx.devices.pair(device)
        if not pair:
            raise _failed(NO_DEVICE)
        owner = int(pair[0].profile)
        ceiling_check(ctx, owner, limit)
        ids = [int(d.id) for d in pair]
        rows = store.counters(ids)
        prev = rows.get(int(device))
        before = prev.limit if prev is not None else 0
        if before != limit:
            store.device_quota_archive(int(device), owner, before, "limit_changed", ctx.clock.moment())
        for i in ids:
            store.limit_put(i, limit)
        opened = False
        if limit == 0 or used(ids, rows) < limit:
            opened = ctx.blocks.device_put(device, "traffic_device", False)
        # снятые отметки (с обеих записей пары) — о новом исчерпании скажут снова
        for i in ids:
            store.marks_drop(owner, f"dev_over:{i}")
            store.marks_drop(owner, f"dev80:{i}")
    return LimitSet(limit=Bytes(limit), opened=opened)


def profile_put(ctx: Ctx, profile: ProfileId, limit: int, notify: bool) -> LimitSet:
    """Предел профиля; причина профиля снимается с профиля и его устройств, собственный предел
    устройства (`traffic_device`) не трогается."""
    store = ctx.store
    with store.tx(immediate=True):
        prof = ctx.users.get(profile)                    # нет профиля — его отказ `no_profile`
        if prof.admin:
            raise _failed(ADMIN_PROFILE)
        quota = store.quota(profile) or NO_QUOTA
        if quota.limit != limit:
            store.quota_archive(profile, "limit_changed", ctx.clock.moment())
        store.quota_limit_put(profile, limit)
        devs = ctx.devices.of_profile(profile)
        total = spent_by(ctx, int(profile), devs, store.counters(records(devs)))
        opened = False
        if limit == 0 or total < limit + quota.bonus:
            opened = ctx.blocks.profile_put(profile, "traffic_profile", False)
            for d in devs:
                opened = ctx.blocks.device_put(d.id, "traffic_profile", False) or opened
            store.marks_drop(profile, "cli_over")
            store.marks_drop(profile, "cli80")
        if notify and quota.limit != limit:
            to = _say.to(ctx.users, profile, "user")
            if to is not None:
                ctx.events.emit(ev.evt_traffic_limit_changed, "",
                                {"profile": _say.ref(ctx.users, profile), "before": quota.limit, "after": limit},
                                to=[to])
    return LimitSet(limit=Bytes(limit), opened=opened)


__all__ = ["ceiling_check", "device_put", "profile_put", "records", "spent_by", "tick", "used"]
