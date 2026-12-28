"""online.py — «🟢» списка профилей администратора: кто на связи, места и расход месяца; ниже раскрываемым блоком —
сами устройства и шлюзы. Входы: отбор, счётчик главной и «обновлено … 🔄» (вид `online` реестра), листание.

Профиль администратора здесь есть: на связи — и он. Имена и адреса устройств — из перечня всех записей той же пачкой;
устройство, удалённое между чтениями, — без строки. Устройства шлюзов в `traffic.online` не входят: шлюз — линк,
который отвечает (`slots.links`, `ok`); на связи нет никого из людей — нет и блока.

Расход и предел — по профилям страницы вторым заходом: сводки месяцев всех профилей предела не несут.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Link as SlotLink
from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.keyboards.profiles import roster as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.profiles import roster
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.profiles import roster as words
from awgbot.render.textfmt import rich

WHOLE: Final = 11                       # профилей без страниц: под таблицей ещё блок, кнопка и подвал
FRAME: Final = 5                        # строк вокруг таблицы: путь, отбор, заголовок блока, кнопка, подвал


async def _rows(link: Link, r: roster.Roster, chunk: list[Profile]) -> list[tuple[str, str, str]]:
    """Строки страницы с расходом; профиль, удалённый между чтениями, — без строки, прочий отказ — наружу."""
    month = link.of(traffic_api.Api, "traffic").month
    out = []
    for p, u in zip(chunk, await link.batch(*(month.call(int(p.id)) for p in chunk)) if chunk else []):
        if isinstance(u, RemoteError):
            if errors.why(u) == NO_PROFILE:
                continue
            raise u
        usage: Usage = u
        out.append((roster.door(r, p), roster.seats(r, p), words.spent(int(usage.month.rx) + int(usage.month.tx), int(usage.limit))))
    return out


def _fold(r: roster.Roster, slots: list[Slot], links: list[SlotLink], above: int) -> str:
    """Устройства на связи и отвечающие шлюзы; устройств нет — пусто. Первыми — без владельца: в таблице их нет, а
    прочие, когда блок вмещает не всех, видны и из карточек своих профилей. `above` — строк экрана вне блока."""
    owner = {int(p.id): roster.name(p) for p in r.people}
    devices = []
    for o in sorted(r.online, key=lambda o: o.profile is not None):
        d = r.devices.get(int(o.device))
        if d is not None:
            devices.append(words.device(int(d.id), device_label.title(d.name, keyed=d.keyed, address=str(d.address)),
                                        None if o.profile is None else owner.get(int(o.profile)), str(d.address)))
    names = {int(s.id): str(s.name) for s in slots}
    alive = [words.gateway(int(ln.slot), names.get(int(ln.slot), ""), str(ln.gateway_addr)) for ln in links if ln.ok is True]
    return words.devices_fold(devices, alive, above=above) if devices else ""


async def parts(link: Link, clock: Clock, place: Place | None, *, gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) экрана на запомненной странице чата; `gateways` — «🛰» в панели."""
    slots = link.of(slots_api.Api, "slots")
    r = await roster.read(link, slots.list.call(), slots.links.call(), link.of(health_api.Api, "health").resources.call())
    res: Resources | None = r.more[2]
    connected = r.connected
    chunk, page = roster.cut([p for p in r.people if int(p.id) in connected], place, kb.ONLINE, WHOLE)
    rows = await _rows(link, r, list(chunk))
    table, turns = rich.table(rows), kb.turns(kb.ONLINE, *page)
    fold = _fold(r, r.more[0], r.more[1], len(rows) + FRAME + bool(turns))
    return roster.screen(r, kb.ONLINE, page, table or ("" if fold else rich.para(words.NOBODY_ONLINE)),
                         turns, fold, kb.add(kb.ONLINE), words.refreshed(clock, None if res is None else res.at), gateways=gateways)


async def _screen(ref: int, *, link: Link, clock: Clock, place: Place | None = None, gateways: bool = False,
                  **_: Any) -> screens.Parts | None:
    """Вид `online`: счётчик главной и «🔄» — с той страницы, на которой человек был."""
    return await parts(link, clock, place, gateways=gateways)


screens.register(kb.ONLINE, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, gateways: bool = False,
                  **_: Any) -> None:
    """Отбор, листание и кнопка прежней версии: диалог сброшен, экран на месте сообщения."""
    shown = await parts(link, clock, show.origin(cb)[1], gateways=gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.online")
    router.callback_query(Menu.filter(F.action == kb.ONLINE))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
