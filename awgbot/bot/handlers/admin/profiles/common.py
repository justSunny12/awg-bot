"""common.py — помощники раздела профилей: ответы пачки чтений, предметный отказ агента словами раздела, имя бота
для ссылок, помощники диалогов ввода, все устройства профиля, привязка Telegram.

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

from typing import Any, Final, Mapping, Sequence

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.store import Db, content
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap

PAGE: Final = 200                     # страница `devices.list`: наибольшая, что принимает договор
TELEGRAM: Final = "telegram"
GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка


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

async def devices_all(link: Link, profile: int, first: Any = None) -> list[Device]:
    """Все устройства владельца — страницами по очереди, курсором ответа; `first` — первая страница, если она уже
    пришла пачкой."""
    devices = link.of(devices_api.Api, "devices")
    page = first if first is not None else await devices.list(profile, 0, PAGE)
    out: list[Device] = list(page.items)
    while page.next is not None:
        page = await devices.list(profile, int(page.next), PAGE)
        out += page.items
    return out


def telegram_of(bindings: Sequence[Any]) -> Any | None:
    """Привязка Telegram среди привязок участника — первая; нет её — `None`."""
    return next((b for b in bindings if b.provider == TELEGRAM), None)


__all__ = ["GONE", "PAGE", "TELEGRAM", "back", "batch_ok", "bot_name", "devices_all", "gone", "keep_input",
           "refused", "telegram_of", "why"]
