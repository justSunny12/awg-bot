"""switch.py — «▶️ Переключить трафик на …?»: вопрос слоем над тем экраном, откуда спросили, и его «да».

Откуда спросили, несёт кнопка (`val`): из списка шлюзов и с главной — вопрос над списком шлюзов, с карточки — над
карточкой; туда же «Отмена» и исход. Вопрос читает одной пачкой слот, состав шлюзов (имя несущего трафик), активный слот и
живость. Шлюз уже несёт трафик — окно без вопроса; шлюз другой линии выпусков — окно «сначала обнови». Шлюз не отвечает —
вопрос опасный и называет, сколько он молчит; ещё не мерился — это не «не отвечает». Несущего трафик нет — вопрос не
говорит, кто останется в резерве.

«Да» берёт диалог вопроса до вызова: второе касание — устаревшая кнопка. Шлюз сняли — список шлюзов и окно; шлюз стал
другой линии, идёт автоматическое переключение, служба хоста молчит — окно на экране, откуда спросили; ответа не
дождались — исход неизвестен, «не вышло» не говорится.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import LINE, SWITCHING, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Slot
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import switch as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.reads import batch_ok
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import switch as words
from awgbot.render.gateways import terms

ASK: Final = "gw_switch_ask"               # диалог вопроса; объект — слот
NAME: Final = "gwswitch_name"              # как шлюз назван в вопросе: им же — всплывашка удачи
_FROM: Final = frozenset({kb.FROM_LIST, ""})
_ANSWERING: Final = frozenset({"alive", "unknown"})   # отвечает или ещё не мерился — вопрос не опасный


@dataclass(frozen=True)
class Seen:
    """`carrier` — слот, несущий трафик сейчас (`None` — никто); `health` — живость выбранного (`None` — не мерился)."""
    slot: Slot
    carrier: Slot | None
    health: SlotHealth | None

    @property
    def carries(self) -> bool:
        return self.carrier is not None and self.carrier.id == self.slot.id

    @property
    def down(self) -> bool:
        return self.health is not None and self.health.standing not in _ANSWERING


async def _seen(link: Link, slot: int) -> Seen:
    """Одна пачка на вопрос; слота нет — отказ наружу."""
    sl, rt = link.of(slots_api.Api, "slots"), link.of(routing_api.Api, "routing")
    row, rows, active, health = batch_ok(await link.batch(sl.get.call(slot), sl.list.call(), rt.active.call(),
                                                          rt.slots.call()), NO_SLOT)
    carrying = None if active.slot is None else int(active.slot)
    carrier = next((r for r in rows if int(r.id) == carrying), None)
    if carrying == slot:
        carrier = row
    return Seen(row, carrier, next((h for h in health if int(h.slot) == slot), None))


def _host(slot: int, val: str) -> tuple[str, int]:
    return common.LIST if val == kb.FROM_LIST else (kb.CARD_KIND, slot)


def _named(s: Slot) -> str:
    return terms.name(int(s.id), str(s.name), str(s.label))


async def on_ask(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, val = callback_data.slot, callback_data.val
    ctx: dict[str, Any] = dict(data, link=link)
    try:
        s = await _seen(link, slot)
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    if s.carries:
        await cb.answer(words.ALREADY)
        return
    if not s.slot.usable:
        await cb.answer(errors.toast("gateway_line"), show_alert=True)
        return
    name, back = _named(s.slot), _host(slot, val)
    carrier = None if s.carrier is None else _named(s.carrier)
    await state.clear()
    await dialog.opened(state, ASK, slot)
    await state.update_data({NAME: name})
    bad_for = 0 if s.health is None else int(s.health.bad_for)
    layer = (*words.ask(name, carrier, s.down, bad_for), keys.answers(slot, val, back, s.down))
    await show.over(cb, db, back[0], back[1], layer, ctx, state=state)
    await cb.answer()


def _refusal(e: RemoteError) -> str | None:
    """Отказ переключения словами: экран, откуда спросили, его скажет окном; своих слов нет — `None`."""
    unsure = errors.unsure(e)
    if unsure is not None:
        errors.note(e, unsure)
        return errors.said(unsure)
    if errors.why(e) == LINE:
        return errors.said("gateway_line")
    if e.name == "busy" and e.data.get("why") == SWITCHING:
        return words.SWITCHING
    kind = errors.kind_of(e)
    if kind in ("host", "host_busy"):
        errors.note(e, kind)
        return errors.said(kind)
    return None


async def on_yes(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, val = callback_data.slot, callback_data.val
    ctx: dict[str, Any] = dict(data, link=link)
    toast, fail = "", ""
    try:
        async with dialog.acting(state, ASK, slot) as memo:
            await link.of(routing_api.Api, "routing").switch(slot)
        toast = words.switched(str(memo.get(NAME) or ""))
    except RemoteError as e:
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        said = _refusal(e)
        if said is None:
            raise
        fail = said
    await state.clear()
    await outcome.done_here(cb, db, _host(slot, val), ctx, toast=toast, fail=fail, trace=toast or fail, state=state)


def make_router() -> Router:
    router = Router(name="admin.gateways.switch")
    router.callback_query(GwSlotCB.filter((F.action == kb.SWITCH_ASK) & F.val.in_(_FROM)))(on_ask)
    router.callback_query(GwSlotCB.filter((F.action == keys.YES) & F.val.in_(_FROM)))(on_yes)
    return router


__all__ = ["ASK", "make_router"]
