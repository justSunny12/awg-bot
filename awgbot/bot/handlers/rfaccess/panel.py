"""panel.py — экран «🇷🇺 РФ-доступ» (вид `rf` реестра у трёх ролей): отметки устройств, «Все устройства»,
«✅ Применить».

Отметки — выбор, а не состояние: живут в данных диалога (`handlers/pick`, область — профиль), тумблер ничего не
включает; применяет «✅ Применить» одной операцией `routing.subject_put` (перезапись: повтор безвреден), выход уводит
без сохранения. Конфиг устройства от переключения не меняется — ни перевыпуска ссылок, ни предупреждений.

Администратор не управляет устройством, которое держит другой: им управляет держатель (как в 4.2.0 — по самому
устройству, `Device.holder`). Чужое или пропавшее устройство в кнопке — отказ без причины.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Held, Lent
from awgbot.agent.routing.model import DeviceSwitch, Subject
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, links, outcome, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.devices import read
from awgbot.bot.handlers import pick
from awgbot.bot.handlers.client.main import party_owner
from awgbot.bot.handlers.rfaccess import common
from awgbot.bot.keyboards.rfaccess import panel as kb
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.panel.holder import owner_link
from awgbot.render.rfaccess import panel as words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.render.textfmt.base import profile_link


def _saved(subject: Subject) -> dict[int, bool]:
    """Сохранённое состояние отметок — по устройствам экрана (устройства в слотах шлюзов в доступе не участвуют)."""
    return {int(s.device): bool(s.on) for s in subject.devices if not s.gateway}


def _locked(subject: Subject, role: str) -> set[int]:
    """Устройства панели, которые нажимающий не отмечает ни одной кнопкой, ни «всеми»: переданным управляет держатель,
    а не администратор."""
    return {int(s.device) for s in subject.devices if s.held} if role == ADMIN else set()


async def _devices(link: Link, ids: list[int], known: dict[int, Device]) -> dict[int, Device]:
    """Устройства экрана по номерам переключателей: что уже пришло пачкой — как есть, прочее — одной пачкой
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


async def names(link: Link, ids: list[int]) -> dict[int, str]:
    """Имена устройств по номерам — словам итога «✅ Применить»."""
    return {i: str(d.name) for i, d in (await _devices(link, ids, {})).items()}


async def parts(link: Link, port: Any, who: Who, role: str, profile: int, place: Place | None,
                state: FSMContext | None) -> screens.Parts | None:
    """(текст, клавиатура) панели; раздел профилю не виден — `None`; профиля нет — отказ `no_profile` наружу."""
    rt, dev = common.routing(link), link.of(devices_api.Api, "devices")
    foreign = common.foreign(who, role, profile)
    calls = [rt.subject.call(profile), rt.domains.call(profile),
             dev.held.call(profile) if role == INVITED else dev.lent.call(profile)]
    if foreign:
        calls.append(link.of(users_api.Api, "users").get.call(profile))
    got: list[Any] = reads.batch_ok(await link.batch(*calls), NO_PROFILE)
    subject: Subject = got[0]
    if not common.visible(subject):
        return None
    username = links.bot_name(port)
    held: list[Held] = got[2] if role == INVITED else []
    lent: list[Lent] = [] if role == INVITED else [row for row in got[2] if row.device.id in subject.lent]
    head = words.Head(own_admin=role == ADMIN and not foreign)
    if foreign:
        owner: Profile = got[3]
        # имя — ссылкой на карточку; у профиля администратора карточки нет
        head = words.Head(profile=profile_link(str(owner.name), profile, username, admin=bool(owner.admin)))
    elif held and len({row.owner.profile for row in held}) == 1:
        head = words.Head(donor=owner_link(party_owner(held[0].owner)))
    saved = _saved(subject)
    devices = await _devices(link, list(saved), {int(row.device.id): row.device for row in held})
    rows = [(i, words.device_label(str(devices[i].name), devices[i].foreign)) for i in saved if i in devices]
    marks = await pick.load(state, common.scope(profile), saved)
    facts = words.Facts(on=int(subject.on), total=int(subject.total), up=subject.state == "up", domains=got[1],
                        lent=[(str(row.device.name), owner_link(party_owner(row.holder))) for row in lent])
    return words.text(head, facts), kb.panel_kb(
        profile, rows, marks, dirty=bool(pick.changed(marks, saved)), n_domains=len(got[1]), locked=_locked(subject, role),
        back=common.back(who, role, profile), page=paging.page_of(place, kb.SCREEN, profile))


async def _screen(ref: int, *, who: Who, link: Link, role: str, port: Any = None, place: Place | None = None,
                  state: FSMContext | None = None, **_: Any) -> screens.Parts | None:
    """Вид `rf`: панель профиля `ref` (у администратора; прочим — свой); профиля нет или раздел закрыт — экрана нет."""
    profile = common.profile_of(who, role, ref)
    if profile is None:
        return None
    try:
        return await parts(link, port, who, role, profile, place, state)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None


for _role in (ADMIN, CLIENT, INVITED):
    screens.register(common.PANEL, _screen, role=_role)


async def redraw(cb: CallbackQuery, db: Db, state: FSMContext, who: Who, link: Link, role: str, port: Any,
                 profile: int) -> bool:
    """Панель на месте нажатого; раздел закрыт — всплывашка (`False`)."""
    shown = await parts(link, port, who, role, profile, show.origin(cb)[1], state)
    if shown is None:
        await common.closed(cb, role)
        return False
    await show.edit(cb, db, *shown)
    return True


