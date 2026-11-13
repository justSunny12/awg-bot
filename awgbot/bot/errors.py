"""errors.py — отказ словами человеку: один способ на весь бот.

Три слоя:
  • error_text(e) / error_line(e) — что сказать человеку про исключение.
    Отказы проекта (ServiceError и потомки, отказ переезда, отказы слоёв AWG,
    маршрутизации и почты) несут текст, написанный для человека, — он и идёт в чат
    (всплывашка — как есть, строка сообщения — с ⚠️ и экранированием для HTML,
    кроме отказов, размеченных тем, кто бросил). Отказ агента, пришедший через
    клиента (`ApiError` / `RemoteError` с пометкой операции), несёт код, а не
    фразу: слова — из реестра `bot/texts/refusals` по операции и причине, затем по
    общему коду. Агент не ответил вовсе (`AgentDown`) — слова заглушки без
    подсказки (кто спрашивает, здесь не известно). Всё прочее (KeyError,
    TypeError, сбой базы, отказ агента без слов) — «внутренняя ошибка, подробности
    в журнале»: сырой текст исключения человеку не показывается, в журнал — с трассой.
  • Stubs и agent_down — агент не ответил: заглушка новым сообщением, живое меню
    не переписывается; пользователю — одна строка, администратору — подсказка и
    «🔄 Повторить» (повтор экрана реестра, на котором агент замолчал).
  • on_error — обработчик ошибок диспетчера (dp.errors): обработчик упал —
    человек получает всплывашку (кнопка) или строку (сообщение) вместо
    тишины, журнал — трассу. Страховка, а не замена точечных except: только
    точечный except вернёт живое меню и скажет, что делать дальше.
"""
from __future__ import annotations

import html
import logging
from typing import Any, Awaitable, Callable

from aiogram.types import CallbackQuery, ErrorEvent, Message

from awgbot.bot.agent.client import AgentDown
from awgbot.bot.agent.refusal import op_of
from awgbot.bot.texts import refusals
from awgbot.proto.errors import ApiError
from awgbot.render.textfmt.atoms import toast_cap

log = logging.getLogger("awgbot.bot.errors")

INTERNAL = "Внутренняя ошибка — подробности записаны в журнал бота"

# слова, которые сами начинаются значком итога, строка сообщения не помечает второй раз
_MARKED = ("⚠️",)


def _spoken() -> tuple:
    """Исключения с текстом для человека. Лениво: бот не тянет слои при импорте."""
    from awgbot.domain.migration.common import ServiceErrorMigration
    from awgbot.domain.services import ServiceError
    from awgbot.infra.awg import AwgError
    from awgbot.infra.mail import MailError
    from awgbot.infra.routing import RoutingError
    return (ServiceError, ServiceErrorMigration, AwgError, RoutingError, MailError)


def _agent_said(e: BaseException) -> refusals.Said | None:
    """Слова отказа агента: заглушка, если агент не ответил; слова кода, если отказ пришёл
    через клиента; иначе — `None` (отказ не агента или без слов)."""
    if isinstance(e, AgentDown):
        return refusals.Said(refusals.common.AGENT_DOWN_USER)
    if isinstance(e, ApiError):
        op = op_of(e)
        if op:
            return refusals.said(e.name, e.data, op)
    return None


def spoken(e: BaseException) -> bool:
    """True — текст исключения написан для человека и его можно показать."""
    return isinstance(e, _spoken()) or _agent_said(e) is not None


def _unmarked(text: str) -> str:
    from awgbot.render.textfmt.atoms import _TAG
    return html.unescape(_TAG.sub("", text))


def error_text(e: BaseException) -> str:
    """Текст без разметки (всплывашка, подпись): отказ проекта — его слова,
    прочее — INTERNAL. Отказ с HTML-разметкой — теги сняты."""
    said = _agent_said(e)
    if said is not None:
        return (_unmarked(said.text) if said.markup else said.text).strip() or INTERNAL
    if not isinstance(e, _spoken()):
        return INTERNAL
    text = str(e).strip() or INTERNAL
    if getattr(e, "html", False):
        text = _unmarked(text)
    return text


def error_html(e: BaseException) -> str:
    """Текст для HTML-сообщения: экранирован, кроме отказов, размеченных тем,
    кто бросил (ServiceError.html, размеченные слова реестра)."""
    said = _agent_said(e)
    if said is not None:
        text = said.text.strip()
        if not text:
            return INTERNAL
        return text if said.markup else html.escape(text, quote=False)
    if not isinstance(e, _spoken()):
        return INTERNAL
    text = str(e).strip() or INTERNAL
    return text if getattr(e, "html", False) else html.escape(text, quote=False)


