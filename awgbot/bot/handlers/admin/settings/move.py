"""move.py — «🚚 Порт или подсеть»: подготовка переезда — новый интерфейс рядом с прежним, на порту и в подсети, которые
назвал администратор, а не назвал — на случайном высоком порту и в первой свободной подсети.

Введённые порт и подсеть — черновик в данных диалога: виден на экране, ввод одного другого не теряет, отмена ввода —
тоже; открытие экрана заново и подъём его забывают. Форму подсети и частный диапазон проверяет бот («/24» и последний ноль можно
не писать), занятость порта и подсети — подъём: его отказ словами.

Переезд к открытию уже не начать — вместо экрана «🖥 Сервер AWG»: причину называет он.

«🚚 Поднять интерфейс» — долгое действие (`bot/ongoing.py`): меню сразу — «🖥 Сервер AWG», ход и итог — сообщением под
ним. Та же кнопка стоит на уведомлении «Новое ядро ждёт переезда»: черновика там нет, сервер приходит новым меню, а
уведомление теряет кнопку. Экран — диалог черновика: подъём с экрана берёт его до вызова, второе касание — устаревшее;
у уведомления диалога нет — берётся нажатое сообщение (`dialog.pressing`), и после удачи взятие остаётся. Кнопка
прежних выпусков несла порт в себе — она устаревшая.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import CallbackQuery, Message

from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Prepared, StartPlan
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Users
from awgbot.bot import dialog, errors, ongoing, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import move as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.middleware import ADMIN
from awgbot.bot.settings import moving, section
from awgbot.bot.states import MigrationPort, MigrationSubnet
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Port
from awgbot.render.settings import move as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast

SEC: Final = sections.MOVE
HERE: Final = sections.kind(SEC)
PORT: Final = "want_port"                # черновик: введённый порт
SUBNET: Final = "want_subnet"            # черновик: первые три октета введённой подсети

Draft = Mapping[str, Any]


@dataclass(frozen=True)
class Seen:
    """`ifaces` — со слов службы хоста: `None` — не прочиталось; `server` — прочитанное для «🖥 Сервер AWG», когда
    переезд уже не начать."""
    plan: StartPlan | None = None
    users: Users | None = None
    ifaces: Sequence[Iface] | None = None
    server: Any = None


def _host(got: Any) -> Any:
    """Ответ о хосте; служба хоста не ответила или занята — `None`, иной отказ — наружу."""
    if not isinstance(got, RemoteError):
        return got
    kind = errors.kind_of(got)
    if kind not in ("host", "host_busy"):
        raise got
    errors.note(got, kind)
    return None


async def _seen(link: Link) -> Seen:
    """Интерфейсы спрашиваются у службы хоста, только когда экран и правда будет: иначе их прочтёт «Сервер AWG»."""
    migration = link.of(migration_api.Api, "migration")
    state, plan, users = reads.batch_ok(await link.batch(
        migration.state.call(), migration.start_plan.call(), link.of(resolver_api.Api, "resolver").users.call()), "")
    if moving.blocked(state, None):
        return Seen(server=await section.of(sections.SERVER).seen(link))
    return Seen(plan, users, _host(await reads.tried(link.of(peers_api.Api, "peers").ifaces_strict())))


def _parts(s: Seen, draft: Draft, gateways: bool) -> screens.Parts:
    if s.server is not None:
        return section.of(sections.SERVER).parts(s.server, gateways)
    assert s.plan is not None and s.users is not None
    main = next((i for i in s.ifaces or () if i.role == "main"), None)
    port, prefix = draft.get(PORT), draft.get(SUBNET)
    rows = [(words.NOW, terms.UNREAD if main is None else words.now(main.port, str(main.subnet))),
            (words.PORT, kb.edit(kb.PORT, str(port) if port else words.RANDOM)),
            (words.SUBNET, kb.edit(kb.SUBNET, words.subnet(str(prefix)) if prefix else words.FREE))]
    if s.users.decision == "pending":
        rows.append((words.DNS, words.OWN_DNS))
    return (words.page(sections.path((sections.SERVER, terms.SERVER)), rows, int(s.plan.devices), int(s.plan.profiles),
                       kb.go_row()), common.under(gateways))


async def _draft(state: FSMContext) -> Draft:
    """Черновик открытого экрана. Экран — диалог черновика; пришли сюда не его открытием («Переехать сейчас») —
    показ его и открывает, с пустым черновиком."""
    try:
        return await dialog.alive(state, HERE)
    except SkipHandler:
        await dialog.opened(state, HERE)
        await state.update_data({dialog.DRAFT: HERE, PORT: None, SUBNET: None})
        return {}


async def _screen(_ref: int, *, link: Link, state: FSMContext | None = None, gateways: bool = False,
                  **_: Any) -> screens.Parts:
    seen = await _seen(link)
    draft = await _draft(state) if state is not None and seen.server is None else {}
    return _parts(seen, draft, gateways)


screens.register(HERE, _screen, role=ADMIN)


# ── ввод ─────────────────────────────────────────────────────────────────────
# что вводят: шаг диалога, ключ черновика, разбор, приглашение, строка с новым значением
_ASKS: Final[dict[str, tuple[State, str, Callable[[str], Any], Callable[[], tuple[str, ...]], str]]] = {
    kb.PORT: (MigrationPort.value, PORT, moving.port, words.ask_port, words.PORT),
    kb.SUBNET: (MigrationSubnet.value, SUBNET, moving.subnet, words.ask_subnet, words.SUBNET),
}


async def on_open(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, gateways: bool = False, **_: Any) -> None:
    shown = _parts(await _seen(link), {}, gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await dialog.opened(state, HERE)
    await state.update_data({dialog.DRAFT: HERE})
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


async def on_edit(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **data: Any) -> None:
    step, _, _, ask, _ = _ASKS[callback_data.key]
    seen = await _seen(link)
    shown = _parts(seen, {} if seen.server is not None else await dialog.alive(state, HERE), gateways)
    if seen.server is not None:
        await state.clear()
        await show.edit_nav(cb, db, *shown)
    else:
        await state.set_state(step)
        await show.ask_over(cb, db, state, ask(), HERE, 0, data, shown)
    await cb.answer()


async def _typed(message: Message, at: str, state: FSMContext, db: Db, link: Link, ctx: dict[str, Any]) -> None:
    """Принятое — в черновик, шаг ввода снят, прочее в данных диалога остаётся: так ввод одного не теряет другого."""
    _, key, parse, ask, row = _ASKS[at]
    memo = await dialog.alive(state, HERE)
    ctx = dict(ctx, link=link)
    await show.keep_input(db, message)
    try:
        got = parse((message.text or "").strip())
    except section.Bad as bad:
        await show.back_to_context(message, db, memo, fail=str(bad), again=ask(), state=state, **ctx)
        return
    await state.set_state(None)
    await state.update_data({key: got})
    await show.back_to_context(message, db, memo, mark=row, state=state, **ctx)


async def on_port(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    await _typed(message, kb.PORT, state, db, link, ctx)


async def on_subnet(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    await _typed(message, kb.SUBNET, state, db, link, ctx)


# ── подъём ───────────────────────────────────────────────────────────────────
def _refused(e: RemoteError, port: int | None) -> str | None:
    """Отказ подъёма словами; служба хоста не ответила — тоже его отказ: интерфейс не заводился."""
    code = str(e.data.get("why") or "")
    if e.name == "busy" and code not in ("preparing", "restart"):
        return None
    if e.name not in ("busy", "failed"):
        if errors.kind_of(e) != "host":
            return None
        code = "unavailable"
    return words.refused(code, e.data, port)


async def _prepare(cb: CallbackQuery, db: Db, link: Link, state: FSMContext, data: dict[str, Any], draft: Draft, *,
                   new: bool) -> bool:
    """Подъём по черновику; ответ — поднят ли."""
    port, prefix = draft.get(PORT), draft.get(SUBNET)
    await state.clear()
    migration = link.of(migration_api.Api, "migration")

    async def said(got: Prepared) -> str:
        return words.done(str(got.interface), int(got.port), str(got.subnet_prefix))
    done = await ongoing.run(
        cb, db, (sections.kind(sections.SERVER), 0), data, going=words.GOING,
        act=lambda: migration.prepare(None if port is None else Port(int(port)), prefix), said=said,
        refused=lambda e: _refused(e, port), new=new, state=state, link=link)
    return done is not None


async def on_go(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """С экрана — диалог черновика берётся до вызова; с уведомления, где диалога нет, — нажатое сообщение."""
    _, place, mid = show.origin(cb)
    if await db.run(nav.live, place) == mid:
        draft = await dialog.take(state, HERE)
        if draft is None:
            await errors.tell(cb, Toast.stale)
        else:
            await _prepare(cb, db, link, state, data, draft, new=False)
        return
    try:
        async with dialog.pressing(state, mid) as press:
            if await _prepare(cb, db, link, state, data, {}, new=True):
                press.seal()
    except dialog.Taken:
        await errors.tell(cb, Toast.stale)


def make_router() -> Router:
    router = Router(name="admin.settings.move")
    mine = F.sec == SEC
    router.callback_query(SetCB.filter(mine & (F.act == "open")))(on_open)
    router.callback_query(SetCB.filter(mine & (F.act == "edit") & F.key.in_(frozenset(_ASKS))))(on_edit)
    router.callback_query(SetCB.filter(mine & (F.act == "do") & (F.key == kb.GO) & (F.val == "")))(on_go)
    router.message(MigrationPort.value)(on_port)
    router.message(MigrationSubnet.value)(on_subnet)
    return router


__all__ = ["make_router"]
