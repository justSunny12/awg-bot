"""rekey.py — «🔑 Ключи линка» из «🔧 Сервиса»: у какого шлюза сменить ключи линка и вопрос перед сменой.

Кнопку рисует «Сервис», когда есть кому предложить смену каналом (`slots.rekey_slots`: шлюз на устройстве и на линии
сервера); здесь — её нажатие. Подходящих не осталось — окно, а не пустой выбор; один — сразу вопрос над «Сервисом»;
несколько — выбор, и вопрос над ним. «Отмена» вопроса возвращает экран, над которым он открыт.

Вопрос говорит, что будет с трафиком: смена у шлюза, который несёт трафик, рвёт РФ-доступ на секунды, а при живом резерве
он советует сначала сделать активным резерв. Смена, которая уже идёт у этого или у другого шлюза, видна ещё при
открытии вопроса (`Link.rekey` линков): вторую агент не начнёт. Переход идёт — окно; ключи ждут шлюз — вместо вопроса о
смене вопрос об отзыве: до суток она держала бы копии, обновление парка и смену у других. Тот же отзыв — у строки
карточки шлюза. Сервер успел перейти на новые ключи — отзывать поздно, и сказано это, а не «отозвано». Шлюз чужой линии
или без устройства — тоже окно.

«Сменить» берёт вопрос до вызова (`dialog.claim`): второе касание — устаревшая кнопка, а не вторая смена. Удача —
«Сервис» и окно: ушли ли ключи шлюзу сейчас или уйдут, когда он появится; чем кончилась смена, скажет уведомление, здесь
её не ждут. Отказ — словами, на экране, над которым был вопрос; исход неизвестен — не «не вышло»; шлюз сняли — список
шлюзов и окно. Имена шлюзов для слов отказа «смена идёт у другого» запомнены вопросом: между отказом и показом агента
не читают.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import LINE, NO_SLOT, REKEY_ACTIVE, Slot
from awgbot.bot import dialog, errors, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import rekey as kb
from awgbot.bot.keyboards.gateways import terms as gwkb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.reads import batch_ok
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render import chat
from awgbot.render.gateways import rekey as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt.atoms import toast_cap

ASK: Final = "gw_rekey_ask"                # диалог вопроса; объект — слот
RECALL: Final = "gw_rekey_recall"          # диалог вопроса об отзыве; объект — слот
HOST, NAMES = "gwrekey_host", "gwrekey_names"


@dataclass(frozen=True)
class Seen:
    """`offered` — кому смену можно предложить каналом; `going` — у кого она идёт; `waits` — у кого ключи ждут шлюз и с
    какого момента: такую смену можно отозвать; `active` — кто несёт трафик (`None` — никто); `alive` — живые по замерам
    такта."""
    slots: list[Slot]
    offered: frozenset[int]
    going: frozenset[int]
    waits: Mapping[int, Moment]
    active: int | None
    alive: frozenset[int]

    @property
    def offer(self) -> list[Slot]:
        return [s for s in self.slots if int(s.id) in self.offered]

    def row(self, slot: int) -> Slot | None:
        return next((s for s in self.slots if int(s.id) == slot), None)


async def _seen(link: Link, slot: int = 0) -> Seen:
    """Одна пачка на выбор и вопрос; `slot` — о ком спрашивают: снятый — отказ «слота нет» наружу."""
    sl, rt = link.of(slots_api.Api, "slots"), link.of(routing_api.Api, "routing")
    first = (sl.get.call(slot),) if slot else ()
    got = batch_ok(await link.batch(*first, sl.list.call(), sl.rekey_slots.call(), sl.links.call(), rt.active.call(),
                                    rt.slots.call()), NO_SLOT)
    rows, offered, links, active, health = got[len(first):]
    return Seen(list(rows), frozenset(int(n) for n in offered), frozenset(int(ln.slot) for ln in links if ln.rekey.busy),
                {int(ln.slot): ln.rekey.since for ln in links if ln.rekey.stage == "staged" and ln.rekey.since is not None},
                None if active.slot is None else int(active.slot),
                frozenset(int(h.slot) for h in health if h.standing == "alive"))


def _parts(s: Seen) -> screens.Parts:
    rows = [(kb.gateway(terms.name(int(r.id), str(r.name)), int(r.id)), words.label(str(r.label))) for r in s.offer]
    return words.page(kb.path(), rows), kb.under()


async def _screen(_ref: int, *, link: Link, **_: Any) -> screens.Parts | None:
    """Выбор; предложить некому — экрана нет."""
    s = await _seen(link)
    return _parts(s) if s.offer else None


screens.register(kb.KIND, _screen, role=ADMIN)


def _gw(row: Slot) -> str:
    return terms.name(int(row.id), str(row.name), str(row.label))


def _refusal(s: Seen, row: Slot) -> str:
    """Почему вопрос не открыть; пусто — открыть."""
    slot = int(row.id)
    if not row.usable:
        return chat.GATEWAY_LINE
    if slot not in s.offered:
        return common.NO_DEVICE
    if slot in s.going:
        return words.BUSY
    other = next((r for r in s.slots if int(r.id) in s.going), None)
    return words.other(_gw(other)) if other is not None else ""


def _waiting(s: Seen, row: Slot) -> Slot | None:
    """Чья смена не даёт начать новую и ждёт шлюз: своя, иначе другого шлюза; переход уже идёт или не мешает ничья — `None`."""
    mine = [row] if int(row.id) in s.going else [r for r in s.slots if int(r.id) in s.going]
    return next((r for r in mine if int(r.id) in s.waits), None)


async def _ask_recall(cb: CallbackQuery, state: FSMContext, db: Db, data: Mapping[str, Any], row: Slot, since: Moment,
                      back: tuple[str, int], host: screens.Parts | None) -> None:
    """Вопрос об отзыве слоем над экраном `back`; `host` — он же, уже собранный."""
    slot = int(row.id)
    await state.clear()
    await dialog.opened(state, RECALL, slot)
    await state.update_data({HOST: list(back)})
    layer = (*words.ask_recall(_gw(row), data["clock"].tg_dt(since)), kb.recall_answers(slot, *back))
    await show.over(cb, db, *back, layer, data, host=host, state=state)
    await cb.answer()


def _slot(callback_data: SetCB) -> int:
    return int(callback_data.val) if callback_data.val.isdigit() else 0


async def _ask(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, data: Mapping[str, Any], s: Seen, row: Slot,
               host: str) -> None:
    """Вопрос слоем над `host` — выбором или «Сервисом»; начать не даёт смена, которая ждёт шлюз, — вопрос о её отзыве."""
    said = _refusal(s, row)
    held = _waiting(s, row) if said else None
    if held is not None and row.usable and int(row.id) in s.offered:
        await _ask_recall(cb, state, db, dict(data, link=link), held, s.waits[int(held.id)], (host, 0),
                          _parts(s) if host == kb.KIND else None)
        return
    if said:
        await cb.answer(toast_cap(said), show_alert=True)
        return
    slot = int(row.id)
    await state.clear()
    await dialog.opened(state, ASK, slot)
    await state.update_data({HOST: host, NAMES: {str(int(r.id)): _gw(r) for r in s.slots}})
    active = s.active == slot
    layer = (*words.ask(_gw(row), active=active, live=bool(s.alive - {slot})), kb.answers(slot, host, danger=active))
    await show.over(cb, db, host, 0, layer, data, host=_parts(s) if host == kb.KIND else None, link=link, state=state)
    await cb.answer()


async def on_pick(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    s = await _seen(link)
    offer = s.offer
    if not offer:
        await cb.answer(toast_cap(words.NONE), show_alert=True)
        return
    if len(offer) == 1:
        await _ask(cb, state, db, link, data, s, offer[0], kb.HOME)
        return
    await state.clear()
    await show.edit_nav(cb, db, *_parts(s))
    await cb.answer()


async def on_ask(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot = _slot(callback_data)
    if not slot:
        raise SkipHandler()                                # кнопка без слота — устаревшая
    try:
        s = await _seen(link, slot)
    except RemoteError as e:
        await common.lost(cb, db, e, state, dict(data, link=link))
        return
    row = s.row(slot)
    assert row is not None                                 # `get` того же слота в пачке ответил
    await _ask(cb, state, db, link, data, s, row, kb.KIND)


def _why(e: RemoteError, slot: int, names: Mapping[str, Any]) -> str:
    """Отказ смены словами; своих слов нет — пусто (отказ уходит входу)."""
    code = errors.why(e)
    if code == REKEY_ACTIVE:
        got = e.data.get("slot")
        other = int(got) if isinstance(got, int) else 0
        return words.BUSY if other == slot else words.other(str(names.get(str(other)) or terms.name(other, "")))
    if code == LINE:
        return chat.GATEWAY_LINE
    held = words.HELD.get(str(e.data.get("why"))) if e.name == "busy" else None
    if held is not None:
        return held
    kind = errors.kind_of(e)
    return words.not_issued(errors.said(kind)) if kind in ("host", "host_busy") else ""


async def on_yes(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, ctx = _slot(callback_data), dict(data, link=link)
    held = await dialog.claim(state, ASK, slot)
    host = str(held.get(HOST) or kb.HOME)
    try:
        started = await link.of(slots_api.Api, "slots").rekey(slot)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await state.clear()
            await outcome.done_here(cb, db, (host, 0), ctx, fail=errors.said(unsure), state=state)
            return
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        said = _why(e, slot, held.get(NAMES) or {})
        if not said:
            await dialog.reopen(state, held, ASK, slot)
            raise
        errors.note(e, errors.kind_of(e))
        await state.clear()
        await outcome.done_here(cb, db, (host, 0), ctx, fail=said, state=state)
        return
    await state.clear()
    said = words.SENT if started.sent else words.WAITING
    await outcome.done_here(cb, db, (kb.HOME, 0), ctx, toast=said, trace=said, state=state)


async def on_recall(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Отзыв с карточки шлюза; пока человек смотрел, шлюз ключи принял или срок вышел — окно и карточка заново."""
    slot, ctx = _slot(callback_data), dict(data, link=link)
    if not slot:
        raise SkipHandler()
    try:
        s = await _seen(link, slot)
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    row, card = s.row(slot), (gwkb.CARD_KIND, slot)
    assert row is not None                                 # `get` того же слота в пачке ответил
    if slot not in s.waits:
        await state.clear()
        await outcome.done_here(cb, db, card, ctx, toast=words.NOTHING, alert=True, state=state)
        return
    await _ask_recall(cb, state, db, ctx, row, s.waits[slot], card, None)


