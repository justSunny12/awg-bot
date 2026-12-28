"""service.py — «🔧 Сервис»: живость AWG, часовой пояс показа, ход переезда и перезапуски AWG и бота.

Пояс действует сразу: выбор или ввод пишет ключ, пояс перечитывается у агента (`bot/zone.py`), и этот же экран рисуется
уже в новом поясе. Сдвиг человек пишет как удобно — «+3», «3», «-3:30», «UTC+3»: агенту уходит «UTC+3», имя пояса — как
есть, его проверяет агент.

Перезапуск AWG рвёт соединения, поэтому «да» берёт вопрос до вызова (`dialog.acting`): второе касание — устаревшая
кнопка, а не второй перезапуск. Сразу после него AWG замеряется: строка «🖥 AWG» говорит о свежем замере. Служба хоста
отказала — причина её словами; исход неизвестен — не «не перезапущен».

Перезапуск бота — перезапуск службы агента: меню становится обещанием «вернётся через несколько секунд» до вызова, а
исполняет его возврат агента (`bot/restart.py`). Обрыв соединения вместо ответа — обычная удача; отказ снимает обещание
и возвращает раздел с причиной.

«↑ и ↓ у трафика» — настройка показа бота, не ключ агента: бот пишет её в своё хранилище, сбрасывает память входа, и раздел
рисуется уже с новым положением; трафик частями видят только экраны администратора.

Кнопки переезда и «🔑 Ключи линка» здесь только рисуются: их разбирают свои разделы.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import FORMAT, TIMEZONE, Zone
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.bot import dialog, errors, outcome, restart, screens, show, ui, zone
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import service as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.middleware import ARROWS
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.bot.store import Db, meta
from awgbot.proto.errors import RemoteError
from awgbot.render import toggle
from awgbot.render.clock import Clock
from awgbot.render.settings import service as words
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast

SEC: Final = kb.SEC
HOME: Final = (sections.kind(SEC), 0)                         # экран раздела: хозяин слоёв и цель исходов
ASKED: Final = {kb.AWG: "svc_awg", kb.BOT: "svc_bot"}          # вид диалога вопроса о перезапуске
# сдвиг, как его пишут: «+3», «3», «-3:30», «UTC+3»; минус — и типографский
_SHIFT: Final = re.compile(r"(?:UTC)?\s*([+\-−]?)\s*(\d{1,2}(?::\d{2})?)", re.IGNORECASE)
_UNSURE_HOST: Final = frozenset({"io", "closed"})                # служба хоста: вызов ушёл, ответа нет


@dataclass(frozen=True)
class Seen:
    """`rekey` — шлюзы, которым смену ключей можно предложить каналом."""
    zone: Zone
    moving: MigrationState
    progress: Progress
    orphans: Sequence[Any]
    rekey: Sequence[Any]
    alive: Alive


async def _seen(link: Link) -> Seen:
    """Одна пачка мгновенных чтений: ход переезда и двойники после отмены нужны не во всякой стадии, но в пачке они
    ничего не стоят."""
    migration = link.of(migration_api.Api, "migration")
    got = await link.batch(link.of(settings_api.Api, "settings").zone.call(), migration.state.call(),
                           migration.progress.call(), migration.orphans.call(),
                           link.of(slots_api.Api, "slots").rekey_slots.call(), link.of(peers_api.Api, "peers").alive.call())
    z, state, progress, orphans, rekey, alive = batch_ok(got, "")
    return Seen(z, state, progress, orphans, rekey, alive)


def _awg(s: Seen, clock: Clock) -> str:
    a = s.alive
    if a.ok is None or (a.ok and a.at is None):
        return words.UNMEASURED
    return words.alive(clock.tg_r(a.at)) if a.ok and a.at is not None else words.DOWN


def _parts(s: Seen, gateways: bool, clock: Clock, *, arrows: bool) -> screens.Parts:
    z, stage = s.zone, s.moving.stage
    other = z.source == "conf" and z.name != z.host
    rows = [(words.AWG, _awg(s, clock)),
            (words.ZONE, f"{words.zone(clock.label(), words.offset(z.host, clock) if other else '')} · "
                         f"{sections.picks(SEC, TIMEZONE, terms.EDIT)}"),
            (words.ARROWS, sections.lever(SEC, kb.ARROWS, arrows))]
    if stage == "running":
        p = s.progress
        done = (words.progress((p.profiles_done, p.profiles_total), (p.devices_done, p.devices_total))
                if p.devices_total else words.MOVING_EMPTY)
        rows.append((words.MOVE, f"{done} · {ui.word(words.PENDING, sections.mig(sections.PENDING))}"))
    if stage == "prepared" and s.orphans:
        rows.append((words.ORPHANS, ui.word(str(len(s.orphans)), sections.mig(sections.ORPHANS))))
    tail = ((rich.para(words.MOVING) if stage == "running" else "") + kb.restarts()
            + (kb.start() if stage == "prepared" else kb.running(driven=s.moving.driven) if stage == "running" else "")
            + kb.link_keys(bool(s.rekey)))
    whose = words.SET_HERE if z.source == "conf" else words.AS_SERVER
    note = "\n".join([words.NOTE, words.zone_note(z.name, whose, z.host if other else ""), words.ARROWS_NOTE])
    lead = words.bad_zone(z.bad) if z.source == "conf_bad" else ""
    return terms.page(sections.path(), terms.SERVICE, rows, note, lead=lead, tail=tail), common.under(gateways)


# ── пояс ─────────────────────────────────────────────────────────────────────
def _zone_word(text: str) -> str:
    """Сдвиг — словом ключа «UTC±Ч[:ММ]», имя — как есть; верно ли оно, скажет агент."""
    if not text:
        raise section.Bad(terms.EMPTY)
    most = TIMEZONE.limits.max
    if most is not None and len(text) > most:
        raise section.Bad(words.NO_SUCH_ZONE)
    shift = _SHIFT.fullmatch(text)
    if shift is None:
        return text
    return f"UTC{'-' if shift.group(1) in ('-', '−') else '+'}{shift.group(2)}"


async def _put_zone(link: Link, _ref: int, word: str) -> section.Marks:
    await values.put(link, TIMEZONE, word)
    return None


def _said(was: str, now: str) -> str:
    return words.ZONE_TO_SERVER if now == sections.NONE else words.zone_said(was, now)


section.declare(section.Section(
    SEC, HOME[0], _seen, _parts, dated=True, arrows=True,
    fields=(section.Field(TIMEZONE, words.ZONE,
                          lambda _s, clock: terms.ask(words.ZONE_TITLE, clock.label(), words.ZONE_HINT), _zone_word,
                          _put_zone, {FORMAT: words.NO_SUCH_ZONE}, after=zone.after),),
    picks=(section.Pick(TIMEZONE, words.ZONE, frozenset({*kb.OFFSETS, sections.NONE}), _said,
                        layer=lambda _s, clock: (words.zone_layer(clock.label()), kb.zones()), after=zone.after),)))


# ── перезапуски ──────────────────────────────────────────────────────────────
def _unsure(e: RemoteError) -> errors.Kind | None:
    """Исход неизвестен — у агента или у службы хоста (вызов ушёл, ответ не пришёл)."""
    kind = errors.unsure(e)
    if kind is None and errors.kind_of(e) == "host":
        code = e.data.get("code")
        if code == "timeout" or (code == "unavailable" and e.data.get("why") in _UNSURE_HOST):
            return "timeout"
    return kind


def _why(e: RemoteError, kind: errors.Kind) -> str:
    """Причина отказа: текст службы хоста, если она его назвала, иначе общие слова вида."""
    detail = e.data.get("detail")
    return detail if isinstance(detail, str) and detail.strip() else errors.said(kind)


async def on_ask(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    key = callback_data.key
    ask, cost = (words.AWG_ASK, words.AWG_COST) if key == kb.AWG else (words.BOT_ASK, words.BOT_COST)
    await state.clear()
    await dialog.opened(state, ASKED[key])
    await show.over(cb, db, *HOME, (rich.para(ask), rich.para(cost), kb.ask(key, danger=key == kb.AWG)), data,
                    link=link, state=state)
    await cb.answer()


async def on_awg(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    peers = link.of(peers_api.Api, "peers")
    try:
        async with dialog.acting(state, ASKED[kb.AWG]):
            await peers.restart()
    except RemoteError as e:
        unsure, kind = _unsure(e), errors.kind_of(e)
        if unsure is None and kind not in ("host", "host_busy"):
            raise
        errors.note(e, kind)
        await state.clear()
        said = errors.said(unsure) if unsure is not None else words.awg_failed(_why(e, kind))
        await outcome.done_here(cb, db, HOME, data, fail=said, state=state, link=link)
        return
    try:
        await peers.alive_refresh()
    except RemoteError as e:                                # замер не вышел — строка «AWG» говорит прежний
        errors.note(e, errors.kind_of(e))
    await state.clear()
    await outcome.done_here(cb, db, HOME, data, toast=words.AWG_DONE, mark=words.AWG, trace=words.AWG_DONE,
                            state=state, link=link)


async def on_bot(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await dialog.claim(state, ASKED[kb.BOT])
    await state.clear()
    _, place, mid = show.origin(cb)
    await show.edit(cb, db, words.BOT_GOING, None)
    await restart.promise(db, place.chat, mid)              # до приказа: ответ агента может и не прийти
    try:
        await link.of(updates_api.Api, "updates").restart()
    except RemoteError as e:
        if _unsure(e) is None:
            kind = errors.kind_of(e)
            errors.note(e, kind)
            await restart.withdraw(db, place.chat, mid)
            await outcome.done_here(cb, db, HOME, data, fail=words.bot_failed(_why(e, kind)), state=state, link=link)
            return
    await cb.answer()


# ── ↑ и ↓ у трафика ──────────────────────────────────────────────────────────
async def on_arrows(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Кнопка несёт положение, которого хотят: второе касание того же слова пишет то же. Без положения — устаревшая."""
    word = callback_data.val
    if word not in (sections.ON, sections.OFF):
        await errors.tell(cb, Toast.stale)
        return
    on = word == sections.ON
    await db.run(meta.set_arrows, on)
    gate = data.get("gate")
    if gate is not None:
        gate.forget(None)                                   # следующее обновление возьмёт положение из хранилища
    await state.clear()
    toast = toggle.said(words.ARROWS_SAID, on)
    await outcome.done_here(cb, db, HOME, {**data, ARROWS: on}, toast=toast, mark=words.ARROWS, trace=toast, state=state,
                            link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.service")
    mine = (F.sec == SEC) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & F.key.in_(frozenset(ASKED))))(on_ask)
    router.callback_query(SetCB.filter(mine & (F.key == kb.AWG + kb.YES)))(on_awg)
    router.callback_query(SetCB.filter(mine & (F.key == kb.BOT + kb.YES)))(on_bot)
    router.callback_query(SetCB.filter(mine & (F.key == kb.ARROWS)))(on_arrows)
    return router


__all__ = ["make_router"]
