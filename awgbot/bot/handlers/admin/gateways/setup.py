"""setup.py — «⚙️ Настройки шлюза»: имя устройства шлюза, подпись места, подсети за шлюзом, дверь в SSH-доступ, замена и
снятие. Всё здесь пишет сервер: шлюзу экран сам не звонит.

Имя пишет устройство (`devices.rename`), подпись и подсети — слот. Подпись агент режет молча, поэтому длинную бот
переспрашивает сам: человек должен знать, какой подписью назван шлюз. Подсети уходят текстом как есть — разбирает агент:
не принятое названо поимённо, годное уже записано и подсвечено. Пустое сообщение ничего не снимает: снять — словом «-».

Снять шлюз необратимо: вопрос открывает свой диалог, «да» берёт его до вызова. Какой шлюз снимают (последний, активный,
резервный), читается до вопроса и помнится диалогом — исход говорит по нему. Трафик не ушёл или служба хоста отказала —
шлюз на месте, сказано на его экране; уже снят — список шлюзов, это не ошибка; исход неизвестен — так и сказано на
перечитанном экране.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, get_args

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Name
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import LAN_NEEDED, LAN_REFUSED, LAN_SUBNETS_MAX, NO_DEVICE, NO_SLOT, SWITCH, Lan, Peers, Slot
from awgbot.bot import dialog, errors, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry, present
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import setup as kb
from awgbot.bot.keyboards.gateways import terms
from awgbot.bot.middleware import ADMIN
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max
from awgbot.render import chat
from awgbot.render.gateways import setup as words
from awgbot.render.gateways import terms as gw
from awgbot.render.textfmt.base import _e

REMOVING: Final = "gateway_remove"       # вид диалога вопроса «снять?»; объект — слот
LAST: Final = "remove_last"              # снимают последний шлюз: исход скажет, что РФ-доступ выключен
LABEL_KEEP: Final = 20                   # подписи длиннее агент режет молча: переспросить, а не резать за него
NAME_MOST: Final = next(a.n for a in get_args(Name)[1:] if isinstance(a, Max))


def _slots(link: Link) -> Any:
    return link.of(slots_api.Api, "slots")


@dataclass(frozen=True)
class Seen:
    slot: Slot
    lan: Lan


def _parts(s: Seen) -> screens.Parts:
    """Строки «Имя» нет, когда у слота нет устройства (имени тогда не задать); шлюз другой линии выпусков — без двери в
    SSH-доступ: её экран спрашивает агента шлюза."""
    row, n = s.slot, int(s.slot.id)
    rows = [(words.NAME, words.plain(str(row.name), kb.edit(terms.IN_NAME, n)))] if row.name else []
    rows += [(words.LABEL, words.label(str(row.label), kb.edit(terms.IN_LABEL, n))),
             (gw.NETS, f"{words.nets([str(x) for x in s.lan.nets])} · {kb.edit(terms.IN_NETS, n)}"),
             (gw.SSH, f"{words.SSH_WHAT} · {kb.ssh(n)}" if row.usable else words.UPDATE_FIRST)]
    steps = terms.path_of(n, gw.name(n, str(row.name), str(row.label)))
    return words.page(steps, rows, kb.actions(n), no_table=bool(s.lan.space.table_error)), common.under()


async def _seen(link: Link, slot: int, *more: Any) -> list[Any]:
    s = _slots(link)
    return batch_ok(await link.batch(s.get.call(slot), s.lan.call(slot), *more), NO_SLOT)


async def _screen(slot: int, *, link: Link, **_: Any) -> screens.Parts:
    row, lan = await _seen(link, slot)
    return _parts(Seen(row, lan))


screens.register(terms.SETUP_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await common.opened(cb, db, state, dict(data, link=link), lambda: _screen(callback_data.slot, link=link))


# ── поля ввода ───────────────────────────────────────────────────────────────
async def _get(link: Link, slot: int) -> Slot:
    got: Slot = await _slots(link).get(slot)
    return got


def _name(text: str) -> str:
    if not text:
        raise section.Bad(chat.NAME_EMPTY)
    if len(text) > NAME_MOST:
        raise section.Bad(chat.name_long(NAME_MOST))
    return text


async def _put_name(link: Link, slot: int, name: str) -> section.Marks:
    try:
        await link.of(devices_api.Api, "devices").rename((await _get(link, slot)).device, name)
    except RemoteError as e:
        if errors.why(e) == NO_DEVICE:                  # устройство удалили, пока вводили: вводить больше некуда
            raise section.Shut(common.NO_DEVICE) from None
        raise
    return None


def _label(text: str) -> str:
    """Пробелы схлопываются, как у агента: длину считаем по тому, что он запишет."""
    got = " ".join(text.split())
    if not got:
        raise section.Bad(words.LABEL_EMPTY)
    if len(got) > LABEL_KEEP:
        raise section.Bad(words.label_long(LABEL_KEEP))
    return got


async def _put_label(link: Link, slot: int, label: str) -> section.Marks:
    await _slots(link).label(slot, label)
    return None


async def _nets_seen(link: Link, slot: int) -> tuple[Slot, Peers, Any]:
    s = _slots(link)
    row, peers, space = batch_ok(await link.batch(s.get.call(slot), s.peers.call(slot), s.lan_space.call()), NO_SLOT)
    return row, peers, space


def _nets_ask(seen: tuple[Slot, Peers, Any]) -> section.Blocks:
    row, peers, space = seen
    return words.nets_ask([str(n) for n in row.lan_subnets], transit=bool(row.lan_mode), peers=bool(peers.peers),
                          space=str(space or ""))


def _nets(text: str) -> str:
    if not text:
        raise section.Bad(words.NETS_EMPTY)
    return text


def _field(one: Any, key: str) -> str:
    got = one.get(key) if isinstance(one, Mapping) else getattr(one, key, None)
    return "" if got is None else str(got)


def _rows(refused: Any) -> list[str]:
    """Не принятое — строками «как прислали — почему»; записи отказа — из ответа или из данных отказа (там — словари)."""
    return [words.refused(_field(r, "entry"), words.why(_field(r, "why"), other=_field(r, "other"), twin=_field(r, "twin"),
                                                         other_twin=_field(r, "other_twin"), most=LAN_SUBNETS_MAX))
            for r in refused or ()]


async def _put_nets(link: Link, slot: int, text: str) -> section.Marks:
    try:
        put = await _slots(link).lan_nets(slot, text)
    except RemoteError as e:
        if errors.why(e) == LAN_REFUSED:                # ни одной годной: список прежний, подсвечивать нечего
            raise section.Partly(gw.NOT_TAKEN, _rows(e.data.get("refused")), title=words.NETS_TITLE) from None
        raise
    if put.refused:
        raise section.Partly(gw.NOT_TAKEN, _rows(put.refused), title=words.NETS_TITLE, marks=gw.NETS)
    return None


for one in (entry.Entry(terms.IN_NAME, terms.SETUP_KIND, terms.SETUP, words.NAME, _get,
                        lambda s: words.name_ask(str(s.name)), _name, _put_name),
            entry.Entry(terms.IN_LABEL, terms.SETUP_KIND, terms.SETUP, words.LABEL, _get,
                        lambda s: words.label_ask(gw.name(int(s.id), str(s.name)), str(s.label)), _label, _put_label),
            entry.Entry(terms.IN_NETS, terms.SETUP_KIND, terms.SETUP, gw.NETS, _nets_seen, _nets_ask, _nets, _put_nets,
                        {LAN_NEEDED: words.LAN_NEEDED})):
    entry.declare(one)


# ── снять ────────────────────────────────────────────────────────────────────
async def on_ask(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, ctx = callback_data.slot, dict(data, link=link)
    try:
        row, lan, listed, active = await _seen(link, slot, _slots(link).list.call(),
                                               link.of(routing_api.Api, "routing").active.call())
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    others = [s for s in listed if int(s.id) != slot]
    carried = isinstance(active, Active) and active.slot is not None and int(active.slot) == slot
    kind = "last" if not others else "active" if carried else "standby"
    # кто остаётся: единственный другой — по имени; их несколько — куда уйдёт трафик, решит агент, и резерв ещё есть
    other = gw.name(int(others[0].id), str(others[0].name)) if len(others) == 1 else ""
    await state.clear()
    await dialog.opened(state, REMOVING, slot)
    await state.update_data({LAST: kind == "last"})
    asked = (*words.remove_ask(kind, gw.name(slot, str(row.name)), other), kb.answers(slot))
    await show.over(cb, db, terms.SETUP_KIND, slot, asked, ctx, _parts(Seen(row, lan)), link=link, state=state)
    await cb.answer()


async def on_remove(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, ctx = callback_data.slot, dict(data, link=link)
    held = await dialog.claim(state, REMOVING, slot)
    try:
        gone = await _slots(link).remove(slot)
    except RemoteError as e:
        await _refused(cb, db, state, ctx, slot, held, e)
        return
    await present.changed(link, db, ctx)
    await state.clear()
    said = words.removed(str(gone.name), bool(held.get(LAST)))
    await outcome.done_here(cb, db, common.LIST, ctx, toast=said, trace=_e(said), state=state)


async def _refused(cb: CallbackQuery, db: Db, state: FSMContext, ctx: dict[str, Any], slot: int, held: Mapping[str, Any],
                   e: RemoteError) -> None:
    """Отказ снятия: шлюз на месте — его экран и причина; снят уже — список; исход неизвестен — тот экран, что есть."""
    unsure, kind = errors.unsure(e), errors.kind_of(e)
    if unsure is not None:
        errors.note(e, unsure)
        await state.clear()
        _, place, _ = show.origin(cb)

        async def where() -> screens.Parts | None:
            return (await screens.render(terms.SETUP_KIND, slot, ctx, place=place, db=db, state=state)
                    or await screens.render(terms.LIST_KIND, 0, ctx, place=place, db=db, state=state))
        await outcome.done_here(cb, db, where, ctx, fail=errors.said(unsure), state=state)
        return
    if common.gone(e):
        await state.clear()
        await outcome.done_here(cb, db, common.LIST, ctx, toast=words.ALREADY, trace=words.ALREADY, state=state)
        return
    why = errors.why(e)
    fail = (words.NOT_SWITCHED if why == SWITCH else common.NO_DEVICE if why == NO_DEVICE
            else errors.said(kind) if kind in ("host", "host_busy") else "")
    if not fail:
        await dialog.reopen(state, held, REMOVING, slot)
        raise e
    await state.clear()
    await outcome.done_here(cb, db, (terms.SETUP_KIND, slot), ctx, fail=fail, state=state)


def make_router() -> Router:
    router = Router(name="admin.gateways.setup")
    router.callback_query(GwSlotCB.filter(F.action == terms.SETUP))(on_open)
    router.callback_query(GwSlotCB.filter(F.action == kb.REMOVE_ASK))(on_ask)
    router.callback_query(GwSlotCB.filter(F.action == kb.REMOVE_YES))(on_remove)
    return router


__all__ = ["make_router"]