def error_line(e: BaseException, prefix: str = "⚠️") -> str:
    """Строка итога для сообщения: «⚠️ причина» (⚠️ — действие не выполнено,
    состояние не изменилось; 🔴 — состояние объекта). Слова отказа агента, которые
    уже начинаются значком, идут как есть."""
    text = error_html(e)
    if _agent_said(e) is not None and text.startswith(_MARKED):
        return text
    return f"{prefix} {text}"


def error_toast(e: BaseException) -> str:
    """Всплывашка: текст с заглавной, не длиннее предела Telegram."""
    return toast_cap(error_text(e))


# ── агент не ответил ────────────────────────────────────────────────────────

def down_parts(e: AgentDown, role: str = "") -> tuple[str, Any]:
    """Заглушка (текст, клавиатура): администратору — подсказка и «🔄 Повторить» экрана,
    на котором агент замолчал (не из реестра экранов — главной); прочим — одна строка без
    кнопок."""
    if role != "admin":
        return refusals.common.AGENT_DOWN_USER, None
    from awgbot.bot.keyboards.common import retry
    kind, ref = e.screen if e.screen is not None else ("main", 0)
    return refusals.common.AGENT_DOWN_ADMIN, retry(kind, ref)


async def agent_down(event: Any, e: AgentDown, role: str = "") -> None:
    """Агент не ответил на событие `event` (кнопка или сообщение): заглушка новым
    сообщением в тот же чат — живое меню остаётся как было; нажатие отвечено без
    всплывашки, чтобы не крутился значок ожидания."""
    log.warning("агент не ответил (%s): %s", e.cause.name, e.cause.data)
    target = event
    if isinstance(event, CallbackQuery):
        try:
            await event.answer()
        except Exception as e2:                             # noqa: BLE001 — колбэк уже отвечен или протух
            log.info("заглушка: ответ на нажатие не ушёл: %s", e2)
        target = event.message
    if not isinstance(target, Message):
        return
    text, markup = down_parts(e, role)
    try:
        await target.answer(text, reply_markup=markup)
    except Exception as e2:                                 # noqa: BLE001
        log.info("заглушка: сообщение не ушло: %s", e2)


Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class Stubs:
    """Внутренний промежуточный слой диспетчера (вокруг обработчика: роль, которую
    кладёт AccessMiddleware, уже в данных): обработчик, у которого агент не ответил,
    оставляет человеку заглушку его роли. Агент, не ответивший раньше обработчика
    (слой доступа, фильтр), — забота on_error: там слова без подсказки."""

    async def __call__(self, handler: Handler, event: Any, data: dict[str, Any]) -> Any:
        try:
            return await handler(event, data)
        except AgentDown as e:
            await agent_down(event, e, str(data.get("role") or ""))
            return None


async def on_error(event: ErrorEvent) -> bool:
    """Обработчик ошибок диспетчера: упавший обработчик не оставляет человека без
    ответа. Кнопка — всплывашка (если на колбэк ещё не отвечали — Telegram второй
    ответ отвергает, это не страшно), сообщение — строка «⚠️ …»; отказ проекта —
    его словами и warning в журнал, прочее — INTERNAL и трасса. Агент не ответил —
    заглушка без подсказки: роль здесь не известна."""
    e = event.exception
    update = event.update
    if isinstance(e, AgentDown):
        found = getattr(update, "callback_query", None) or getattr(update, "message", None)
        await agent_down(found, e)
        return True
    if spoken(e):
        log.warning("обработчик: отказ без перехвата (%s): %s", type(e).__name__, e)
    else:
        log.error("обработчик упал: %s: %s", type(e).__name__, e, exc_info=e)
    cb = getattr(update, "callback_query", None)
    if cb is not None:
        try:
            await cb.answer(error_toast(e), show_alert=True)
        except Exception as e2:                             # noqa: BLE001 — колбэк уже отвечен или протух
            log.info("обработчик ошибок: всплывашка не ушла: %s", e2)
        return True
    msg = getattr(update, "message", None)
    if msg is not None:
        try:
            await msg.answer(error_line(e))
        except Exception as e2:                             # noqa: BLE001
            log.info("обработчик ошибок: ответ не ушёл: %s", e2)
    return True


__all__ = ["INTERNAL", "Stubs", "agent_down", "down_parts", "spoken", "error_text", "error_html", "error_line",
           "error_toast", "on_error"]
