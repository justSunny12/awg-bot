"""card.py — карточка профиля у администратора как предмет: чтения одной пачкой, склейка экрана и профиль нажатой кнопки.
Она же — хозяин слоёв правки, путь и строки «Устройства» профиля: слой берёт прочитанное для карточки под ним (`pressed`)
и не читает второй раз.

Вторая пачка — только где нужно: потолок счёта паузы зависит от вида подписки, ход переезда — от того, идёт ли он. У
профиля администратора и у служебного карточки нет: нажатие ведёт на главную — там его устройства и доступ.

Чего бот не решает: виден ли профилю доступ через шлюзы — `routing.subject(...).state`; потолок счёта паузы —
`Credit.cap`; на связи ли устройство — `DeviceUsage.online`; занято ли место — `devices.seats`. Нет доступа через шлюзы, а
расход за месяц есть — строка о нём остаётся.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, get_args

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure, DeviceClosure, ManualProfile
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Lent, Seat
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Recipient
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Grant, Subject
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Credit, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.devices import table
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.devices import listing as device_kb
from awgbot.bot.keyboards.profiles import card as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.proto.client import Call
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import listing as device_words
from awgbot.render.profiles import card as words
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.base import _e, tg_link
from awgbot.render.textfmt.fit import Step

MANUAL: Final[tuple[str, ...]] = get_args(ManualProfile)     # ручные причины блокировки профиля, по порядку договора
GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка
ROWS: Final = 3                         # строк устройств на карточке; больше — последняя строка дверь к прочим


@dataclass(frozen=True)
class Seen:
    """Профиль и всё, что о нём показывает карточка."""
    p: Profile
    people: list[Recipient]
    devices: list[Device]
    lent: list[Lent]
    seat: Seat
    sub: Sub
    usage: Usage
    per_device: list[DeviceUsage]
    closure: Closure
    closed: list[DeviceClosure]
    subject: Subject
    grant: Grant
    slots: list[Slot]
    credit: Credit | None                # счёт паузы по виду подписки; вида нет — `None`
    progress: Progress | None            # переезд идёт
    more: list[Any]                      # ответы чтений, которые добавил слой

    @property
    def id(self) -> int:
        return int(self.p.id)


async def seen(link: Link, n: int, *extra: Call) -> Seen | None:
    """Профиль `n` одной пачкой; карточки у него нет (администратор, служебный) — `None`, профиля нет — отказ
    `no_profile` наружу."""
    sub_api = link.of(subscription_api.Api, "subscription")
    traffic = link.of(traffic_api.Api, "traffic")
    blocks = link.of(blocks_api.Api, "blocks")
    routing = link.of(routing_api.Api, "routing")
    devices = link.of(devices_api.Api, "devices")
    migration = link.of(migration_api.Api, "migration")
    first = await link.batch(
        link.of(users_api.Api, "users").get.call(n), link.of(people_api.Api, "people").recipients.call([n], True),
        devices.list.call(n, 0, reads.PAGE), devices.lent.call(n), devices.seats.call(n), sub_api.get.call(n),
        traffic.month.call(n), traffic.of_devices.call(n), blocks.profile.call(n), blocks.devices.call(n),
        routing.subject.call(n), routing.grant.call(n), link.of(slots_api.Api, "slots").list.call(), migration.state.call(), *extra)
    p = first[0]
    if isinstance(p, Profile) and (p.admin or p.service):
        return None                                        # прочие ответы о нём карточке не нужны, и отказ среди них — тоже
    got = reads.batch_ok(first, NO_PROFILE)
    sub: Sub = got[5]
    mig: MigrationState = got[13]
    more = [] if sub.kind is None else [sub_api.credit_for.call(n, sub.kind)]
    if mig.stage == "running":
        more.append(migration.progress.call(n))
    tail = reads.batch_ok(await link.batch(*more), NO_PROFILE) if more else []
    return Seen(p=got[0], people=got[1], devices=await reads.devices_all(link, n, got[2]), lent=got[3], seat=got[4], sub=sub,
                usage=got[6], per_device=got[7], closure=got[8], closed=got[9], subject=got[10], grant=got[11], slots=got[12],
                credit=None if sub.kind is None else tail[0], progress=tail[-1] if mig.stage == "running" else None,
                more=got[14:])


def _name(s: Seen) -> str:
    """Имя профиля ссылкой на учётку Telegram его участника; привязки нет или не вошёл — просто имя."""
    b = next(filter(None, (reads.telegram_of(r.bindings) for r in s.people)), None)
    return _e(s.p.name) if b is None or s.p.state == "pending" else tg_link(s.p.name, b.subject, b.handle)


def _rf(s: Seen) -> str:
    used = int(s.usage.rf_month.rx) + int(s.usage.rf_month.tx)
    if s.subject.state != "off":
        return words.rf_value(int(s.subject.on), int(s.subject.total), used)
    return words.rf_past(used, allowed=s.grant.allowed or s.grant.implied) if used else ""


def _terms(clock: Clock, s: Seen, arrows: bool) -> str:
    sub, pause = s.sub, s.sub.pause
    facts = words.SubFacts(kind=sub.kind, start=sub.start, end=sub.end_shown, expired=sub.status == "expired",
                           left_s=int(sub.left_s), warned=sub.warned, pause_mode=None if pause is None else pause.mode,
                           pause_until=None if pause is None else pause.until)
    lift = pause is not None and pause.mode != "admin_open"
    month, moving = s.usage.month, s.progress if s.progress is not None and s.progress.devices_total else None
    return words.terms(
        kb.verbs(s.id, forever=sub.end_shown is None, lift=lift, rf=s.subject.state != "off"),
        sub=words.sub_value(clock, facts), period=words.period_value(clock, facts),
        pause=words.pause_value(int(sub.pause_balance), 0 if s.credit is None else int(s.credit.cap), sub.kind, lifting=lift)
        if sub.end_shown is not None or lift else "",
        seats=words.seats_value(int(s.seat.used), int(s.seat.limit)),
        traffic=words.traffic_value(int(month.rx) + int(month.tx), int(s.usage.limit), int(s.usage.bonus),
                                    over="traffic_profile" in s.closure.reasons, split=reads.updown(month, arrows)),
        rf=_rf(s),
        migration="" if moving is None else words.migration_value(int(moving.devices_done), int(moving.devices_total)))


def rows(clock: Clock, devices: list[Device], per_device: list[DeviceUsage], closed: list[DeviceClosure],
         lent: list[Lent]) -> list[tuple[str, str]]:
    """Строки устройств профиля: дверь в карточку устройства и связь, у переданного — у кого оно."""
    holders = {int(x.device.id): device_row.holder(x) for x in lent}
    of = table.seen(clock, per_device)
    return [(device_kb.door(r.label, r.device, guest=False), right) for r, right in table.lines(
        devices, per_device, closed, lambda n: device_words.lent(holders[n]) if n in holders else of(n))]


def above(s: Seen) -> tuple[Step, ...]:
    """Путь до карточки вместе с ней."""
    return *steps(ADMIN, "profiles"), Step(s.p.name, ClientCB(action="open", client_id=s.id).pack(), subject=True)


def parts(clock: Clock, s: Seen, *, arrows: bool) -> screens.Parts:
    """(текст, панель) карточки; `arrows` — трафик частями ↑ и ↓ (данные обновления)."""
    reasons = frozenset(s.closure.reasons)
    devices = rows(clock, s.devices, s.per_device, s.closed, s.lent)
    if len(devices) > ROWS:
        devices = [*devices[:ROWS - 1], (kb.rest(s.id, len(devices) - ROWS + 1), "")]
    text = words.card(
        above(s), words.head_line(_name(s), pending=s.p.state == "pending", online=any(u.online for u in s.per_device)),
        words.closed_line(reasons), _terms(clock, s, arrows),
        devices, kb.actions(s.id, reinvite=s.p.state == "pending",
                                   blocked=bool(reasons & frozenset(MANUAL))))
    under = bar(ADMIN, "profiles", gateways=bool(s.slots), at_root=False)
    assert under is not None
    return text, under


async def pressed(cb: CallbackQuery, n: int, state: FSMContext, db: Db, link: Link, clock: Clock,
                  data: dict[str, Any], *extra: Call) -> Seen | None:
    """Профиль нажатой кнопки (`extra` — чтения слоя той же пачкой). Его нет — всплывашка; карточки у него нет — главная на месте. В обоих случаях `None`:
    нажатие отвечено."""
    try:
        s = await seen(link, n, *extra)
    except RemoteError as e:
        await errors.refused(cb, e, GONE)
        return None
    if s is None:
        await state.clear()
        main = await screens.render("main", 0, data, place=show.origin(cb)[1], state=state, db=db, link=link, clock=clock)
        if main is not None:
            await show.edit_nav(cb, db, *main)
        await cb.answer()
    return s


__all__ = ["GONE", "MANUAL", "ROWS", "Seen", "above", "parts", "pressed", "rows", "seen"]
