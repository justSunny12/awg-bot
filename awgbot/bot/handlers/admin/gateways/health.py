"""health.py — «🩺 Здоровье» шлюза и вопрос «🚑 Восстановить».

Показания — у агента самого шлюза: ресурсы и железо пачкой, проверки монитора рядом. Нажатие «🩺 Здоровье» и «🔄» —
живой замер: пробы идут заново и честно долго, поэтому ответ на нажатие — «Проверяю…» сразу, экран — когда пришёл
ответ, и ждём его дольше обычного чтения; не дождались — итог проверок не узнан, а не «проблем нет». Возврат на экран
без нажатия (отмена вопроса, исход) живого замера не повторяет: монитор отдаёт последний такт.

Связи со шлюзом нет — путь и одна строка; «🚑 Восстановить» не предлагается: приказ не дойдёт. Шлюз другой линии
выпусков команд сервера не принимает — читать его незачем, сказано, что сначала обновить.

«🚑 Восстановить» — вопросом над экраном, откуда спросили (карточка или «Здоровье»); перерыв РФ-доступа вопрос
называет, только если шлюз несёт трафик. «да» берёт диалог вопроса до вызова: второе касание устарело. Восстановление
переподнимает линк, ответ приходит уже новой сессией: исход — подсветкой строки «Здоровье» или слоем отказа; не всё
поднялось — не «восстановлен»; связь оборвалась посреди — исход неизвестен, его говорит вход.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.host.model import UNSURE, Reasserted
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Hardware, Health
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Slot
from awgbot.bot import dialog, errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import health as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateways import health as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.fit import Step

ASK: Final = "gw_repair"                 # вид диалога вопроса «Восстановить?»; объект — слот
LIVE_S: Final = 90.0                     # живой замер шлюза идёт до минуты с лишним: дольше не ждём — итог не узнан


@dataclass(frozen=True)
class Seen:
    """Прочитанное для экрана; показание шлюза, которого не узнать, — `None`."""
    slot: Slot
    resources: Resources | None = None
    hardware: Hardware | None = None
    state: Health | None = None


def _slots(link: Link) -> Any:
    return link.of(slots_api.Api, "slots")


def _mon(link: Link, slot: int) -> Any:
    return link.of(mon_api.Api, "gw.mon", to=slot)


async def _gateway(link: Link, slot: int) -> list[Any]:
    """Ресурсы и железо шлюза одной пачкой; пачка не дошла целиком — отказ на месте каждого."""
    health = link.of(health_api.Api, "health", to=slot)
    try:
        return await link.batch(health.resources.call(), _mon(link, slot).hardware.call(), to=slot)
    except RemoteError as e:
        return [e, e]


async def _seen(link: Link, slot: int, live: bool) -> Seen:
    """Слот у сервера, затем показания шлюза; шлюза сняли — отказ наружу."""
    row: Slot = await _slots(link).get(slot)
    if not row.usable:
        return Seen(row)
    got, state = await asyncio.gather(_gateway(link, slot), _checks_of(_mon(link, slot).state(live=live)))
    resources, hardware = (common.far(one) for one in got)
    return Seen(row, resources, hardware, state)


async def _checks_of(call: Awaitable[Health]) -> Health | None:
    """Проверки монитора рядом с пачкой: живой замер долгий, но не бесконечный. Срок вышел — не узнать."""
    return cast("Health | None", common.far(await reads.tried(call, limit=LIVE_S)))


def _name(s: Seen) -> str:
    return terms.name(int(s.slot.id), str(s.slot.name), str(s.slot.label))


def host(s: Seen) -> str:
    """Машина шлюза: как она себя называет, а не узнать — как её назвал администратор."""
    hw, res = s.hardware, s.resources
    own = (hw.hostname if hw is not None else "") or (res.hostname if res is not None else "")
    return str(own or "") or _name(s)


def _verdict(s: Seen) -> str:
    if s.state is None:
        return words.UNANSWERED
    n = int(s.state.problems) + (1 if s.hardware is not None and s.hardware.smart == "fail" else 0)
    return words.problems(n) if n else words.NONE


def _checks(s: Seen, clock: Clock) -> list[str]:
    """🔴 — не прошла; 🟡 — проверить нечем или обвязка чинится сама; выключенное и прошедшее — не на экран."""
    if s.state is None:
        return []
    shown = [c for c in s.state.checks if not c.off]
    red = [(str(c.code), c.note) for c in shown if c.ok is False and not c.heal]
    yellow = [(str(c.code), c.note) for c in shown if c.ok is None or (c.heal and c.ok is False)]
    return [words.lines(mark, rows, clock) for mark, rows in (("🔴", red), ("🟡", yellow)) if rows]


def _measured(hw: Hardware) -> bool:
    """Процесс шлюза уже мерил железо: до первого замера после перезапуска величин нет вовсе."""
    known = (hw.temp_mc, hw.power, hw.smart, hw.kernels_total)
    return hw.fresh or any(v is not None for v in known) or bool(hw.module.version)


def _hardware(s: Seen) -> tuple[list[tuple[str, str]], list[str]]:
    """Строки железа и что с ним сделать; величины нет — строки нет."""
    res, hw = s.resources, s.hardware
    rows: list[tuple[str, str]] = []
    advice: list[str] = []
    if res is not None and res.ram_available is not None:
        rows.append((words.RAM, words.ram_free(int(res.ram_available))))
    smart = None if hw is None else hw.smart
    disk = [words.disk_free(int(res.disk_avail))] if res is not None and res.disk_avail is not None else []
    disk += [words.SMART_FAIL] if smart == "fail" else [words.SMART_OK] if smart == "ok" else []
    if disk:
        rows.append((words.DISK, " · ".join(disk)))
    if smart == "fail":
        advice.append(words.REPLACE_DISK)
    if hw is not None and hw.power is not None:
        now, ever = hw.power.now, hw.power.ever
        rows.append((words.POWER, words.power_bad(now) if now else words.power_was(ever) if ever else words.POWER_OK))
        if now:
            advice.append(words.CHECK_POWER)
    if hw is not None and hw.module.version:
        total = hw.kernels_total
        every = int(total) if total is not None and total > 1 and not hw.kernels_missing else None
        rows.append((words.MODULE, words.module(str(hw.module.version), every)))
    if hw is not None and not _measured(hw):
        advice.append(words.NOT_MEASURED)
    return rows, advice


def _parts(s: Seen, clock: Clock) -> screens.Parts:
    slot = int(s.slot.id)
    top = rich.path(*kb.path_of(slot, terms.name(slot, str(s.slot.name))), Step(terms.step(words.TITLE)))
    if not s.slot.usable:
        return top + rich.para(terms.OTHER_LINE), common.under()
    if s.resources is None and s.hardware is None and s.state is None:
        return top + rich.para(terms.NO_LINK), common.under()
    rows, advice = _hardware(s)
    body = [top, rich.facts([(words.head(host(s)), _verdict(s))]), *_checks(s, clock), rich.facts(rows),
            *(rich.para(one) for one in advice)]
    if s.state is not None and s.state.problems > 0:
        body.append(keys.repair(slot))
    body.append(words.foot(clock, _at(s), keys.refresh(slot)))
    return "".join(body), common.under()


def _at(s: Seen) -> Moment:
    """Когда снято: экран — прежде всего проверки, их момент первым; нет их — ресурсы, затем железо."""
    if s.state is not None:
        return s.state.at
    if s.resources is not None:
        return s.resources.at
    assert s.hardware is not None
    return s.hardware.at


async def _screen(slot: int, *, link: Link, clock: Clock, **_: Any) -> screens.Parts:
    return _parts(await _seen(link, slot, live=False), clock)


screens.register(kb.HEALTH_KIND, _screen, role=ADMIN)


def _ctx(data: Mapping[str, Any], link: Link, clock: Clock) -> dict[str, Any]:
    return {**data, "link": link, "clock": clock}


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Живой замер: «Проверяю…» сразу, экран — по ответу шлюза."""
    await cb.answer(Toast.checking)
    slot = callback_data.slot

    async def build() -> screens.Parts:
        return _parts(await _seen(link, slot, live=True), clock)
    await common.opened(cb, db, state, _ctx(data, link, clock), build)


