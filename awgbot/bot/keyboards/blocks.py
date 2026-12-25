"""Ряды слоёв ручной блокировки — общие у профиля и устройства: вопрос с тумблерами и выбор, какую из ручных причин
снять.

Состояние тумблеров живёт в данных кнопок (`kind` — уведомление, `days` — приостановка: `0` до снятия, `-1` без
неё), а не в диалоге: нажатие тумблера открывает вопрос заново. Данные кнопок — те же, что в 4.2.x.
"""
from __future__ import annotations

from typing import Iterable

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import blocks as words

ADMIN = "admin_"          # причина в коде агента — «admin_silent»; в данных кнопки — «silent», как в 4.2.x


EVERY = "all"             # снять все ручные причины разом


def kind_of(reason: str) -> str:
    """Причина агента → вид в данных кнопки: `admin_silent` → `silent`, `user` → `user`."""
    return reason.removeprefix(ADMIN)


def block_rows(target: str, ref: int, cancel: tuple[str, ui.Cb], *, pause: bool | None, notify: bool | None) -> str:
    """Вопрос блокировки цели `target` (`cli` | `dev`) с номером `ref`: тумблеры приостановки и «уведомить» (`None` — ряда
    нет: у устройства и у подписки без срока останавливать нечего, у своего устройства уведомлять некого), затем «🔒
    Заблокировать» и `cancel`."""
    kind, days = ("silent" if notify is False else "notified"), (0 if pause else -1)

    def menu(k: str, d: int) -> BlockCB:
        return BlockCB(target=target, action="menu_block", ref=ref, kind=k, days=d)

    return (ui.row((words.pause_toggle(bool(pause)), menu(kind, -1 if pause else 0)) if pause is not None else None,
                   None if notify is None else notify_toggle(notify, menu("silent" if notify else "notified", days)))
            + ui.row((words.BLOCK, BlockCB(target=target, action="block", ref=ref, kind=kind, days=days)), cancel))


def unblock_rows(target: str, ref: int, reasons: Iterable[str], cancel: tuple[str, ui.Cb]) -> str:
    """Ручные причины по порядку таблицы слов, под ними «🔓 Снять все» и «Отмена»."""
    got = set(reasons)
    return (ui.row(*((label, BlockCB(target=target, action="unblock", ref=ref, kind=kind_of(code)))
                     for code, label in words.MANUAL_SHORT.items() if code in got))
            + ui.row((words.UNBLOCK_ALL, BlockCB(target=target, action="unblock", ref=ref, kind=EVERY)), cancel))


__all__ = ["EVERY", "block_rows", "kind_of", "unblock_rows"]