async def on_open(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                  role: str, port: Any = None, **_: Any) -> None:
    """Вход в раздел: отметки — с сохранённого (прежний диалог закрыт); возврат из вложенного экрана (`tag="back"`) —
    с неприменёнными отметками. Прежнее действие «устройства» (`devs`) ведёт сюда же."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    if callback_data.tag == "back":
        await pick.clear_keep(state)
    else:
        await state.clear()
    try:
        if not await redraw(cb, db, state, who, link, role, port, profile):
            return
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await cb.answer()


async def on_page(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                  role: str, port: Any = None, **_: Any) -> None:
    """Листание панели: тот же экран с отметками как есть."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        if not await redraw(cb, db, state, who, link, role, port, profile):
            return
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await cb.answer()


async def on_lent(cb: CallbackQuery, **_: Any) -> None:
    """Ряд переданного устройства из прежнего сообщения: им управляет держатель."""
    await cb.answer(toast_cap(Toast.held_by_other), show_alert=True)


async def _subject_of_device(link: Link, who: Who, role: str, device: int) -> tuple[int, Subject] | str:
    """(профиль, его доступ) для отметки устройства или слова отказа. Администратор — по самому устройству: переданным
    управляет держатель, удалённого разрешать нечего; прочие — только свой субъект."""
    if role == ADMIN:
        try:
            dev = await read.device(link, device)
        except RemoteError as e:
            if not read.gone(e):
                raise
            return Toast.list_changed
        if dev.holder is not None:
            return Toast.held_by_other
        profile: int | None = int(dev.profile)
    else:
        profile = common.profile_of(who, role)
    if profile is None:
        return common.closed_words(role)
    subject: Subject = await common.routing(link).subject(profile)
    if not common.visible(subject):
        return common.closed_words(role)
    if device not in _saved(subject) and role != ADMIN:
        return common.closed_words(role)
    return profile, subject


async def on_dev(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, port: Any = None, **_: Any) -> None:
    """Отметить одно устройство — только на экране; применит «✅ Применить»."""
    device = int(callback_data.ref)
    try:
        got = await _subject_of_device(link, who, role, device)
        if isinstance(got, str):
            await cb.answer(toast_cap(got), show_alert=True)
            return
        profile, subject = got
        marks = await pick.load(state, common.scope(profile), _saved(subject))
        listed = device in marks
        if listed:
            marks[device] = not marks[device]
            await pick.store(state, common.scope(profile), marks)
        if not await redraw(cb, db, state, who, link, role, port, profile):
            return
        if not listed:                                     # с панели ушло, пока она стояла
            await cb.answer(toast_cap(Toast.list_changed), show_alert=True)
            return
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await cb.answer()


async def on_all(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, port: Any = None, **_: Any) -> None:
    """«Все устройства»: ☑️ — отметить все, ✅ (отмечены все) — снять все. Только отметки."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        subject: Subject = await common.routing(link).subject(profile)
        if not common.visible(subject):
            await common.closed(cb, role)
            return
        saved = _saved(subject)
        if not saved:
            await cb.answer(toast_cap(Toast.no_devices_yet), show_alert=True)
            return
        marks = await pick.load(state, common.scope(profile), saved)
        locked = _locked(subject, role)
        marks |= pick.toggle_all({k: v for k, v in marks.items() if k not in locked})
        await pick.store(state, common.scope(profile), marks)
        if not await redraw(cb, db, state, who, link, role, port, profile):
            return
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await cb.answer()


async def on_apply(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                   role: str, **data: Any) -> None:
    """«✅ Применить» (перезапись): отличия отметок от сохранённого — одной операцией, итог всплывашкой, панель на
    месте. Отметок своего экрана в диалоге нет (кнопка из прежнего сообщения) — отказ и панель как сохранено."""
    port = data.get("port")
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        subject: Subject = await common.routing(link).subject(profile)
        if not common.visible(subject):
            await common.closed(cb, role)
            return
        marks = await pick.pending(state, common.scope(profile))
        changes = pick.changed(marks, _saved(subject)) if marks is not None else {}
        if not changes:
            await pick.drop(state)
            if await redraw(cb, db, state, who, link, role, port, profile):
                await cb.answer(toast_cap(Toast.stale), show_alert=True)
            return
        called = await names(link, list(changes))
        await common.routing(link).subject_put(profile, [DeviceSwitch(device=k, on=v) for k, v in changes.items()])
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await pick.drop(state)
    said = words.applied([(called.get(k, ""), v) for k, v in changes.items()])
    await outcome.done_here(cb, db, (common.PANEL, profile), data, toast=toast_cap(said), state=state, who=who,
                         link=link, role=role)


def make_router() -> Router:
    router = Router(name="rfaccess.panel")
    router.callback_query(RoutingCB.filter(F.action.in_(("panel", "devs"))))(on_open)
    router.callback_query(RoutingCB.filter(F.action == "page"))(on_page)
    router.callback_query(RoutingCB.filter(F.action == "lent"))(on_lent)
    router.callback_query(RoutingCB.filter(F.action == "dev"))(on_dev)
    router.callback_query(RoutingCB.filter(F.action == "all"))(on_all)
    router.callback_query(RoutingCB.filter(F.action == "apply"))(on_apply)
    return router


__all__ = ["make_router", "names", "parts", "redraw"]
