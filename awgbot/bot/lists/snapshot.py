"""snapshot.py — часть пакета lists (см. __init__): производитель снимка события
для хвоста «и ещё N».

Одна схема на все источники (итоги ввода, отчёты, уведомления): список не влез
→ снимок в хранилище бота (bot/store/listsnap) → параметр /start `list-snap-<ключ>` для
хвоста (more_link / more_line у текста; метку «-n» следу и уведомлению ставит
links.mark_new). Без имени бота снимок не пишется: ссылки в тексте всё равно
не будет (deep_link без имени даёт текст), а запись лежала бы в хранилище зря и
занимала место среди снимков чата. Не записался (сбой хранилища) — пусто,
хвост у текста остаётся текстом. Решает, влез ли список, вызывающий — по
пределу текста, который этот список рисует."""
from __future__ import annotations



from awgbot.bot import store
from awgbot.bot.store.listsnap import snap_param as snap_param_sync   # noqa: F401 — синхронный, живёт у хранилища



async def snap_param(services, chat: int, role: str, title: str, rows, back: str = "", new: bool = False,
                     n: int | None = None, missing: int = 0) -> str:
    """То же из обработчика: хранилище — в потоке (call), имя бота — у сервисов."""
    from awgbot.bot.handlers.common import call
    return await call(snap_param_sync, store.of(services), getattr(services, "bot_username", "") or "", chat, role,
                      title, rows, back, new, n, missing)


async def snap_rows(message, services, title: str, rows: list[str], back: str, shown: int) -> tuple | None:
    """Как snap_codes, но строки снимка готовы (HTML) — например, адрес с подсетью, в
    которую он вошёл."""
    if len(rows) <= shown:
        return None
    param = await snap_param(services, message.chat.id, "admin", title, list(rows), back)
    return (getattr(services, "bot_username", "") or "", param) if param else None


async def snap_codes(message, services, title: str, items: list, back: str, shown: int) -> tuple | None:
    """Итог ввода адресов (SSH-доступ обоих ботов): больше shown — все снимком
    строками <code>; (имя бота, параметр /start) для хвоста more(link=…) или
    None — хвост текстом."""
    from awgbot.bot.texts.fmt import _e
    if len(items) <= shown:
        return None
    param = await snap_param(services, message.chat.id, "admin", title, [f"<code>{_e(x)}</code>" for x in items], back)
    return (getattr(services, "bot_username", "") or "", param) if param else None
