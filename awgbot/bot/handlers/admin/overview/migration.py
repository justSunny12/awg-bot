"""migration.py — обзор «Переезд» у администратора: дверь главной (вид `migration` реестра), листание, кнопка прежней
версии.

Состав и «переехало ли» — `migration.members` (одна запись на устройство: пара переезда — одно устройство); профили
— по составу, профиль администратора тоже: его устройства ждут переезда наравне со всеми, и без его строки обзор
расходился бы со счётом главной. Устройства шлюзов в счёт профиля не идут — у них своя строка над таблицей, как и
главная (`migration.progress`) считает их отдельно; профиль, у которого в составе только шлюз, строки не получает. Профили, не переехавшие целиком, —
сверху, по убыванию остатка, при равенстве — по имени; переехавшие — следом, по имени. Параметры окна — только когда второй
интерфейс заведён: порт и подсеть двух интерфейсов (`peers.ifaces_strict`), поколение AWG (`migration.generation`).
Оба чтения идут к службе хоста, а строка параметров — необязательная: служба хоста не ответила, занята или ответа нет
в срок — экран без неё, список отставших остаётся (состав и «переехало ли» — чтения агента без службы хоста).
Прочие отказы и отказы обязательных чтений — входу.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Generation, Member, MigrationState
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.overview import migration as kb
from awgbot.bot.middleware import ADMIN, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.overview import migration as words
from awgbot.render.overview import terms

# отказы чтений параметров окна, после которых строка параметров просто выпадает
_OPTIONAL: frozenset[errors.Kind] = frozenset({"host", "host_busy", "timeout"})


async def _changes(link: Link, state: MigrationState) -> str:
    """Что меняется окном переезда; окна нет — пусто, службу хоста не спрашиваем."""
    if state.window is None:
        return ""
    try:
        # параметры интерфейсов служба хоста читает дольше простого чтения — в пачку их не взять
        ifaces: list[Iface] = await link.of(peers_api.Api, "peers").ifaces_strict()
        gen: Generation = await link.of(migration_api.Api, "migration").generation()
    except RemoteError as e:
        kind = errors.kind_of(e)
        if kind not in _OPTIONAL:
            raise
        errors.note(e, kind)
        return ""
    old = next((i for i in ifaces if i.role == "main"), None)
    new = next((i for i in ifaces if i.name == state.window), None)
    port = subnet = None
    if old is not None and new is not None:
        if old.port is not None and new.port is not None and old.port != new.port:
            port = (int(old.port), int(new.port))
        if old.subnet != new.subnet:
            subnet = (str(old.subnet), str(new.subnet))
    aim = int(gen.aim) if gen.aim is not None else int(gen.target)
    return words.params(port, subnet, None if aim == int(gen.applied) else (int(gen.applied), aim))


def _counts(members: list[Member]) -> dict[int, tuple[int, int]]:
    """Профиль → (переехало, всего) по устройствам людей состава."""
    out: dict[int, tuple[int, int]] = {}
    for m in members:
        if m.gateway:
            continue
        done, total = out.get(int(m.profile), (0, 0))
        out[int(m.profile)] = (done + (1 if m.moved else 0), total + 1)
    return out


async def parts(link: Link, place: Place | None, *, gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) обзора на запомненной странице чата; `gateways` — «🛰» в панели."""
    mig = link.of(migration_api.Api, "migration")
    got = reads.batch_ok(await link.batch(
        mig.state.call(), mig.members.call(), link.of(users_api.Api, "users").list.call("name", 0, reads.PAGE)), NO_PROFILE)
    changes = await _changes(link, got[0])
    counts = _counts(got[1])
    people = list((await reads.profiles(link, set(counts), got[2])).values())
    # сортировка устойчивая: при равном остатке — порядок списка агента, по имени
    people.sort(key=lambda p: (counts[int(p.id)][0] == counts[int(p.id)][1],
                               counts[int(p.id)][0] - counts[int(p.id)][1]))
    linked = [m.moved for m in got[1] if m.gateway]
    # строка шлюзов занимает место одной строки таблицы
    chunk, cur, pages = paging.cut(people, paging.page_of(place, kb.SCREEN), paging.WHOLE - bool(linked))
    rows = []
    for p in chunk:
        done, total = counts[int(p.id)]
        rows.append((kb.door(int(p.id), terms.moving(common.name(p), moved=done == total)), words.devices(done, total)))
    return words.page(steps(ADMIN), changes, (sum(linked), len(linked)), rows, kb.turns(cur, pages), at=(cur, pages)), common.under(gateways)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `migration`: дверь главной — с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx.get("place"), gateways=gateways_of(ctx))


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, gateways: bool = False, **_: Any) -> None:
    """Листание, шаг пути и кнопка прежней версии: диалог сброшен, экран на месте сообщения."""
    shown = await parts(link, show.origin(cb)[1], gateways=gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.migration")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