async def on_recall_yes(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link,
                        **data: Any) -> None:
    slot, ctx = _slot(callback_data), dict(data, link=link)
    held = await dialog.claim(state, RECALL, slot)
    kind, ref = held.get(HOST) or (kb.HOME, 0)
    slots = link.of(slots_api.Api, "slots")
    fail = ""
    try:
        await slots.rekey_cancel(slot)
        if (await slots.rekey_state(slot)).busy:           # сервер перешёл на новые ключи раньше отзыва
            fail = words.RECALL_LATE
    except RemoteError as e:
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        unsure, what = errors.unsure(e), errors.kind_of(e)
        if unsure is None and what not in ("host", "host_busy"):
            await dialog.reopen(state, held, RECALL, slot)
            raise
        errors.note(e, unsure or what)
        fail = errors.said(unsure) if unsure is not None else words.not_recalled(errors.said(what))
    await state.clear()
    await outcome.done_here(cb, db, (str(kind), int(ref)), ctx, toast="" if fail else words.RECALLED, fail=fail,
                            trace=fail or words.RECALLED, state=state)


def make_router() -> Router:
    router = Router(name="admin.gateways.rekey")
    mine = (F.sec == kb.SEC) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & (F.key == kb.PICK)))(on_pick)
    router.callback_query(SetCB.filter(mine & (F.key == kb.ASK)))(on_ask)
    router.callback_query(SetCB.filter(mine & (F.key == kb.YES)))(on_yes)
    router.callback_query(SetCB.filter(mine & (F.key == kb.RECALL)))(on_recall)
    router.callback_query(SetCB.filter(mine & (F.key == kb.RECALL_YES)))(on_recall_yes)
    return router


__all__ = ["make_router"]
