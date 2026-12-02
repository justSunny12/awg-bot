"""card.py — карточка профиля у администратора: нажатие на профиль в списке и вид `cl` реестра экранов (ссылка
`/start cl-<n>`, возврат после ввода, «✖️ Отмена»).

Сначала профиль одним чтением: у профиля администратора карточки нет — его устройства и доступ через шлюзы на
главной, и туда нажатие и ссылка ведут; профиля нет (и тогда, когда он пропал между чтениями) — нажатию
всплывашка, единственный ответ (иначе она теряется), ссылке — главная. Дальше
— чтения карточки одной пачкой и, где нужно, второй: счёт приостановки зависит от вида подписки, ход переезда —
от того, идёт ли он. Действий карточка не зовёт.

Чего бот не решает сам: виден ли профилю доступ через шлюзы — `routing.subject(...).state`; потолок счёта
приостановки — `Credit.cap`; на связи ли устройство — `DeviceUsage.online`. Строка трафика через шлюзы — правило
показа из полей ответа: был такой трафик за месяц — строка есть; нет — только при развёрнутом и включённом доступе
и разрешении профилю.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure, DeviceClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Lent
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, ProfileProgress
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Grant, Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Credit, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, RfShown, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile, Recipient
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards import devices as dev_kb
from awgbot.bot.keyboards.profiles import card as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.profiles import card as words
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.base import tg_link

PAGE = 200                            # страница `devices.list`: наибольшая, что принимает договор
TELEGRAM = "telegram"


async def profile_of(link: Link, profile: int) -> Profile | None:
    """Профиль по номеру; нет его — `None`."""
    try:
        got: Profile = await link.of(users_api.Api, "users").get(profile)
    except RemoteError as e:
        if common.why(e) == NO_PROFILE:
            return None
        raise
    return got


def _ok(got: list[Any]) -> list[Any]:
    """Ответы пачки как есть; отказ — наружу, и «профиля нет» прежде прочих: профиль пропал между чтениями, и
    остальные отказы пачки — его следствие."""
    failed = [one for one in got if isinstance(one, RemoteError)]
    if failed:
        raise next((e for e in failed if common.why(e) == NO_PROFILE), failed[0])
    return got


async def _devices(link: Link, profile: int, first: Any) -> list[Device]:
    """Устройства владельца: первая страница пришла пачкой, остальные — по очереди курсором ответа."""
    out, page = list(first.items), first
    while page.next is not None:
        page = await link.of(devices_api.Api, "devices").list(profile, int(page.next), PAGE)
        out += page.items
    return out


def _name(p: Profile, people: list[Recipient]) -> str:
    """Имя профиля ссылкой на учётку Telegram его участника; привязки нет — просто имя."""
    for r in people:
        for b in r.bindings:
            if b.provider == TELEGRAM:
                return tg_link(p.name, b.subject, b.handle)
    return tg_link(p.name, 0)


def _holder(lent: Lent) -> str:
    """Как звать держателя на кнопке: подпись его учётки Telegram, пока её нет — имя профиля."""
    label = next((b.label for b in lent.holder.bindings if b.provider == TELEGRAM and b.label), "")
    return label or lent.holder.name


async def parts(link: Link, clock: Clock, p: Profile) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) карточки профиля `p` — не администратора."""
    n = int(p.id)
    sub_api = link.of(subscription_api.Api, "subscription")
    traffic = link.of(traffic_api.Api, "traffic")
    blocks = link.of(blocks_api.Api, "blocks")
    routing = link.of(routing_api.Api, "routing")
    got = _ok(await link.batch(
        link.of(users_api.Api, "users").recipients.call([n]), link.of(devices_api.Api, "devices").list.call(n, 0, PAGE),
        link.of(devices_api.Api, "devices").lent.call(n), sub_api.get.call(n), traffic.month.call(n),
        traffic.of_devices.call(n), traffic.rf_shown.call(), blocks.profile.call(n), blocks.devices.call(n),
        routing.subject.call(n), routing.grant.call(n), link.of(migration_api.Api, "migration").state.call()))
    people: list[Recipient] = got[0]
    devices = await _devices(link, n, got[1])
    lent: list[Lent] = got[2]
    sub: Sub = got[3]
    usage: Usage = got[4]
    per_device: list[DeviceUsage] = got[5]
    shown: RfShown = got[6]
    closure: Closure = got[7]
    closed: list[DeviceClosure] = got[8]
    subject: Subject = got[9]
    grant: Grant = got[10]
    mig: MigrationState = got[11]
    more = []
    if sub.kind is not None:
        more.append(sub_api.credit_for.call(n, sub.kind))
    if mig.stage == "running":
        more.append(link.of(migration_api.Api, "migration").profile_progress.call(n))
    tail = _ok(await link.batch(*more)) if more else []
    credit: Credit | None = tail.pop(0) if sub.kind is not None else None
    progress: ProfileProgress | None = tail.pop(0) if tail else None

    online = {int(u.device) for u in per_device if u.online}
    reasons_of = {int(c.device): frozenset(c.reasons) for c in closed}
    holders = {int(x.device.id): _holder(x) for x in lent}
    rows = [dev_kb.Row(int(d.id), device_label.label(
                d.name, device_label.icon(gateway=d.gateway, reasons=reasons_of.get(int(d.id), frozenset()),
                                          handover=d.handover, online=int(d.id) in online),
                gateway=d.gateway, foreign=not d.keyed, holder=holders.get(int(d.id), "")), d.gateway)
            for d in devices]
    reasons = frozenset(closure.reasons)
    pause = sub.pause
    facts = words.SubFacts(kind=sub.kind, start=sub.start, end=sub.end, end_shown=sub.end_shown,
                           expired=sub.status == "expired", left_s=int(sub.left_s), warned=sub.warned,
                           pause_mode=None if pause is None else pause.mode,
                           pause_until=None if pause is None else pause.until)
    visible = subject.state != "off"
    rf = usage.rf_month
    rf_shown = rf.rx + rf.tx > 0 or (shown.enabled and (grant.allowed or grant.implied))
    text = words.card(
        head=words.head_line(_name(p, people), pending=p.state == "pending", online=bool(online)),
        reasons=reasons, admin_pause=pause is not None and pause.mode != "user",
        sub=words.sub_text(clock, facts),
        pause=words.pause_line(int(sub.pause_balance), credit.cap, sub.kind) if credit and sub.end else "",
        seats=words.seats_line(len(devices), int(p.device_limit),
                               (int(subject.on), int(subject.total)) if visible else None),
        traffic=words.traffic_line(int(usage.month.rx), int(usage.month.tx), int(usage.limit), int(usage.bonus)),
        rf=words.rf_line(int(rf.rx), int(rf.tx)) if rf_shown else "",
        migration=words.migration_line(int(progress.moved), int(progress.live)) if progress and progress.live
        else "")
    markup = kb.admin_client_actions(n, rows, resume=pause is not None and pause.mode != "admin_open",
                                     reinvite=p.state == "pending", rf=visible,
                                     blocked=bool(reasons & words.MANUAL))
    return text, markup


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `cl`: профиля нет или он администратора — экраном вида служит главная: ссылка правит живое меню на
    месте, с меткой «-n» — новое внизу, как у любого экрана; история меню не стирается."""
    link: Link = ctx["link"]
    p = await profile_of(link, ref)
    if p is None or p.admin:
        return await home.render_main(**ctx)
    return await parts(link, ctx["clock"], p)


screens.register("cl", _screen)


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Профиль в списке: диалог сброшен, карточка на месте сообщения под кнопкой."""
    await state.clear()
    p = await profile_of(link, callback_data.client_id)
    if p is None:
        await cb.answer(Toast.no_profile, show_alert=True)
        return
    if p.admin:
        chat = show.origin(cb)[1]
        data.pop("bot", None)
        main = await home.render_main(chat_id=chat, state=state, db=db, link=link, clock=clock, **data)
        if main is not None:
            await show.edit(cb, db, *main)
        await cb.answer()
        return
    try:
        shown = await parts(link, clock, p)
    except RemoteError as e:
        if common.why(e) != NO_PROFILE:
            raise
        # профиль удалили между первым чтением и пачкой — как если бы его не было с начала
        await cb.answer(Toast.no_profile, show_alert=True)
        return
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.card")
    router.callback_query(ClientCB.filter(F.action == "open"))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts", "profile_of"]
