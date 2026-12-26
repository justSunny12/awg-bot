"""params.py — «⚙️ Параметры РФ-доступа»: такт проверки, окно и порог автомата переключения, частота обновления общих
списков; списки сейчас; выключить доступ для всех.

Числа автомата экран берёт у агента (`routing.monitor`): «сколько неудач из скольких» — его счёт, а не пересчёт здесь.
Включён ли доступ — ключ настройки: самопроверка обвязки этому экрану не нужна. Выключен (кнопка прежнего сообщения) —
одна строка: менять нечего.

Четыре параметра — выбор слоем на общем механизме настроек: перечень значений — у объявления ключа. Обновление списков
ходит наружу и может пережить ответ на нажатие — тогда исход виден подсветкой строки; второе нажатие того же сообщения,
пока идёт первое, похода не повторяет. Выключение — вопросом: «да» берёт его диалог до вызова, второе касание устарело.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import ENABLED, LISTS_HOURS, MIN_AVAIL, PROBE_SECONDS, WINDOW, Lists, Monitor
from awgbot.agent.settings.model import Setting
from awgbot.bot import dialog, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import params as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.gateways import params as words
from awgbot.render.settings import terms

OFF_ASK: Final = "rt_off"                # вид диалога вопроса «выключить для всех?»


@dataclass(frozen=True)
class Seen:
    on: bool
    monitor: Monitor
    lists: Lists
    v: Values


def _routing(link: Link) -> Any:
    return link.of(routing_api.Api, "routing")


async def _seen(link: Link) -> Seen:
    rt = _routing(link)
    monitor, lists, got = batch_ok(await link.batch(rt.monitor.call(), rt.lists.call(),
                                                    values.call(link, ENABLED, MIN_AVAIL, LISTS_HOURS)), "")
    v = Values(got)
    return Seen(v.on(ENABLED), monitor, lists, v)


def _parts(s: Seen, gateways: bool, clock: Clock) -> screens.Parts:
    steps = kb.path(gateways)
    if not s.on:
        return terms.page(steps, words.TITLE, (), lead=words.OFF_LINE), common.under(gateways)
    m, lists = s.monitor, s.lists
    window = int(m.window)
    rows = [(words.PROBE, f"{words.seconds(int(m.probe))} · {keys.change(PROBE_SECONDS)}"),
            (words.WINDOW, f"{words.checks(window)} · {keys.change(WINDOW)}"),
            (words.LIMIT, f"{words.limit(s.v.num(MIN_AVAIL), int(m.need), window)} · {keys.change(MIN_AVAIL)}"),
            (words.LISTS_EVERY, f"{words.every_hours(s.v.num(LISTS_HOURS))} · {keys.change(LISTS_HOURS)}"),
            (words.LISTS, f"{words.lists(clock, int(lists.count), lists.updated_at)} · {keys.refresh()}")]
    note = words.note(int(m.need), int(m.min_interval), int(m.idle_probe), int(m.standby_probe), len(lists.sources))
    return terms.page(steps, words.TITLE, rows, note, tail=keys.off()), common.under(gateways)


def _pick(setting: Setting[int], row: str, head: str, hint: str, label: Callable[[int], str],
          now: Callable[[Seen], str]) -> section.Pick:
    """Параметр выбором слоем: `label` — значение словами кнопки и всплывашки, `now` — что стоит сейчас по прочитанному."""
    return section.Pick(setting, row, frozenset(str(c) for c in setting.limits.choices),
                        lambda _was, word: words.said(row, label(int(word))),
                        layer=lambda s, _clock: (*words.layer(head, now(s), hint), keys.choices(setting, label)))


section.declare(section.Section(
    kb.PARAMS, keys.KIND, _seen, _parts, dated=True,
    picks=(_pick(PROBE_SECONDS, words.PROBE, words.PROBE_HEAD, words.PROBE_HINT, words.seconds,
                 lambda s: words.seconds(int(s.monitor.probe))),
           _pick(WINDOW, words.WINDOW, words.WINDOW_HEAD, words.WINDOW_HINT, str, lambda s: str(int(s.monitor.window))),
           _pick(MIN_AVAIL, words.LIMIT, words.LIMIT_HEAD, words.LIMIT_HINT, words.pct,
                 lambda s: words.pct(s.v.num(MIN_AVAIL))),
           _pick(LISTS_HOURS, words.LISTS_EVERY, words.LISTS_HEAD, words.LISTS_HINT, words.hours,
                 lambda s: words.every_hours(s.v.num(LISTS_HOURS))))))


# ── свои нажатия ─────────────────────────────────────────────────────────────
def _refreshed(got: Lists) -> tuple[str, bool]:
    """Всплывашка обновления и окно ли она: источник с бедой — обновлено не всё, ни один не дал — не обновилось."""
    total = len(got.sources)
    bad = sum(1 for one in got.sources if one.bad is not None)
    if not bad:
        return words.refreshed(int(got.count)), False
    if bad == total:
        return words.NOT_REFRESHED, True
    return words.refreshed_partly(int(got.count), bad, total), True


async def on_lists(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            got = await _routing(link).lists_refresh()
            await state.clear()
            toast, alert = _refreshed(got)
            await outcome.done_here(cb, db, (keys.KIND, 0), data, toast=toast, alert=alert, mark=words.LISTS, trace=toast,
                                    state=state, link=link)
    except dialog.Taken:
        await cb.answer()                       # списки уже обновляются: исход скажет первое нажатие


async def on_off(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await state.clear()
    await dialog.opened(state, OFF_ASK)
    await show.over(cb, db, keys.KIND, 0, (*words.off_ask(), keys.off_answers()), data, link=link, state=state)
    await cb.answer()


async def on_off_yes(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    async with dialog.acting(state, OFF_ASK):
        await _routing(link).enabled_put(False)
    await state.clear()
    await outcome.done_here(cb, db, common.LIST, data, toast=words.OFF_DONE, trace=words.OFF_DONE, state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.gateways.params")
    mine = (F.sec == kb.PARAMS) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & (F.key == keys.LISTS)))(on_lists)
    router.callback_query(SetCB.filter(mine & (F.key == keys.OFF)))(on_off)
    router.callback_query(SetCB.filter(mine & (F.key == keys.OFF_YES)))(on_off_yes)
    return router


__all__ = ["make_router"]
