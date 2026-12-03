"""common.py — помощники раздела профилей: профиль по номеру, ответы пачки чтений, предметный отказ агента словами
раздела, имя бота для ссылок, помощники диалогов ввода, обход страниц списков агента, все устройства профиля,
привязка Telegram, ручные причины блокировки.

Профиль по номеру читается двумя способами, оба здесь: `profile` — отказ «профиля нет» наружу, его ловит обработчик
своей таблицей; `profile_of` — `None`, для вида реестра и развилки «нет — другой экран». Таблица «профиля нет» одна
на раздел (`GONE`): таблица модуля — только она и свои коды поверх, иначе один и тот же пропавший профиль на одном
экране говорит одно, на соседнем — другое.

Пачка чтений профиля. Отказ любого чтения — отказ всей пачки, и «профиля нет» прежде прочих: профиль пропал между
чтениями, и остальные отказы пачки — его следствие. Одно правило у всех экранов раздела, иначе один и тот же
пропавший профиль на одном экране — всплывашка, а на соседнем — внутренняя ошибка.

Отказ → слова. Предметный отказ (`failed{why}`) раздел переводит сам по своей таблице «код → слова» (`render`):
нажатию — всплывашкой, как прежде, вводу — строкой «⚠️ …», которую вызывающий ставит итогом первой строкой
экрана-контекста. Код, которого в таблице нет, и прочие отказы (`denied`, `unavailable`, `timeout`, `busy`) уходят
входу как есть — его слова общие для всех разделов.

Диалоги ввода — у всех экранов раздела одни: ввод человека служебный (уходит с приглашением), после записи —
экран-контекст новым сообщением с итогом, профиль пропал — диалог закрыт и главная.
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Awaitable, Callable, Final, Mapping, Sequence, TypeVar, get_args

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.blocks.model import ManualProfile
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.store import Db, content
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Page
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap

PAGE: Final = 200                     # страница списков агента (`users.list`, `devices.list`): наибольшая по договору
TELEGRAM: Final = "telegram"
GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка
MANUAL: Final[tuple[str, ...]] = get_args(ManualProfile)     # ручные причины блокировки профиля, по порядку договора

T = TypeVar("T")


async def profile(link: Link, n: int) -> Profile:
    """Профиль по номеру; нет его — отказ `no_profile` наружу."""
    got: Profile = await link.of(users_api.Api, "users").get(n)
    return got


async def profile_of(link: Link, n: int) -> Profile | None:
    """Профиль по номеру; нет его — `None`."""
    try:
        return await profile(link, n)
    except RemoteError as e:
        if why(e) == NO_PROFILE:
            return None
        raise


def why(e: BaseException) -> str | None:
    """Код предметного отказа операции (`failed{why}`); иной отказ — `None`."""
    if isinstance(e, RemoteError) and e.name == "failed":
        code = e.data.get("why")
        return str(code) if code else None
    return None


def batch_ok(got: Sequence[Any]) -> list[Any]:
    """Ответы пачки чтений как есть; отказ — наружу, «профиля нет» прежде прочих."""
    failed = [one for one in got if isinstance(one, RemoteError)]
    if failed:
        raise next((e for e in failed if why(e) == NO_PROFILE), failed[0])
    return list(got)


async def refused(event: CallbackQuery | Message, e: BaseException, words: Mapping[str, str]) -> str:
    """Слова отказа `e` по таблице кода `words`. Нажатию — всплывашка (ответ на нажатие дан); вводу — ответ —
    строка «⚠️ …» для итога первой строкой. Кода в таблице нет — отказ поднимается дальше, ко входу."""
    code = why(e)
    said = words.get(code) if code is not None else None
    if said is None:
        raise e
    if isinstance(event, CallbackQuery):
        await event.answer(toast_cap(said), show_alert=True)
        return said
    return fail(said)


def bot_name(port: Any) -> str:
    """Имя своего бота для ссылок `t.me/…?start=` — тем же путём, что у главной администратора; пусто — ссылки
    текстом."""
    return str(port.identity().username or "")


# ── диалоги ввода ────────────────────────────────────────────────────────────

async def keep_input(db: Db, message: Message) -> None:
    """Ввод человека — служебный: уходит вместе с приглашением, когда приходит следующий шаг или возврат."""
    await db.run(content.add, message.chat.id, message.message_id)


async def back(message: Message, db: Db, state: FSMContext, data: Mapping[str, Any], ctx: dict[str, Any], *,
               note: str = "") -> None:
    """Экран-контекст диалога новым сообщением с итогом; пустые `data` — главная."""
    ctx.pop("bot", None)
    ctx.pop("chat_id", None)
    await show.back_to_context(message, db, data, note=note, state=state, **ctx)


async def gone(message: Message, db: Db, state: FSMContext, ctx: dict[str, Any]) -> None:
    """Профиль пропал, пока шёл диалог: диалог закрыт, экрана-контекста нет — главная."""
    await state.clear()
    await back(message, db, state, {}, ctx)


# ── чтения ───────────────────────────────────────────────────────────────────

async def pages(fetch: Callable[[int], Awaitable[Page[T]]], first: Page[T] | None = None) -> AsyncIterator[Page[T]]:
    """Страницы списка агента по очереди, курсором ответа: `fetch(after)` читает страницу с курсора, `first` —
    первая, если она уже пришла пачкой. Следующая читается, только когда её просят: вызывающий, который нашёл всё
    нужное, выходит раньше и лишних чтений не делает."""
    page = first if first is not None else await fetch(0)
    while True:
        yield page
        if page.next is None:
            return
        page = await fetch(int(page.next))


async def devices_all(link: Link, n: int, first: Page[Device] | None = None) -> list[Device]:
    """Все устройства владельца; `first` — первая страница, если она уже пришла пачкой."""
    devices = link.of(devices_api.Api, "devices")
    out: list[Device] = []
    async for page in pages(lambda after: devices.list(n, after, PAGE), first):
        out += page.items
    return out


def telegram_of(bindings: Sequence[Any]) -> Any | None:
    """Привязка Telegram среди привязок участника — первая; нет её — `None`."""
    return next((b for b in bindings if b.provider == TELEGRAM), None)


__all__ = ["GONE", "MANUAL", "PAGE", "TELEGRAM", "back", "batch_ok", "bot_name", "devices_all", "gone", "keep_input",
           "pages", "profile", "profile_of", "refused", "telegram_of", "why"]
