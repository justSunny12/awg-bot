"""path.py — «🔎 Проверить путь»: где именно оборвался РФ-доступ — на сервере, на линке или у шлюза.

Проверку ведёт сервер (`routing.doctor`), слоями снизу вверх; только читает. Идёт она секунды, на неисправном пути —
дольше: «Проверяю…» — сразу, экран — по ответу. Не дождались — итог не узнан, а не «в порядке».

Вывод — первый непрошедший слой: сломанное ниже ломает всё, что выше; сломанного нет — неузнанное, затем замечания.
Прочие непрошедшие — под ним, прошедшие свёрнуты. Проверяется путь через шлюз, который несёт трафик сейчас: он назван и
открывается отсюда.
"""
from __future__ import annotations

import asyncio
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import BASE_SET, Active, Check, Doctor
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.bot import reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import path as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.store import Db
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateways import path as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.fit import Step

LIMIT_S: Final = 30.0                    # с молчащим шлюзом — две попытки зонда и пауза учёта: десяток-другой секунд


def _own(c: Check) -> bool:
    """Набор личного списка: пустой — не поломка. Имени нет — размеры не прочитались: это не список, а «не узнать»."""
    return c.code == "set" and c.names.set not in (None, BASE_SET)


def _worst(checks: list[Check]) -> Check | None:
    shared = [c for c in checks if not _own(c)]
    return next((c for outcome in ("fail", "unknown", "warn") for c in shared if c.outcome == outcome), None)


def _passed(checks: list[Check]) -> list[tuple[str, str]]:
    """Прошедшие слои в порядке проверки, личные списки — одной строкой на месте первого."""
    rows, own = [], [c for c in checks if _own(c)]
    for c in checks:
        if _own(c):
            if c is own[0]:
                rows.append(words.own(len(own), sum(1 for x in own if x.why == "empty")))
        elif c.outcome == "ok":
            rows.append(words.line(c))
    return rows


def _gateway(slots: list[Slot], active: Active) -> str:
    row = next((s for s in slots if s.id == active.slot), None)
    return "" if row is None else keys.gateway(int(row.id), terms.name(int(row.id), str(row.name), str(row.label)))


def _parts(got: Doctor | None, slots: list[Slot], active: Active, clock: Clock) -> screens.Parts:
    top = rich.path(*kb.path(), Step(words.STEP))
    foot = words.foot(clock, Moment(clock.now.isoformat(timespec="seconds")), keys.refresh())
    gateway = _gateway(slots, active)
    if got is None:
        return words.page(top, words.UNANSWERED, gateway, foot), common.under()
    worst = _worst(got.checks)
    cut = bool(got.checks) and (got.checks[-1].outcome == "unknown" or got.checks[-1].code == "selfcheck")
    rest = [words.line(c) for c in got.checks if c.outcome != "ok" and c is not worst and not _own(c)]
    return words.page(top, words.verdict(worst), gateway, words.advice(worst), rich.facts(rest),
                      rich.para(words.CUT) if cut else "", words.passed(_passed(got.checks)), foot), common.under()


async def _build(link: Link, clock: Clock) -> screens.Parts:
    routing = link.of(routing_api.Api, "routing")
    rows, got = await asyncio.gather(link.batch(link.of(slots_api.Api, "slots").list.call(), routing.active.call()),
                                     reads.tried(routing.doctor(), LIMIT_S))
    slots, active = reads.batch_ok(rows, "")
    return _parts(common.far(got), slots, active, clock)


async def on_path(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    await cb.answer(Toast.checking)
    await common.opened(cb, db, state, dict(data, link=link, clock=clock), lambda: _build(link, clock))


def make_router() -> Router:
    router = Router(name="admin.gateways.path")
    router.callback_query(SetCB.filter((F.sec == kb.ROOT) & (F.act == "do") & (F.key == kb.PATH)))(on_path)
    return router


__all__ = ["LIMIT_S", "make_router"]
