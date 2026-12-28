"""updates.py — «⬆️ Обновления»: выпуски, сервер AWG и шлюзы, одна кнопка хода, уведомления и срок проверки.

Открытие проверяет выпуски, но GitHub не ждёт: сразу рисуется то, что агент знает сам, со строкой «последняя» —
«проверяю…», затем проверка, и экран перечитан на том же месте, если человек за это время ничего не нажал. Не вышло —
«проверить не удалось», остальное — по памяти. Идёт ход или проверено только что — не проверяем. Тумблер, срок, возврат по «отмене», ссылка и
дверь — из памяти. Кнопка уведомления приводит экран новым меню ниже, у уведомления кнопки гаснут.

Кнопка на экране одна и ведёт к `Plan.goal`: «🔁 Повторить» — у отменённого хода с той же целью, неудавшегося отката и,
когда обновляться не на что, у шлюзов, не вернувшихся вслед за сервером; «⬆️ Обновить до vX» — у прочего. Шлюзы ниже
сервера выравниваются первыми: пока они есть, vX — версия сервера, а о выпуске новее сказано строкой. Что со шлюзом — по фактам хода
(`bot/fleet/hosts.py`); шлюзов больше десяти — первые и счёт прочих. Список изменений режется так, чтобы экран влез в
предел сообщения. Цель при идущем переезде узнаётся у службы хоста: молчит она — цель называется, а кнопки нет.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import POLL_SCHEDULE, REPO, FleetGw, Installed, Plan, Run, UpdatesState
from awgbot.bot import errors, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB, UpdateCB
from awgbot.bot.fleet import hosts
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.settings import fleet
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.keyboards.settings import updates as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.reads import batch_ok, tried
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.bot.store import Db, nav
from awgbot.bot.tg import answers, body
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render import fleet as fleet_words
from awgbot.render import hosts as host_words
from awgbot.render import toggle
from awgbot.render.clock import Clock
from awgbot.render.gateways import terms as gw_words
from awgbot.render.links import CHANGES
from awgbot.render.settings import terms
from awgbot.render.settings import updates as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.fit import Step

log = logging.getLogger(__name__)
HERE: Final = (sections.kind(kb.SEC), 0)       # экран раздела: цель исходов
CHECK_S: Final = 12.0          # проверка: запрос агента к GitHub держится до 10 с — ответу агента нужно чуть больше
FRESH_S: Final = 60            # проверенное только что второй раз не проверяется: у GitHub предел запросов на адрес
SHOWN: Final = 10              # шлюзов строками; прочие — счётом


@dataclass(frozen=True)
class Seen:
    """`plan` — `None`: служба хоста не ответила о поколении ядра (идёт переезд); `seen_at` — когда был на связи шлюз
    не на связи (читается, только когда такой есть); `checking` — проверка идёт, `failed` — проверка не удалась."""
    v: Values
    state: UpdatesState
    installed: Installed
    plan: Plan | None
    run: Run | None
    fleet: Sequence[FleetGw]
    slots: Mapping[int, Slot]
    seen_at: Mapping[int, Moment | None] = field(default_factory=dict)
    checking: bool = False
    failed: bool = False


async def _seen(link: Link) -> Seen:
    updates, slots = link.of(updates_api.Api, "updates"), link.of(slots_api.Api, "slots")
    got = await link.batch(values.call(link, POLL_SCHEDULE, REPO), updates.state.call(), updates.installed.call(),
                           updates.plan.call(), updates.run.call(), updates.gateways.call(), slots.list.call())
    plan = common.host(got[3])
    v, state, installed, _, run, fleet_, listed = batch_ok([*got[:3], None, *got[4:]], "")
    seen_at: dict[int, Moment | None] = {}
    if any(not g.online for g in fleet_):
        seen_at = {int(c.slot): c.seen_at for c in await slots.channels()}
    return Seen(Values(v), state, installed, plan, run, fleet_, {int(s.id): s for s in listed}, seen_at)


# ── что показать ─────────────────────────────────────────────────────────────
def _status(s: Seen) -> str:
    """Состояние экрана по порядку правила: ход идёт, откат не удался, ход отменён (цель та же), есть шлюзы ниже сервера,
    ход отменён (цель новее), есть цель."""
    run, avail = s.run, str(s.state.available)
    if hosts.active(run) is not None:
        return "running"
    if run is not None and run.state == "rollback_failed":
        return "rbfail"
    cancelled = run is not None and run.state == "rolled_back"
    if cancelled and run is not None and hosts.same(str(run.tag), _want(s)):
        return "back"
    if s.plan is not None and hosts.same(str(s.plan.goal), str(s.installed.version)):
        return "late"
    if cancelled and avail:
        return "back_newer"
    return "avail" if avail else "ok"


def _want(s: Seen) -> str:
    """Куда ведёт кнопка; плана не узнать или вести некуда — последний найденный выпуск."""
    return str(s.plan.goal) if s.plan is not None and s.plan.goal else str(s.state.available)


def _late(s: Seen) -> int:
    """Сколько шлюзов старше сервера; снятый между чтениями слот не в счёт."""
    return sum(int(g.slot) in s.slots and hosts.behind(str(g.version), str(s.installed.version)) for g in s.fleet)


def _lead(s: Seen, st: str) -> str:
    run, late = s.run, _late(s) if st in ("ok", "late") else 0
    if st == "running" and run is not None:
        line = words.running(str(run.tag))
    elif st == "rbfail":
        line = words.ROLLBACK_FAILED
    elif st in ("back", "back_newer") and run is not None:
        who, many = host_words.who(*hosts.touched(run, hosts.gone(run, s.fleet)))
        r = run.reason
        why = "" if r is None else fleet_words.why_words(r.why, r.code, r.key, int(r.n))
        line = words.back(str(run.tag), who, host_words.returned(many), host_words.prior(hosts.back_to(run, s.fleet), many), why,
                          _want(s) if st == "back_newer" else "")
    elif st == "avail":
        line = words.available(_want(s))
    elif st == "late" and s.state.available:
        line = f"{words.late(late)}<br>{words.available_after(str(s.state.available))}"
    else:
        line = words.late(late) if late else words.OK
    if not s.failed:
        return line
    # выпусков не узнать — ни «актуальна», ни «доступна» не сказать, а отставший шлюз виден и так
    return words.FAILED if st in ("ok", "avail") and not late else f"{words.FAILED}<br>{line}"


def _gw_said(g: FleetGw, st: hosts.Gw, s: Seen, clock: Clock) -> str:
    """Что со шлюзом; «на выпуске» не говорится: версия в строке и так видна."""
    if st.state in ("", "done", "old"):
        return ""
    r, seen = st.reason, s.seen_at.get(int(g.slot))
    return host_words.gateway(st.state, tag=str(st.tag), prev=str(st.prev),
                              reason="" if r is None else fleet_words.why_words(r.why, r.code, r.key, int(r.n)),
                              seen="" if seen is None else clock.tg_dt(seen))


def _gateways(s: Seen, aim: str, clock: Clock) -> tuple[list[tuple[str, str]], list[str], bool]:
    """(строки шлюзов, строки «не из выпуска», нужен повтор)."""
    run, rows, others, again = hosts.active(s.run), [], [], False
    named = {int(o.slot) for o in s.plan.obstacles} if s.plan is not None else set()
    fleet_want = str(s.plan.goal or s.plan.release) if s.plan is not None else str(s.state.available)
    for g in s.fleet:
        slot = s.slots.get(int(g.slot))
        if slot is None:                                   # слот сняли между чтениями
            continue
        name = kb.gateway(gw_words.name(int(slot.id), str(slot.name)), int(slot.id))
        label = words.gateway(name, str(slot.label))
        if not slot.usable:
            rows.append((label, gw_words.OTHER_LINE))
            continue
        st = hosts.gateway(g, run, fleet_want)
        # «не вернулся» в записи хода — итог того хода: повторить его нечем, шлюз ведут дальше сами
        again = again or (run is None and st.state == "rfailed" and g.step is not None and not g.step.run)
        late = g.release and hosts.behind(str(g.version), aim)
        # выпуски ещё не проверялись — из выпуска ли сборка, не узнать; мешающий начать ход назван своей строкой
        if not g.release and s.state.checked is not None and int(g.slot) not in named:
            others.append(words.other_build(name, str(slot.label), str(g.version)))
        said = _gw_said(g, st, s, clock)
        value = words.arrow(str(g.version), aim) if late else words.version(str(g.version))
        rows.append((label, value + (f" · {said}" if said else "")))
    if len(rows) > SHOWN:
        rows = [*rows[:SHOWN], (words.MORE, words.more(len(rows) - SHOWN))]
    return rows, others, again


def _obstacles(s: Seen, want: str, clock: Clock) -> list[str]:
    """Кто не даёт начать ход к `want` (пусто — повтор к версии сервера); слот, снятый между чтениями, не в счёт."""
    if s.plan is None or not s.plan.obstacles:
        return []
    who = []
    for o in s.plan.obstacles:
        slot = s.slots.get(int(o.slot))
        if slot is None:
            continue
        seen = s.seen_at.get(int(o.slot)) if o.why == "offline" else None
        name = kb.gateway(gw_words.name(int(slot.id), str(slot.name)), int(slot.id))
        who.append(host_words.obstacle(name, o.why, str(o.version), "" if seen is None else clock.tg_dt(seen)))
    return host_words.not_ready(want, who) if who else []


def _retries(st: str, plan: Plan | None, again: bool) -> bool:
    """Есть ли что повторить: отменённому ходу нужна та же цель под потолком, неудавшемуся откату — нет (сервер мог на
    ней и остаться). Не узнать цели — кнопки нет: агент ответил бы отказом."""
    if st == "running" or plan is None or plan.obstacles:
        return False
    return st == "rbfail" or st == "back" and plan.blocked is None or again


def _parts(s: Seen, gateways: bool, clock: Clock) -> screens.Parts:
    st, plan, want = _status(s), s.plan, _want(s)
    aim = str(s.run.tag) if st == "running" and s.run is not None else want if st != "ok" else ""
    now = str(s.installed.version)
    server = words.arrow(now, aim) if aim and not hosts.same(now, aim) else words.version(now)
    shown, others, again = _gateways(s, aim, clock)
    last = words.CHECKING if s.checking else words.NEVER if s.state.checked is None else clock.tg_r(s.state.checked)
    rows = [(host_words.SERVER, server), *shown, (words.NOTIFY, kb.mute(not s.state.muted)),
            (words.SCHEDULE, kb.schedule(words.every(s.v.text(POLL_SCHEDULE)))), (words.LAST, last)]
    lines = [*others, *words.skipped([str(k.tag) for k in s.state.skipped])]
    going = st == "running"
    if not going and plan is None and s.state.available:
        lines.append(words.unknown(str(s.state.available)))
    elif not going and plan is not None and plan.blocked is not None:
        lines.append(words.blocked(want))
    elif not going:
        lines += _obstacles(s, "" if st == "rbfail" else want, clock)
    start = (not going and st in ("avail", "back_newer", "late") and plan is not None and bool(plan.goal)
             and plan.blocked is None and not plan.obstacles)
    button = fleet.start(words.start(str(plan.goal)), str(plan.goal)) if start and plan is not None else (
        fleet.retry() if _retries(st, plan, again) else "")
    if start and any(g.release for g in s.fleet):
        button = rich.quote(words.ORDER_LATE if st == "late" else words.ORDER, more=True) + button
    tail = rich.para(*lines) if lines else ""
    # список изменений — у цели кнопки: у выравнивания по серверу его нет
    folded = not going and plan is not None and hosts.same(str(plan.tag), str(plan.goal))
    page = terms.page(sections.path(), terms.UPDATES, rows, lead=_lead(s, st), tail=tail + button)
    if folded and plan is not None:
        fold = words.changes(str(plan.body), str(plan.tag), s.v.text(REPO), words.visible(page))
        page = terms.page(sections.path(), terms.UPDATES, rows, lead=_lead(s, st), tail=tail + fold + button)
    return page, common.under(gateways)


section.declare(section.Section(
    kb.SEC, HERE[0], _seen, _parts, dated=True, opens=True,
    picks=(section.Pick(POLL_SCHEDULE, words.SCHEDULE, frozenset(words.EVERY), lambda _was, now: words.schedule_said(now),
                        layer=lambda s, _clock: (words.schedule_layer(s.v.text(POLL_SCHEDULE)), kb.schedules())),)))


# ── доступный выпуск ─────────────────────────────────────────────────────────
async def _release(_ref: int, *, link: Link, gateways: bool = False, clock: Clock | None = None,
                   place: Place | None = None, **_: Any) -> screens.Parts:
    """Доступный выпуск — с версии на главной, с «обновить» и с уведомления: список изменений раскрыт, под ним
    «⬆️ Обновить» и «⬅️ Назад»; настроек здесь нет. Мешает переезд или шлюз — причина вместо кнопки. Обновлять нечего, ход
    идёт, отменён или нужен отставшим шлюзам — экран раздела: там это сказано."""
    s, assumed = await _seen(link), clock
    plan = s.plan
    if assumed is None or plan is None or not plan.tag or not hosts.same(str(plan.tag), str(plan.goal)) \
            or _status(s) not in ("avail", "back_newer"):
        return section.draw(section.of(kb.SEC), s, gateways, clock, place)
    tag = str(plan.tag)
    why = [words.blocked(tag)] if plan.blocked is not None else _obstacles(s, tag, assumed)
    path = rich.path(*steps(ADMIN), Step(words.RELEASE))
    tail = (rich.para(*why) if why else "") + fleet.release(words.INSTALL, "" if why else tag)
    fold = words.release(str(plan.body), tag, s.v.text(REPO), words.visible(path + tail))
    under = bar(ADMIN, "home", gateways=gateways, at_root=False)
    assert under is not None
    return path + fold + tail, under


screens.register(CHANGES, _release, role=ADMIN)


# ── открытие ─────────────────────────────────────────────────────────────────
async def _open(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, gateways: bool, data: dict[str, Any]) -> None:
    s, clock, place = section.of(kb.SEC), data.get("clock"), show.origin(cb)[1]
    seen = await _seen(link)
    assert clock is not None
    at = seen.state.checked
    known = hosts.active(seen.run) is not None or at is not None and 0 <= clock.elapsed(at) < FRESH_S
    first = section.draw(s, replace(seen, checking=not known), gateways, clock, place)
    await state.clear()
    await show.edit_nav(cb, db, *first)
    await cb.answer()
    if known:
        return
    got = await tried(link.of(updates_api.Api, "updates").check(), limit=CHECK_S)
    if isinstance(got, RemoteError):
        errors.note(got, errors.kind_of(got))
    failed = isinstance(got, RemoteError) or got.failed
    if answers.latest(cb):
        await _again(cb, db, link, gateways, clock, failed=failed)


async def _again(cb: CallbackQuery, db: Db, link: Link, gateways: bool, clock: Clock | None, *,
                 failed: bool) -> None:
    """Экран после проверки — на своём месте, если человек за это время не ушёл с него; сбой показа — строкой журнала:
    экран по памяти уже стоит."""
    bot, place, pressed = show.origin(cb)
    try:
        # экран мог встать не на место нажатого: новым меню или потому, что того сообщения уже нет
        live = await db.run(nav.live, place)
        if live is None:
            return
        seen = replace(await _seen(link), failed=failed)
        if not answers.latest(cb):                          # чтение тоже ждёт: человек мог уйти за это время
            return
        parts = section.draw(section.of(kb.SEC), seen, gateways, clock, place)
        if live == pressed:
            await show.edit(cb, db, *parts)
        else:
            await body.edit(bot, place.chat, live, *parts)
    except (RemoteError, TelegramBadRequest) as e:
        log.warning("обновления: экран после проверки не перечитан (%s)", type(e).__name__)


async def on_open(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **data: Any) -> None:
    await _open(cb, state, db, link, gateways, data)


async def on_entry(cb: CallbackQuery, callback_data: UpdateCB, state: FSMContext, db: Db, link: Link,
                   gateways: bool = False, **data: Any) -> None:
    """«обновить» главной и «⬆️ Обновить» уведомления — доступный выпуск: выпуск кнопки экран не сверяет — он показывает
    нынешний. Нажатие не из живого меню (уведомление) — экран новым меню ниже."""
    _, place, mid = show.origin(cb)
    parts = await _release(0, link=link, gateways=gateways, clock=data.get("clock"), place=place)
    await state.clear()
    if await db.run(nav.live, place) == mid:
        await show.edit_nav(cb, db, *parts)
        await cb.answer()
        return

    async def shown() -> screens.Parts:
        return parts
    await outcome.done_anew(cb, db, shown, data, link=link, gateways=gateways)


async def on_mute(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Кнопка несёт положение, которого хотят: второе касание того же слова пишет то же. Без положения — устаревшая."""
    word = callback_data.val
    if word not in (sections.ON, sections.OFF):
        await errors.tell(cb, Toast.stale)
        return
    on = word == sections.ON
    await link.of(updates_api.Api, "updates").mute(not on)
    await state.clear()
    toast = toggle.said(words.NOTIFY_SAID, on)
    await outcome.done_here(cb, db, HERE, data, toast=toast, mark=words.NOTIFY, trace=toast, state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.updates")
    router.callback_query(SetCB.filter((F.sec == kb.SEC) & (F.act == "open")))(on_open)
    router.callback_query(SetCB.filter((F.sec == kb.SEC) & (F.act == "do") & (F.key == kb.QUIET)))(on_mute)
    router.callback_query(UpdateCB.filter(F.action == fleet.OPEN))(on_entry)
    return router


__all__ = ["make_router"]
