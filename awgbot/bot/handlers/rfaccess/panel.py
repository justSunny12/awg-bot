"""panel.py — экран «🇷🇺 РФ-доступ» (вид `rf` реестра у трёх ролей): устройства профиля, у каждого глагол «включить» или
«выключить», ряд «на всех», свои сайты.

Касание действует сразу — одной операцией `routing.subject_put`; в кнопке — чего хотят, поэтому повтор безвреден
(перезапись). Экран перечитывается на месте, исход — всплывашкой, а опоздавший — подсветкой строки. Конфиг устройства от
переключения не меняется — ни перевыпуска ссылок, ни предупреждений.

Переданным устройством управляет тот, кто его держит (по самому устройству, `Device.holder`): у администратора такая
строка — без глагола, кнопка прежнего экрана — отказ. Чужое или пропавшее устройство в кнопке — отказ без причины.
Отметок до «✅ Применить», как было в 4.2.x, нет: их кнопки — устаревшие.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Held, Lent
from awgbot.agent.routing.model import DeviceSwitch, Subject, Switch
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, outcome, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.devices import read
from awgbot.bot.handlers.rfaccess import common
from awgbot.bot.keyboards.rfaccess import panel as kb
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import person, toggle
from awgbot.render.rfaccess import panel as words
from awgbot.render.textfmt.atoms import Toast, toast_cap

OLD = ("dev", "all", "apply", "page", "lent")       # кнопки экрана с отметками


def _shown(subject: Subject) -> list[Switch]:
    """Устройства экрана: стоящие в слотах шлюзов в доступе не участвуют."""
    return [s for s in subject.devices if not s.gateway]


def _mine(s: Switch, role: str) -> bool:
    """Устройством управляет смотрящий: переданным — держатель, а не администратор."""
    return not (role == ADMIN and s.held)


async def _devices(link: Link, ids: list[int], known: dict[int, Device]) -> dict[int, Device]:
    """Устройства страницы по номерам переключателей: что уже пришло пачкой — как есть, прочее — одной пачкой
    `devices.get`; пропавшее между чтениями — без строки."""
    out = {i: known[i] for i in ids if i in known}
    need = [i for i in ids if i not in known]
    if need:
        dev = link.of(devices_api.Api, "devices")
        for i, got in zip(need, await reads.batched(link, [dev.get.call(i) for i in need])):
            if isinstance(got, Device):
                out[i] = got
            elif not read.gone(got):
                raise got
    return out


def _label(d: Device) -> str:
    return words.device_label(str(d.name), d.foreign)


async def parts(link: Link, who: Who, role: str, profile: int, place: Place | None) -> screens.Parts | None:
    """(текст, панель); раздел профилю не виден — `None`; профиля нет — отказ `no_profile` наружу. Имена читаются
    только у устройств страницы."""
    dev = link.of(devices_api.Api, "devices")
    s = await common.seen(link, who, role, profile, dev.held.call(profile) if role == INVITED else dev.lent.call(profile))
    if not common.visible(s.subject):
        return None
    held: list[Held] = s.more[0] if role == INVITED else []
    lent: list[Lent] = [] if role == INVITED else [row for row in s.more[0] if row.device.id in s.subject.lent]
    switches = _shown(s.subject)
    chunk, cur, total = paging.cut(switches, paging.page_of(place, kb.SCREEN, profile))
    devices = await _devices(link, [int(x.device) for x in chunk], {int(row.device.id): row.device for row in held})
    rows = [(words.cell(_label(devices[int(x.device)])),
             toggle.state(bool(x.on), kb.switch(int(x.device), bool(x.on)) if _mine(x, role) else ""))
            for x in chunk if int(x.device) in devices]
    own = [bool(x.on) for x in switches if _mine(x, role)]
    one = bool(held) and len({int(row.owner.profile) for row in held}) == 1
    facts = words.Facts(on=int(s.subject.on), total=int(s.subject.total), up=s.subject.state == "up", domains=s.domains,
                        lent=[(str(row.device.name), person.link(reads.person(row.holder))) for row in lent],
                        donor=person.link(reads.person(held[0].owner)) if one else "")
    text = words.page(common.steps(role, profile, s.name), facts, rows, kb.turns(profile, cur, total),
                      kb.every(profile, can_on=not all(own), can_off=any(own)), kb.sites(profile, some=bool(s.domains)),
                      (cur, total))
    return text, common.under(role, s.name)


async def _screen(ref: int, *, who: Who, link: Link, role: str, place: Place | None = None, **_: Any) -> screens.Parts | None:
    """Вид `rf`: панель профиля `ref` (у администратора; прочим — свой); профиля нет или раздел закрыт — экрана нет."""
    profile = common.profile_of(who, role, ref)
    if profile is None:
        return None
    try:
        return await parts(link, who, role, profile, place)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None


for _role in (ADMIN, CLIENT, INVITED):
    screens.register(common.PANEL, _screen, role=_role)


async def on_open(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                  role: str, **_: Any) -> None:
    """Вход в раздел, листание, путь; прежний диалог закрыт. Прежнее действие «устройства» (`devs`) ведёт сюда же."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        shown = await parts(link, who, role, profile, show.origin(cb)[1])
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    if shown is None:
        await common.closed(cb, role)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


