"""join.py — какое устройство станет шлюзом: выбор для нового (первого или резервного) шлюза и для замены устройства
шлюза, вопросы перед выдачей команды. Команду и всё после неё ведёт сообщение подключения (`bot/gateways/joining.py`).

Вход — `GwSlotCB(join, слот)`: 0 — новый шлюз, иначе замена устройства этого слота. Новый шлюз не открывает выбора, если
ещё один не завести (`slots.can_add`, в том числе доступ через шлюзы не развёрнут), замена — если шлюз на другой линии выпусков:
окно на экране, откуда пришли. Шлюз сняли — список шлюзов и окно (`common.lost`).

Строка списка — вопрос «это устройство?»: устройство, которое за это время удалили или заняли, видно уже при открытии
вопроса — окно и перечитанный список. «Новое устройство» у нового шлюза выпускает команду сразу, у замены — вопросом;
«это же заново» — вопросом. «Да» берёт диалог вопроса до выдачи: вопрос, который сменился другим или уже исполнен,
команды не выпускает; второе касание, пока первое выдаёт, только говорит, что команда готовится, — каждая новая команда
слота погасила бы прежнюю. У замены другим устройством есть ещё выбор, переносить ли настройки SSH-доступа (копия есть —
строка вопроса, по умолчанию переносить; нет — не переносятся); положение — в данных диалога. Открытая заявка слота —
строкой: новая команда её гасит.

Отказ выдачи говорит само сообщение под меню: меню к тому моменту — список шлюзов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots.model import NO_SLOT, Candidate, JoinKind, Slot
from awgbot.bot import dialog, paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import joining
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import join as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.reads import batch_ok
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import chat
from awgbot.render.gateways import join as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap
from awgbot.render.textfmt.fit import Step

ASK: Final = "gw_join_ask"                 # диалог вопроса; объект — слот
WHAT, CARRY = "gwjoin_what", "gwjoin_carry"
Ask = Literal["", "dev", "new", "same"]


@dataclass(frozen=True)
class Seen:
    """Прочитанное для выбора и вопроса. `slot` — заменяемый (`None` — новый шлюз); `standby` — шлюзы уже есть;
    `refusal` — почему выбор не открыть (только при входе); `keep` — копия настроек SSH-доступа есть; `supersedes` — у
    слота открыта заявка; `peek` — имя нового устройства замены (`None` — не узнать)."""
    slot: Slot | None
    standby: bool
    cands: list[Candidate]
    active: bool = False
    refusal: str = ""
    keep: bool = False
    supersedes: bool = False
    peek: str | None = None

    @property
    def mode(self) -> words.Mode:
        return "replace" if self.slot is not None else "standby" if self.standby else "new"

    @property
    def gw(self) -> str:
        s = self.slot
        return "" if s is None else terms.name(int(s.id), s.name, s.label)


def _peek(got: Any) -> str | None:
    """Имя нового устройства; шлюзов уже столько, сколько можно, или идёт обновление — не узнать: замене это не помеха."""
    if not isinstance(got, RemoteError):
        return str(got.name)
    if got.name == "busy" or got.data.get("why") == "limit":
        return None
    raise got


async def _seen(link: Link, slot: int, ask: Ask = "") -> Seen:
    """Одна пачка на экран: выбор и, если открывают вопрос, то, что он говорит. Слота нет — отказ наружу."""
    sl, rt = joining.slots(link), link.of(routing_api.Api, "routing")
    if not slot:
        # «не развёрнут» говорит `can_add` (линка обвязки нет): самопроверку обвязки выбору читать незачем
        extra = (sl.can_add.call(),) if not ask else ()
        rows, cands, *can = batch_ok(await link.batch(sl.list.call(), sl.candidates.call(None), *extra), "")
        refusal = ""
        if can and not can[0].ok:
            refusal = words.full(int(can[0].max)) if can[0].why == "max" else words.CANT_ADD.get(can[0].why, "")
        return Seen(None, bool(rows), list(cands), refusal=refusal)
    extra = ((sl.keep.call(slot),) if ask in ("dev", "new") else ()) + ((sl.join.call(slot),) if ask else ())
    peek = (sl.join_peek.call(),) if ask == "new" else ()
    got = await link.batch(sl.get.call(slot), sl.candidates.call(slot), rt.active.call(), *extra, *peek)
    row, cands, active, *more = batch_ok(got[:len(got) - len(peek)], NO_SLOT)
    keep = bool(ask in ("dev", "new") and more and more.pop(0).state == "saved")
    return Seen(row, True, list(cands), active.slot == row.id,
                "" if row.usable else chat.GATEWAY_LINE, keep,
                bool(ask) and more[0] is not None, _peek(got[-1]) if peek else None)


def _steps(s: Seen) -> tuple[Step, ...]:
    if s.slot is None:
        return *kb.path(s.standby), Step(words.STEP[s.mode])
    return *kb.path_of(int(s.slot.id), terms.name(int(s.slot.id), s.slot.name), (kb.SETUP, terms.SETUP_STEP)), Step(words.STEP["replace"])


def _parts(s: Seen, page: int) -> screens.Parts:
    ref = 0 if s.slot is None else int(s.slot.id)
    chunk, cur, total = paging.cut(s.cands, page, paging.ROWS, paging.ROWS)
    rows = [(keys.device(str(c.name), ref, int(c.id)), words.address(str(c.address))) for c in chunk]
    body = "".join([rich.path(*_steps(s)), words.head(s.mode, s.gw), words.lead(s.mode, s.gw, s.active),
                    rich.table(rows) if rows else rich.para(words.NONE), keys.under(ref, cur, total),
                    words.note() if s.slot is not None else ""])
    return body, common.under(s.standby)


def _page(place: Place | None, slot: int) -> int:
    return paging.page_of(place, keys.kind(slot), slot)


async def _screen(ref: int, *, link: Link, place: Place | None = None, **_: Any) -> screens.Parts:
    return _parts(await _seen(link, ref), _page(place, ref))


screens.register(keys.NEW_KIND, _screen, role=ADMIN)
screens.register(keys.REPLACE_KIND, _screen, role=ADMIN)


# ── нажатия ──────────────────────────────────────────────────────────────────
async def _read(cb: CallbackQuery, db: Db, state: FSMContext, link: Link, data: dict[str, Any], slot: int,
                ask: Ask = "") -> Seen | None:
    """Прочитанное или ответ уже дан: шлюза нет — список шлюзов; выбор не открыть — окно на месте."""
    try:
        s = await _seen(link, slot, ask)
    except RemoteError as e:
        await common.lost(cb, db, e, state, dict(data, link=link))
        return None
    if s.refusal:
        await cb.answer(toast_cap(s.refusal), show_alert=True)
        return None
    return s


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    s = await _read(cb, db, state, link, data, callback_data.slot)
    if s is None:
        return
    await state.clear()
    await show.edit_nav(cb, db, *_parts(s, _page(show.origin(cb)[1], callback_data.slot)))
    await cb.answer()


def _layer(s: Seen, ask: Ask, carry: bool, dev: Candidate | None) -> tuple[str, ...]:
    ref = 0 if s.slot is None else int(s.slot.id)
    keep = words.keep(words.carry(carry, keys.carry(ref, carry))) if s.keep and ask != "same" else ""
    if ask == "same":
        said = words.same_ask(s.gw, s.active, s.supersedes)
    elif ask == "new":
        said = words.fresh_ask(s.gw, s.peek, s.active, keep, s.supersedes)
    else:
        assert dev is not None
        said = words.device_ask(s.mode, str(dev.name), s.gw, s.active, keep, s.supersedes)
    chosen = keys.AGAIN if ask == "same" else keys.NEW if ask == "new" else str(int(dev.id)) if dev else ""
    return (*said, keys.answers(ref, chosen))


async def _ask(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, data: dict[str, Any], slot: int, ask: Ask,
               dev: int = 0, carry: bool | None = None) -> None:
    """Вопрос слоем над выбором; `carry` — положение переноса из диалога (`None` — вопрос открывается заново)."""
    s = await _read(cb, db, state, link, data, slot, ask)
    if s is None:
        return
    page = _page(show.origin(cb)[1], slot)
    found = next((c for c in s.cands if int(c.id) == dev), None)
    if ask == "dev" and found is None:
        await state.clear()
        await show.tell(cb, db, _parts(s, page), fail=words.NOT_FOUND)
        return
    on = s.keep and (True if carry is None else carry)
    if carry is None:
        await state.clear()
        await dialog.opened(state, ASK, slot)
        await state.update_data({WHAT: keys.NEW if ask == "new" else keys.AGAIN if ask == "same" else str(dev),
                                 CARRY: on})
    else:
        await state.update_data({CARRY: on})
    await show.over(cb, db, keys.kind(slot), slot, _layer(s, ask, on, found), data, host=_parts(s, page),
                    hide=words.NEW_DEVICE if ask == "new" else "", link=link, state=state)
    await cb.answer()


def _val(callback_data: GwSlotCB) -> int:
    return int(callback_data.val) if callback_data.val.isdigit() else -1


async def on_pick(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                  **data: Any) -> None:
    await _ask(cb, state, db, link, data, callback_data.slot, "dev", _val(callback_data))


async def on_same(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                  **data: Any) -> None:
    if not callback_data.slot:
        raise SkipHandler()                                # у нового шлюза «этого же» нет
    await _ask(cb, state, db, link, data, callback_data.slot, "same")


async def on_keep(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                  **data: Any) -> None:
    slot = callback_data.slot
    memo = await dialog.alive(state, ASK, slot)
    what = str(memo.get(WHAT) or "")
    ask: Ask = "new" if what == keys.NEW else "dev"
    await _ask(cb, state, db, link, data, slot, ask, int(what) if what.isdigit() else 0, not memo.get(CARRY))


async def _issue(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, data: dict[str, Any], kind: JoinKind,
                 slot: int, device: int | None, carry: bool | None) -> None:
    await joining.issue(cb, db, link, state, dict(data, link=link), kind=kind, slot=slot or None, device=device,
                        carry_keep=carry, host=common.LIST)


async def on_fresh(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                   **data: Any) -> None:
    if callback_data.slot:
        await _ask(cb, state, db, link, data, callback_data.slot, "new")
        return
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            await state.clear()
            await _issue(cb, state, db, link, data, "new", 0, None, None)
    except dialog.Taken:
        await cb.answer(toast_cap(words.PREPARING), show_alert=True)


async def on_yes(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                 **data: Any) -> None:
    slot, chosen = callback_data.slot, callback_data.val
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            async with dialog.acting(state, ASK, slot) as memo:
                if str(memo.get(WHAT) or "") != chosen:
                    raise SkipHandler()                    # кнопка вопроса, который сменился другим
                # диалог закрыт до выдачи: ввод кода, открытый под новой командой, выдача уже не сотрёт
                await state.clear()
            kind: JoinKind = "new" if not slot else "same" if chosen == keys.AGAIN else "replace"
            device = int(chosen) if chosen.isdigit() else None
            await _issue(cb, state, db, link, data, kind, slot, device, bool(memo.get(CARRY)) if kind == "replace" else None)
    except dialog.Taken:
        await cb.answer(toast_cap(words.PREPARING), show_alert=True)


def make_router() -> Router:
    router = Router(name="admin.gateways.join")
    router.callback_query(GwSlotCB.filter(F.action == kb.JOIN))(on_open)
    router.callback_query(GwSlotCB.filter(F.action == keys.PICK))(on_pick)
    router.callback_query(GwSlotCB.filter(F.action == keys.FRESH))(on_fresh)
    router.callback_query(GwSlotCB.filter(F.action == keys.SAME))(on_same)
    router.callback_query(GwSlotCB.filter(F.action == keys.KEEP))(on_keep)
    router.callback_query(GwSlotCB.filter(F.action == keys.YES))(on_yes)
    return router


__all__ = ["make_router"]
