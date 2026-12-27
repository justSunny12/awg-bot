"""move_acts.py — начать, завершить и отменить переезд под «🔧 Сервис»: вопрос слоем над разделом, «да» — долгое действие
(`bot/ongoing.py`): меню сразу — снова «Сервис», ход и итог — сообщением под ним.

Вопрос открывает свой диалог, «да» берёт его до первого вызова: второе касание — устаревшая кнопка, а не второе действие.
Стадия сменилась, пока раздел или вопрос висел, — окно карты и перечитанный раздел; действие агенту не уходит.

Завершение необратимо: кто не переехал, теряет связь. Поэтому вопрос называет их поимённо по плану завершения — после
внеочередного опроса трафика (план судит, кто переехал, по его отметкам; опрос не удался — по прежним) — и шлюзы на
прежнем аплинке. Плана не узнать — вопроса нет, отказ словами. План устарел к нажатию — агент судит заново сам.

Имена — одной пачкой: все записи устройств (`devices.all`: двойник людям скрыт, среди видимых записей его нет) и
профили страницами, а не чтение на строку. Для итога записи читаются до действия: после завершения двойников, которых
оно назвало, может уже не быть, а для вопроса — после плана: устройство, заведённое за время опроса, в плане уже есть.
Сколько теряет связь, говорит план, а не число найденных имён: записи не нашлось — «устройство без имени». Имён больше, чем помещается, — хвост «и ещё N»:
в вопросе — дверью на «Потеряют связь» или снимком, в итоге — снимком (`lists/snapshot`).

«🚚 Начать переезд» стоит и на уведомлении «Нужен переезд профилей»: вопрос приходит новым меню «Сервис», уведомление
остаётся как было (`show.over`).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, TypeVar

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Finished, MigrationState, Started
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import dialog, errors, links, ongoing, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import move_acts as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.lists import snapshot
from awgbot.bot.settings import moving
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Page
from awgbot.render import device_label
from awgbot.render import links as grammar
from awgbot.render import profile as profile_words
from awgbot.render.settings import move_acts as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast

T = TypeVar("T")

HOME: Final = (sections.kind(sections.SERVICE), 0)              # «Сервис»: хозяин вопросов и цель исходов
ASKED: Final = {sections.START: "mig_start", sections.FINISH: "mig_finish", sections.CANCEL: "mig_cancel"}
YES: Final = {kb.yes(key).key: key for key in ASKED}
# стадия, в которой вопрос и его «да» живы
_STAGE: Final = {sections.START: "prepared", sections.FINISH: "running", sections.CANCEL: "running"}
SHOWN: Final = 20                      # имён в итоге и в вопросе, дальше — хвост
SHOWN_NONE: Final = 5                  # имён у «не начат»
ROOM: Final = 600                      # знаков имён в вопросе завершения: слой не выше экрана
ROOM_STAY: Final = 200                 # и тех, кому новая конфигурация не положена
Named = tuple[int, Sequence[str], str]                          # сколько, показанные имена, хвост


@dataclass(frozen=True)
class Names:
    """Записи всех устройств и первая страница профилей — одной пачкой."""
    devices: dict[int, Device]
    first: Page[Profile]


async def _read(link: Link, *more: Any) -> tuple[Names, list[Any]]:
    """Все записи устройств, первая страница профилей и `more` — одной пачкой."""
    devices, first, *rest = reads.batch_ok(await link.batch(
        link.of(devices_api.Api, "devices").all.call(), link.of(users_api.Api, "users").list.call("name", 0, reads.PAGE),
        *more), "")
    return Names({int(d.id): d for d in devices}, first), rest


async def _names(link: Link, names: Names, ids: Sequence[Any]) -> list[str]:
    """«Профиль — устройство» по номерам `ids`, по порядку и столько же, сколько номеров: записи нет — без имени."""
    rows = [names.devices.get(int(n)) for n in ids]
    owners = await reads.profiles(link, {int(d.profile) for d in rows if d is not None}, names.first)
    out = []
    for d in rows:
        if d is None:
            out.append(words.NAMELESS)
            continue
        p = owners.get(int(d.profile))
        out.append(words.name(None if p is None else profile_words.title(p.name, admin=p.admin),
                              device_label.title(d.name, keyed=d.keyed, address=str(d.address)), gateway=d.gateway))
    return out


def _stale(key: str, state: MigrationState) -> str:
    """Окно «экран устарел» по стадии; пусто — стадия та, при которой вопрос живёт."""
    if state.stage == _STAGE[key]:
        return ""
    if key == sections.START:
        return words.RUNNING_STALE if state.stage == "running" else Toast.stale
    return terms.MIG_STALE


async def _say_stale(cb: CallbackQuery, db: Db, said: str, state: FSMContext, link: Link, data: dict[str, Any]) -> None:
    """Окно и перечитанный раздел; нажато не в меню (уведомление) — только окно: уведомление разделом не становится."""
    _, place, mid = show.origin(cb)
    if await db.run(nav.live, place) != mid:
        await errors.tell(cb, said)
        return
    await outcome.done_here(cb, db, HOME, data, fail=said, state=state, link=link)


async def _snap(db: Db, data: dict[str, Any], cb: CallbackQuery, title: str, names: list[str], shown: int) -> str:
    """Параметр снимка всех `names`, когда показаны не все; иначе или без имени бота — пусто."""
    if len(names) <= shown:
        return ""
    clock = data["clock"]
    return await db.run(snapshot.keep, links.bot_name(data.get("port")), show.origin(cb)[1].chat, title, names,
                        now=clock.now, tz=clock.tz)


# ── вопросы ──────────────────────────────────────────────────────────────────
async def _ask(cb: CallbackQuery, key: str, layer: tuple[str, ...], state: FSMContext, db: Db, link: Link,
               data: dict[str, Any]) -> None:
    await state.clear()
    await dialog.opened(state, ASKED[key])
    await show.over(cb, db, *HOME, layer, data, link=link, state=state)
    await cb.answer()


async def on_start(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    said = _stale(sections.START, await link.of(migration_api.Api, "migration").state())
    if said:
        await _say_stale(cb, db, said, state, link, data)
        return
    await _ask(cb, sections.START, (*words.start_layer(), kb.start()), state, db, link, data)


async def on_cancel(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    mig = link.of(migration_api.Api, "migration")
    got, progress = reads.batch_ok(await link.batch(mig.state.call(), mig.progress.call()), "")
    said = _stale(sections.CANCEL, got)
    if said:
        await _say_stale(cb, db, said, state, link, data)
        return
    await _ask(cb, sections.CANCEL, (*words.cancel_layer(int(progress.moved)), kb.cancel()), state, db, link, data)


async def _gateways(link: Link, old: Sequence[Any]) -> list[str]:
    """Имена шлюзов на прежнем аплинке; слоты читаются, только когда такие есть."""
    if not old:
        return []
    wanted = {int(o.slot) for o in old}
    return [str(s.name) for s in await link.of(slots_api.Api, "slots").list() if int(s.id) in wanted]


async def on_finish(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    mig = link.of(migration_api.Api, "migration")
    got, old = reads.batch_ok(await link.batch(mig.state.call(), link.of(slots_api.Api, "slots").old_uplink.call()), "")
    said = _stale(sections.FINISH, got)
    if said:
        await _say_stale(cb, db, said, state, link, data)
        return
    try:                            # план судит, кто переехал, по отметкам последнего опроса, а сам их не освежает
        await link.of(traffic_api.Api, "traffic").poll_now()
    except RemoteError as e:
        moving.quiet(e)
    try:
        plan = await mig.finish_plan()
    except RemoteError as e:            # не узнать, кто потеряет связь, — необратимое без имён не предлагается
        kind = errors.kind_of(e)
        if kind == "denied":
            raise
        errors.note(e, kind)
        await errors.tell(cb, words.NO_PLAN)
        return
    names, _ = await _read(link)
    dropped, twinless = await _names(link, names, plan.dropped), await _names(link, names, plan.twinless)
    stay = await _names(link, names, plan.stay)
    drop_n, twin_n = words.fit(dropped, SHOWN, ROOM), words.fit(twinless, SHOWN, ROOM)
    drop_more = (words.more_go(len(dropped) - drop_n, grammar.build(grammar.MIGDROP)) if len(dropped) > drop_n else "")
    param = await _snap(db, data, cb, words.TWINLESS_TITLE, twinless, twin_n)
    twin_more = words.more_go(len(twinless) - twin_n, param) if len(twinless) > twin_n else ""
    stay_n = words.fit(stay, SHOWN, ROOM_STAY)
    param = await _snap(db, data, cb, words.STAY_TITLE, stay, stay_n)
    stay_more = words.more_go(len(stay) - stay_n, param) if len(stay) > stay_n else ""
    layer = words.finish_layer(dropped[:drop_n], drop_more, twinless[:twin_n], twin_more, stay[:stay_n], stay_more,
                               dropped_n=len(dropped), twinless_n=len(twinless), stay_n=len(stay),
                               gateways=await _gateways(link, old))
    await _ask(cb, sections.FINISH, (*layer, kb.finish()), state, db, link, data)


# ── действия ─────────────────────────────────────────────────────────────────
def _refused(e: RemoteError, why: Callable[[str], str | None]) -> str | None:
    """Отказ действия словами: исход неизвестен — так и сказано; занято — подождать; предметный — словами `why`; прочее
    (`None`) — общими словами отказа."""
    unsure = errors.unsure(e)
    if unsure is not None:
        return errors.line(unsure)
    code = str(e.data.get("why") or "")
    if e.name == "busy" and not e.data.get("retry"):
        return words.busy(code)
    if e.name != "failed":
        return None
    return words.not_running() if code == "not_running" else why(code)


def _start_why(e: RemoteError) -> Callable[[str], str | None]:
    def why(code: str) -> str | None:
        said = words.start_why(code, e.data)
        return words.start_refused(said) if said else None
    return why


def _finish_why(_e: RemoteError) -> Callable[[str], str | None]:
    """Своих слов у отказов завершения нет: «не идёт» и «занято» сказаны раньше."""
    return lambda _code: None


def _cancel_why(e: RemoteError) -> Callable[[str], str | None]:
    """Переезд, затеянный сменой ядра, не отменяется (`blocked`): его поколение — в данных отказа."""
    generation = e.data.get("generation")
    aim = generation if isinstance(generation, int) else 0
    return lambda code: words.cancel_refused(aim) if code == "blocked" else None


async def _named(link: Link, names: Names, db: Db, data: dict[str, Any], cb: CallbackQuery, title: str, ids: Sequence[Any],
                 most: int) -> Named:
    shown = await _names(link, names, ids)
    param = await _snap(db, data, cb, title, shown, most)
    rest = words.more(len(shown) - most, links.bot_name(data.get("port")), param) if len(shown) > most else ""
    return len(shown), shown[:most], rest


async def on_yes(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    key = YES[callback_data.key]
    mig = link.of(migration_api.Api, "migration")
    names = Names({}, Page(items=()))
    async with dialog.acting(state, ASKED[key]):
        if key == sections.CANCEL:                      # итог отмены имён не называет
            got = await mig.state()
        else:
            names, (got,) = await _read(link, mig.state.call())
    await state.clear()
    said = _stale(key, got)
    if said:
        await _say_stale(cb, db, said, state, link, data)
        return

    async def named(title: str, ids: Sequence[Any], most: int = SHOWN) -> Named:
        return await _named(link, names, db, data, cb, title, ids, most)

    async def started(s: Started) -> str:
        if not s.started:
            _, shown, rest = await named(words.FAILED_TITLE, s.failed, SHOWN_NONE)
            return words.not_started(shown, rest)
        _, shown, rest = await named(words.FAILED_TITLE, s.failed)
        return words.started(int(s.born), int(s.already), int(s.profiles), int(s.devices), shown, rest, driven=s.driven)

    async def finished(f: Finished) -> str:
        dropped = await named(words.DROPPED_TITLE, f.dropped)
        if f.failed:
            return words.partial(int(f.pairs), await named(words.KEPT_TITLE, f.failed), dropped)
        if f.promoted is None:
            return words.unpromoted(int(f.pairs), dropped)
        return words.finished(int(f.pairs), dropped, restart=f.restart_at is not None, generation_next=f.generation_next)

    async def cancelled(moved: int) -> str:
        return words.cancelled(int(moved))

    if key == sections.START:
        await _run(cb, db, data, state, link, words.STARTING, mig.start, started, _start_why)
    elif key == sections.FINISH:
        await _run(cb, db, data, state, link, words.FINISHING, mig.finish, finished, _finish_why)
    else:
        await _run(cb, db, data, state, link, words.CANCELLING, mig.cancel, cancelled, _cancel_why)


async def _run(cb: CallbackQuery, db: Db, data: dict[str, Any], state: FSMContext, link: Link, going: str,
               act: Callable[[], Awaitable[T]], said: Callable[[T], Awaitable[str]],
               why: Callable[[RemoteError], Callable[[str], str | None]]) -> None:
    async def told(got: T) -> str:
        return links.mark_new(await said(got))         # итог — сообщением под меню: его ссылки открываются новым
    await ongoing.run(cb, db, HOME, data, going=going, act=act, said=told, refused=lambda e: _refused(e, why(e)),
                      state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.move_acts")
    mine = (F.sec == sections.MIG) & (F.act == "do") & (F.val == "")
    router.callback_query(SetCB.filter(mine & (F.key == sections.START)))(on_start)
    router.callback_query(SetCB.filter(mine & (F.key == sections.FINISH)))(on_finish)
    router.callback_query(SetCB.filter(mine & (F.key == sections.CANCEL)))(on_cancel)
    router.callback_query(SetCB.filter(mine & F.key.in_(frozenset(YES))))(on_yes)
    return router


__all__ = ["make_router"]
