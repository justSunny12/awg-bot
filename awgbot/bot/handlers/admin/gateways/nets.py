"""nets.py — «🗺 Подсети» шлюза: его локальные подсети и их адреса в туннеле таблицей по десять, страница помнится по слоту.
Вход — дверь карточки и ссылки `list-gwnets-N`, `list-gwpeers-N` отправленных сообщений (вид реестра — тот же; у связи
подсетей одного шлюза своего экрана нет).

Всё знает сервер: шлюзу вызовов нет, его молчание экрану не мешает. Подсети вне адресов в туннеле — первыми, каждая с
причиной; адреса в туннеле выключены целиком или их таблица в ядре не встала — сказано над таблицей, а не пустотой. Шлюз
чужой линии выпусков — сказано под путём: сервер подсети знает, но шлюзу их не везёт. Шлюз сняли — список шлюзов
(нажатие) или главная (ссылка).
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Lan, Slot
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import nets as kb
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import nets as words
from awgbot.render.gateways import terms


def _rows(lan: Lan) -> list[list[tuple[str, ...]]]:
    """Строки по подсети: вне адресов в туннеле — первыми, с причиной; прочие — в порядке слота."""
    issues = {str(i.net): i for i in lan.space.issues}
    twins = {str(t.real): str(t.twin) for t in lan.twins}
    out = [words.outside(str(i.net), i.kind, None if i.other is None else str(i.other)) for i in lan.space.issues]
    for net in map(str, lan.nets):
        if net not in issues:
            out.append([words.twin(net, twins[net])] if net in twins else words.outside(net))
    return out


async def parts(link: Link, slot: int, place: Place | None) -> screens.Parts:
    """(текст, панель); слота нет — отказ «слота нет» наружу."""
    slots = link.of(slots_api.Api, "slots")
    s, lan = reads.batch_ok(await link.batch(slots.get.call(slot), slots.lan.call(slot)), NO_SLOT)
    steps = gw.path_of(slot, terms.name(slot, str(s.name)))
    notes = words.notes(bool(s.usable), lan.space.problem, str(lan.space.table_error))
    rows = _rows(lan)
    if not rows:
        return words.none(steps, notes), common.under()
    chunk, cur, total = paging.cut(rows, paging.page_of(place, kb.SCREEN, slot))
    return (words.page(steps, notes, [one for net in chunk for one in net], kb.turns(slot, cur, total),
                       count=len(rows), at=(cur, total)), common.under())


async def _screen(ref: int, *, link: Link, place: Place | None = None, **_: Any) -> screens.Parts | None:
    """Вид `gw_nets`: шлюза нет (сняли, чужой номер ссылки) — экрана нет."""
    try:
        return await parts(link, ref, place)
    except RemoteError as e:
        if common.gone(e):
            return None
        raise


screens.register(gw.NETS_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Дверь карточки и листание: экран на месте нажатого."""
    place, slot = show.origin(cb)[1], callback_data.slot
    await common.opened(cb, db, state, dict(data, link=link), lambda: parts(link, slot, place))


def make_router() -> Router:
    router = Router(name="admin.gateways.nets")
    router.callback_query(GwSlotCB.filter(F.action == gw.NETS))(on_open)
    return router


__all__ = ["make_router", "parts"]