# ── «🚑 Восстановить» ────────────────────────────────────────────────────────
async def on_repair(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    slot, back = callback_data.slot, callback_data.val
    ctx = _ctx(data, link, clock)
    try:
        row, active = reads.batch_ok(await link.batch(_slots(link).get.call(slot),
                                                      link.of(routing_api.Api, "routing").active.call()), NO_SLOT)
        under = _parts(await _seen(link, slot, live=False), clock) if back == kb.HEALTH else None
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    if not row.usable:
        await cb.answer(errors.toast("gateway_line"), show_alert=True)
        return
    name = terms.name(slot, str(row.name), str(row.label))
    await state.clear()
    await dialog.opened(state, ASK, slot)
    await show.over(cb, db, keys.BACKS[back], slot, (*words.ask(name, active.slot == slot), keys.answers(slot, back)),
                    ctx, host=under, state=state)
    await cb.answer()


def _said(got: Reasserted) -> tuple[str, str]:
    """(всплывашка удачи, отказ) по исходу целиком: перезапуск не подтверждён — не «восстановлен»."""
    if got.state == "done":
        return words.REPAIRED, ""
    if got.state == "timeout":
        return "", words.UNSURE if got.why == UNSURE else words.GOING
    if got.state == "throttled":
        return "", words.not_repaired(words.EARLY)
    return "", words.not_repaired(words.failed_why(str(got.why), str(got.detail)))


async def _back(link: Link, slot: int, back: str, clock: Clock) -> tuple[outcome.Target, str]:
    """Экран исхода и подпись его строки «Здоровье»: у «Здоровья» она — машина шлюза, её знает только прочитанное."""
    if back != kb.HEALTH:
        return (kb.CARD_KIND, slot), terms.HEALTH
    try:
        seen = await _seen(link, slot, live=False)
    except RemoteError:
        return (kb.HEALTH_KIND, slot), ""        # экрана нет — цель не соберётся, исход скажет главная
    parts = _parts(seen, clock)

    async def ready() -> screens.Parts:
        return parts
    return ready, words.head(host(seen))


async def on_repair_yes(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                        **data: Any) -> None:
    slot, back = callback_data.slot, callback_data.val
    ctx = _ctx(data, link, clock)
    try:
        async with dialog.acting(state, ASK, slot):
            got: Reasserted = await _mon(link, slot).repair()
        if got.state == "done":              # замер заново: рядом с «восстановлен» прежние 🔴 были бы неправдой
            await reads.tried(_mon(link, slot).refresh(), limit=LIVE_S)
        toast, fail = _said(got)
    except RemoteError as e:
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        busy = words.BUSY.get(str(e.data.get("why") or "")) if e.name == "busy" and not e.data.get("retry") else None
        unsure = errors.unsure(e)
        if busy is None and unsure is None:
            raise
        if unsure is not None:             # могло и начаться: вопрос закрыт, второе «да» перезапустило бы обвязку снова
            errors.note(e, unsure)
        toast, fail = "", errors.said(unsure) if unsure is not None else words.not_repaired(str(busy))
    await state.clear()
    target, label = await _back(link, slot, back, clock)
    await outcome.done_here(cb, db, target, ctx, toast=toast, mark=label if toast else "", fail=fail, trace=toast or fail,
                            state=state)


def make_router() -> Router:
    router = Router(name="admin.gateways.health")
    router.callback_query(GwSlotCB.filter(F.action == kb.HEALTH))(on_open)
    backs = frozenset(keys.BACKS)
    router.callback_query(GwSlotCB.filter((F.action == kb.REPAIR) & F.val.in_(backs)))(on_repair)
    router.callback_query(GwSlotCB.filter((F.action == keys.REPAIR_YES) & F.val.in_(backs)))(on_repair_yes)
    return router


__all__ = ["ASK", "LIVE_S", "make_router"]