async def _target(link: Link, who: Who, role: str, n: int) -> tuple[int, Device] | str:
    """(профиль, устройство) касания или слова отказа. Профиль — у администратора по самому устройству, у прочих —
    свой: держит устройство другой — управляет он."""
    try:
        d = await read.device(link, n)
    except RemoteError as e:
        if not read.gone(e):
            raise
        return Toast.list_changed if role == ADMIN else common.closed_words(role)
    if d.holder is not None and (role == ADMIN or d.holder not in (who.profile, who.holder)):
        return Toast.held_by_other
    profile = int(d.profile) if role == ADMIN else common.profile_of(who, role)
    if profile is None:
        return common.closed_words(role)
    subject: Subject = await common.routing(link).subject(profile)
    if not common.visible(subject):
        return common.closed_words(role)
    if n not in {int(s.device) for s in _shown(subject)}:
        return Toast.list_changed if role == ADMIN else common.closed_words(role)
    return profile, d


async def on_switch(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                    role: str, **data: Any) -> None:
    """«включить» / «выключить» у устройства."""
    on = callback_data.action == "on"
    try:
        got = await _target(link, who, role, int(callback_data.ref))
        if isinstance(got, str):
            await errors.tell(cb, got)
            return
        profile, d = got
        await common.routing(link).subject_put(profile, [DeviceSwitch(device=int(d.id), on=on)])
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await state.clear()
    await outcome.done_here(cb, db, (common.PANEL, profile), data, toast=words.said(_label(d), on), mark=words.cell(_label(d)),
                            trace=words.said_all(on), state=state, who=who, link=link, role=role)


async def on_all(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, **data: Any) -> None:
    """«Включить на всех» / «Выключить везде» — на тех, кем управляет нажавший."""
    on = callback_data.action == "all_on"
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        subject: Subject = await common.routing(link).subject(profile)
        if not common.visible(subject):
            await common.closed(cb, role)
            return
        own = [s for s in _shown(subject) if _mine(s, role)]
        if not own:
            await errors.tell(cb, Toast.no_devices_yet)
            return
        if changes := [DeviceSwitch(device=int(s.device), on=on) for s in own if bool(s.on) != on]:
            await common.routing(link).subject_put(profile, changes)
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await state.clear()
    await outcome.done_here(cb, db, (common.PANEL, profile), data, toast=toast_cap(words.said_all(on)), trace=words.said_all(on),
                            state=state, who=who, link=link, role=role)


async def on_old(cb: CallbackQuery, **_: Any) -> None:
    """Кнопка экрана с отметками из прежнего сообщения: ничего не меняет."""
    await errors.tell(cb, Toast.stale)


def make_router() -> Router:
    router = Router(name="rfaccess.panel")
    router.callback_query(RoutingCB.filter(F.action.in_(("panel", "devs"))))(on_open)
    router.callback_query(RoutingCB.filter(F.action.in_(("on", "off"))))(on_switch)
    router.callback_query(RoutingCB.filter(F.action.in_(("all_on", "all_off"))))(on_all)
    router.callback_query(RoutingCB.filter(F.action.in_(OLD)))(on_old)
    return router


__all__ = ["make_router", "parts"]
