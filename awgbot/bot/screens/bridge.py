"""bridge.py — мост обработчиков, переведённых на агента, к экранам, которые ещё строит прежний слой.

Переведённый обработчик о прежнем слое не знает: у него клиент агента (`agent`), ответ «кто я»
(`who`) и хранилище бота (`store`). Но с его экрана путь ведёт и туда, где агент экрана ещё не
рисует: на главную роли — после ввода, когда экрана-контекста уже нет, и после неудачной выдачи
конфига. Такой переход идёт через реестр экранов (`bot/screens`), а реестру для прежних экранов
нужны сервисы и профиль прежнего вида — он берёт их из данных события, которые сюда кладёт
промежуточный слой диспетчера (`Bridge`), а не из рук обработчика. Им же реестр находит клиента
агента и «кто я» для экранов, которые уже собираются над агентом.

Мост живёт, пока у диспетчера есть прежний слой: последний переведённый экран снимает и его.
"""
from __future__ import annotations

import contextvars
from typing import Any, Awaitable, Callable

_data: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("awgbot_bot_bridge", default=None)

Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class Bridge:
    """Промежуточный слой диспетчера (снаружи, после охраны входа: роль, профиль и «кто я» уже в
    данных): данные события — на время его обработки."""

    async def __call__(self, handler: Handler, event: Any, data: dict[str, Any]) -> Any:
        token = _data.set(data)
        try:
            return await handler(event, data)
        finally:
            _data.reset(token)


def get(key: str) -> Any:
    """Значение данных текущего события (`agent`, `who`, `services`, `client` …); вне события — `None`."""
    found = _data.get()
    return None if found is None else found.get(key)


def bot_username() -> str:
    """Короткое имя бота для ссылок `/start <payload>` в текстах экранов: его узнаёт сборка процесса
    и пока держит на прежнем слое; вне события — пусто (ссылки — простым текстом, как без имени)."""
    return str(getattr(get("services"), "bot_username", "") or "")


def _kw(message: Any, role: str) -> dict[str, Any]:
    return {"services": get("services"), "role": role, "client": get("client"), "chat_id": message.chat.id}


async def back_to_context(message: Any, store: Any, data: dict[str, Any], role: str, note: str = "",
                          state: Any = None) -> None:
    """После ввода — как `handlers/common.back_to_context`: убрать приглашение и ввод, показать
    экран-контекст (вид и ссылка — в данных диалога) новым сообщением с итогом первой строкой;
    экрана нет — главная роли. `state` — диалог смотрящего: экрану-контексту — его неприменённые
    отметки."""
    from awgbot.bot import screens
    from awgbot.bot.handlers.common import cleanup_content, send_menu
    await cleanup_content(message.bot, store, message.chat.id)
    kw = _kw(message, role)
    parts = await screens.render(data.get("ctx_kind") or "main", data.get("ctx_ref") or 0, note=note, state=state,
                                 **kw)
    if parts is None:
        parts = await screens.render("main", note=note, **kw)
    if parts is None:
        return
    await send_menu(message, store, *parts)


async def edit_screen(cb: Any, kind: str, ref: int, role: str) -> bool:
    """Экран реестра на месте сообщения под кнопкой — как переход по кнопке (карточка профиля после
    отказа действия на ней); нажатие не отвечается — всплывашку даёт вызывающий. `False` — экрана нет."""
    from awgbot.bot import screens
    from awgbot.bot.handlers.common import edit
    parts = await screens.render(kind, ref, **_kw(cb.message, role))
    if parts is None:
        return False
    await edit(cb, *parts)
    return True


async def render(message: Any, kind: str, ref: int = 0, *, role: str, note: str = "") -> tuple[str, Any] | None:
    """(текст, клавиатура) экрана реестра для чата сообщения — с переведённого экрана на экран, который
    ещё строит прежний слой (карточка устройства-шлюза — карточка слота); экрана нет — `None`."""
    from awgbot.bot import screens
    return await screens.render(kind, ref, note=note, **_kw(message, role))


async def show_main(message: Any, store: Any, role: str) -> None:
    """Главная роли новым сообщением: служебные сообщения диалога убираются, прежнее меню гаснет."""
    from awgbot.bot import screens
    from awgbot.bot.handlers.common import cleanup_content, send_menu
    parts = await screens.render("main", **_kw(message, role))
    if parts is None:
        return
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, *parts)


async def main_parts(message: Any, role: str) -> tuple[Any, Any] | None:
    """(текст, клавиатура) главной роли — для правки сообщения на месте или показа рядом с итогом;
    экрана нет — `None`."""
    from awgbot.bot import screens
    return await screens.render("main", **_kw(message, role))


__all__ = ["Bridge", "back_to_context", "bot_username", "edit_screen", "get", "main_parts", "render", "show_main"]
